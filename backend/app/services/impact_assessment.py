"""Impact Assessment Engine (v2 — Research-Grade Quantitative & Multi-Source).

Quantifies how verified external events affect a target company across six
financial dimensions (revenue, EBITDA, profitability, operating costs, cash
flow, and market share) while eliminating cross-ticker spillover hallucinations.

Pipeline Architecture:
1. Multi-Source Web API Ingestion (optional live fetch):
   - Yahoo Finance News RSS (`feeds.finance.yahoo.com`)
   - GDELT DOC 2.0 Global Event API (`api.gdeltproject.org`)
   - SEC EDGAR Official Submissions API (`data.sec.gov`, Form 8-K/10-K/10-Q)
   - Macro policy context from stored FRED/EconomicIndicator rates (`FEDFUNDS`, CPI)
2. Entity Relevance Gating (Zero Spillover Hallucination):
   - Explicit ticker/name match: r = 1.00
   - Sector/industry overlap:     r = 0.65
   - Systemic macro-only event:   r = 0.35
   - Unrelated entity event:      r = 0.00 (excluded from company impact)
3. Continuous Polarity & Credibility Weighting:
   - FinBERT probabilistic polarity p_i = 2 * score - 1 (deadband |p_i| < 0.08 -> 0)
   - Exponential temporal decay lambda_i = max(0.15, exp(-ln(2) * age_days / 30))
   - Source authority hierarchy (SEC EDGAR 1.00 > Wire/Reg 0.92 > RSS 0.82 > GDELT 0.68)
   - Fundamental sensitivity modifiers (leverage * rate stress, margin & FCF buffers)
4. Sub-Linear Cluster Aggregation & Smooth Bounded Saturation:
   - Harmonic rank damping w_k = 1 / sqrt(k) within (impact_category, direction) clusters
   - Hyperbolic tangent saturation I_hat_d = K_d * tanh(S_d / K_d)
   - Dispersion-calibrated uncertainty bands [low, high]

Honesty note: category channel elasticities remain documented domain priors
combined with empirical financial statement sensitivities and real API provenance;
sample seed events are excluded unless explicitly requested.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

import requests
from sqlalchemy.orm import Session

from backend.app.models.company import Company
from backend.app.models.impact_assessment import ImpactAssessmentRun
from backend.app.models.market_intelligence import EconomicIndicator, MarketIntelligenceEvent
from backend.app.models.structured_metrics import StructuredMetric

logger = logging.getLogger("impact_assessment")

# Revenue-scale anchor magnitude (%) by event severity.
SEVERITY_MAGNITUDE_PCT = {"LOW": 0.5, "MEDIUM": 1.5, "HIGH": 3.5, "CRITICAL": 7.0}

# Channel elasticity multipliers per impact category:
# (revenue, ebitda, profitability_pp, costs, cash_flow, market_share_pp)
CHANNELS = {
    "FINANCIAL": (0.6, 0.8, 0.5, 0.2, 0.9, 0.1),
    "REGULATORY": (0.5, 0.7, 0.6, 1.0, 0.6, 0.3),
    "POLITICAL": (0.8, 0.9, 0.7, 0.8, 0.7, 0.4),
    "ENVIRONMENTAL": (0.4, 0.6, 0.5, 1.1, 0.8, 0.2),
    "SUPPLY_CHAIN": (1.0, 1.1, 0.9, 1.2, 1.0, 0.6),
    "COMPETITIVE": (1.0, 0.8, 0.8, 0.3, 0.7, 1.2),
}
DIMENSIONS = (
    "revenue_impact_pct",
    "ebitda_impact_pct",
    "profitability_impact_pp",
    "cost_impact_pct",
    "cash_flow_impact_pct",
    "market_share_impact_pp",
)
# Categories where a negative event raises operating/compliance costs (positive cost delta).
COST_INVERSE_CATEGORIES = {"REGULATORY", "ENVIRONMENTAL", "SUPPLY_CHAIN", "POLITICAL"}
AGGREGATE_CAPS = {
    "revenue_impact_pct": 25.0,
    "ebitda_impact_pct": 35.0,
    "profitability_impact_pp": 10.0,
    "cost_impact_pct": 30.0,
    "cash_flow_impact_pct": 35.0,
    "market_share_impact_pp": 5.0,
}

HALF_LIFE_DAYS = 30.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _json_list(value: Optional[str]) -> List[str]:
    try:
        parsed = json.loads(value or "[]")
        return [str(v) for v in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def _latest_metrics(db: Session, company_id: int) -> Optional[StructuredMetric]:
    for period_type in ("ANNUAL", "QUARTERLY"):
        row = (
            db.query(StructuredMetric)
            .filter(
                StructuredMetric.company_id == company_id,
                StructuredMetric.period_type == period_type,
            )
            .order_by(StructuredMetric.period_end_date.desc())
            .first()
        )
        if row:
            return row
    return None


def _macro_regime_context(db: Session) -> Dict[str, Optional[float]]:
    """Reads stored macro rate & inflation series for financial exposure scaling."""
    context: Dict[str, Optional[float]] = {"fed_funds_pct": None, "cpi_yoy_pct": None, "tnx_pct": None}
    try:
        rows = (
            db.query(EconomicIndicator)
            .filter(EconomicIndicator.symbol.in_(["RATE-FEDFUNDS", "CPI-US-HEADLINE", "^TNX"]))
            .all()
        )
        for r in rows:
            if r.symbol == "RATE-FEDFUNDS":
                context["fed_funds_pct"] = float(r.current_value) if r.current_value is not None else None
            elif r.symbol == "CPI-US-HEADLINE":
                context["cpi_yoy_pct"] = float(r.current_value) if r.current_value is not None else None
            elif r.symbol == "^TNX":
                context["tnx_pct"] = float(r.current_value) if r.current_value is not None else None
    except Exception:
        pass
    return context


def _source_authority(source: Optional[str]) -> float:
    src = (source or "").lower()
    if "sec edgar" in src:
        return 1.00
    if any(k in src for k in ("reuters", "bloomberg", "ustr", "treasury", "oecd", "europa", "bis.", "federal")):
        return 0.92
    if "yahoo finance rss" in src:
        return 0.82
    if "gdelt" in src:
        return 0.68
    if "sample_seed" in src:
        return 0.45
    return 0.72


def _temporal_decay(event_date: Optional[datetime], reference_time: datetime) -> Tuple[float, Optional[float]]:
    if event_date is None:
        return 0.70, None
    ev_naive = event_date.replace(tzinfo=None) if event_date.tzinfo else event_date
    age_days = max(0.0, (reference_time - ev_naive).total_seconds() / 86400.0)
    decay = max(0.15, math.exp(-math.log(2.0) * age_days / HALF_LIFE_DAYS))
    return round(decay, 4), round(age_days, 1)


def _polarity_strength(event: MarketIntelligenceEvent) -> float:
    sentiment = (event.sentiment or "NEUTRAL").upper()
    raw_score = getattr(event, "sentiment_score", None)
    if raw_score is not None:
        p = 2.0 * _clamp(float(raw_score), 0.0, 1.0) - 1.0
        if sentiment == "NEUTRAL" and abs(p) < 0.08:
            return 0.0
        if sentiment == "POSITIVE" and p < 0:
            p = abs(p) * 0.5
        elif sentiment == "NEGATIVE" and p > 0:
            p = -abs(p) * 0.5
        return round(_clamp(p, -1.0, 1.0), 4)
    return 0.70 if sentiment == "POSITIVE" else (-0.70 if sentiment == "NEGATIVE" else 0.0)


def _company_aliases(company: Company) -> List[str]:
    aliases = [company.ticker.lower()]
    if company.name:
        cleaned = (
            company.name.lower()
            .replace(",", "")
            .replace(".", "")
            .replace(" inc", "")
            .replace(" corp", "")
            .replace(" corporation", "")
            .replace(" ltd", "")
            .replace(" limited", "")
            .strip()
        )
        if len(cleaned) >= 3:
            aliases.append(cleaned)
    return list(dict.fromkeys(aliases))


def _relevance(event: MarketIntelligenceEvent, company: Company) -> Dict[str, Any]:
    tickers = [t.upper() for t in _json_list(event.affected_tickers)]
    sectors = [s.lower() for s in _json_list(event.affected_sectors)]
    company_ticker = company.ticker.upper()

    if company_ticker in tickers:
        return {"score": 1.0, "basis": "direct company ticker tag"}

    text_blob = f"{event.title or ''} {event.summary or ''}".lower()
    aliases = _company_aliases(company)
    if any(len(a) >= 3 and f" {a} " in f" {text_blob} " for a in aliases):
        return {"score": 1.0, "basis": "explicit entity mention in headline/summary"}

    company_terms = {
        term.strip().lower()
        for term in (company.sector or "", company.industry or "")
        if term and term.strip()
    }
    if sectors and any(
        s and (s in company_terms or any(s in term or term in s for term in company_terms))
        for s in sectors
    ):
        return {"score": 0.65, "basis": "sector/industry alignment"}

    if (not tickers and not sectors) or any(t in {"SPY", "MACRO", "GLOBAL"} for t in tickers):
        return {"score": 0.35, "basis": "systemic macro/policy channel"}

    return {
        "score": 0.0,
        "basis": "off-target entity/sector (excluded to prevent cross-ticker hallucination)",
    }


def _exposure_modifiers(
    metrics: Optional[StructuredMetric],
    macro: Dict[str, Optional[float]],
) -> Dict[str, float]:
    """Derives empirical financial-sensitivity multipliers from company fundamentals and macro rates."""
    fed_rate = macro.get("fed_funds_pct") if macro.get("fed_funds_pct") is not None else macro.get("tnx_pct")
    rate_stress = _clamp(((fed_rate - 3.5) / 3.0), 0.0, 0.35) if fed_rate is not None else 0.10

    leverage_factor = 1.0
    margin_buffer = 1.0
    cash_buffer = 1.0

    if metrics is not None:
        if metrics.debt_ratio is not None:
            leverage_factor = 1.0 + _clamp(float(metrics.debt_ratio), 0.0, 1.0) * (0.45 + 0.35 * rate_stress)
        if metrics.operating_margin is not None:
            margin_buffer = 1.0 - _clamp(float(metrics.operating_margin), 0.0, 0.50) * 0.60
        if metrics.free_cash_flow is not None and metrics.revenue and metrics.revenue > 0:
            fcf_margin = _clamp(float(metrics.free_cash_flow) / float(metrics.revenue), 0.0, 0.35)
            cash_buffer = max(0.75, 1.0 - fcf_margin * 0.55)

    return {
        "leverage_factor": round(leverage_factor, 4),
        "margin_buffer": round(margin_buffer, 4),
        "cash_buffer": round(cash_buffer, 4),
        "rate_stress_component": round(rate_stress, 4),
    }


def _collect_live_web_events(db: Session, company: Company) -> Dict[str, Any]:
    """Concurrently queries Yahoo Finance RSS, GDELT DOC 2.0, and SEC EDGAR Submissions."""
    from backend.app.services.data_integration import GDELTConnector, SECConnector
    from backend.app.services.market_intelligence import MarketIntelligenceService

    ticker = company.ticker.upper().strip()
    search_name = _company_aliases(company)[-1] if company.name else ticker
    if search_name == ticker.lower() or len(search_name) < 3:
        entity_clause = ticker
    else:
        entity_clause = f'("{search_name}" OR {ticker})'

    def fetch_yahoo_rss() -> Dict[str, Any]:
        t0 = time.perf_counter()
        url = "https://feeds.finance.yahoo.com/rss/2.0/headline"
        try:
            resp = requests.get(
                url,
                params={"s": ticker, "region": "US", "lang": "en-US"},
                headers={"User-Agent": "Mozilla/5.0 (FinIntel impact assessment)"},
                timeout=8,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            items = []
            for it in root.findall(".//item")[:6]:
                title = (it.findtext("title") or "").strip()
                if not title:
                    continue
                summary = (it.findtext("description") or title).strip()
                link = (it.findtext("link") or "").strip()
                pub_raw = it.findtext("pubDate")
                try:
                    ev_dt = (
                        parsedate_to_datetime(pub_raw).replace(tzinfo=None)
                        if pub_raw
                        else datetime.utcnow()
                    )
                except Exception:
                    ev_dt = datetime.utcnow()
                items.append({
                    "title": title,
                    "summary": summary,
                    "url": link,
                    "event_date": ev_dt,
                    "source": "Yahoo Finance RSS",
                    "event_type": "NEWS_ARTICLE",
                })
            return {
                "api": "Yahoo Finance RSS",
                "status": "ok",
                "fetched": len(items),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": items,
            }
        except Exception as exc:
            return {
                "api": "Yahoo Finance RSS",
                "status": "unavailable",
                "fetched": 0,
                "reason": str(exc),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": [],
            }

    def fetch_gdelt() -> Dict[str, Any]:
        t0 = time.perf_counter()

        def short_json(url: str, **kwargs):
            resp = requests.get(url, headers=kwargs.get("headers") or {}, timeout=8)
            resp.raise_for_status()
            return resp.json()

        try:
            q = f"{entity_clause} (tariff OR regulation OR antitrust OR supply OR sanction OR earnings)"
            res = GDELTConnector(short_json).search(q, limit=8, timespan="14d")
            if res.get("status") != "ok":
                return {
                    "api": "GDELT DOC 2.0 API",
                    "status": res.get("status", "unavailable"),
                    "fetched": 0,
                    "reason": res.get("reason", "empty"),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "items": [],
                }
            items = []
            for art in res.get("articles") or []:
                title = (art.get("title") or "").strip()
                if not title or len(title) < 12:
                    continue
                if art.get("language") and str(art.get("language")).lower() not in {"english", "eng", "en"}:
                    continue
                pub_str = art.get("published_at") or ""
                try:
                    ev_dt = datetime.strptime(pub_str[:15], "%Y%m%dT%H%M%S")
                except Exception:
                    ev_dt = datetime.utcnow()
                items.append({
                    "title": title,
                    "summary": f"GDELT discovery article ({art.get('domain') or 'web'}): {title}",
                    "url": art.get("url") or "",
                    "event_date": ev_dt,
                    "source": "GDELT DOC API",
                    "event_type": "NEWS_ARTICLE",
                })
            return {
                "api": "GDELT DOC 2.0 API",
                "status": "ok",
                "fetched": len(items),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": items,
            }
        except Exception as exc:
            return {
                "api": "GDELT DOC 2.0 API",
                "status": "unavailable",
                "fetched": 0,
                "reason": str(exc),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": [],
            }

    def fetch_sec_filings() -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            sub = SECConnector().submissions(ticker, limit=12)
            if sub.get("status") != "ok":
                return {
                    "api": "SEC EDGAR Submissions",
                    "status": sub.get("status", "not_found"),
                    "fetched": 0,
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "items": [],
                }
            cutoff = datetime.utcnow() - timedelta(days=90)
            items = []
            for f in sub.get("filings") or []:
                form = (f.get("form") or "").upper()
                if form not in {"8-K", "10-K", "10-Q", "6-K"}:
                    continue
                fdate_str = f.get("filing_date")
                try:
                    ev_dt = datetime.strptime(fdate_str, "%Y-%m-%d") if fdate_str else datetime.utcnow()
                except Exception:
                    ev_dt = datetime.utcnow()
                if ev_dt < cutoff:
                    continue
                prov = f.get("provenance") or {}
                base_url = prov.get("source_url") or ""
                primary_doc = f.get("primary_document") or ""
                full_url = f"{base_url}{primary_doc}" if base_url else ""
                acc = f.get("accession_number") or ""
                items.append({
                    "title": f"{ticker} SEC Form {form} filed on {fdate_str or 'recent'} ({acc})",
                    "summary": f"Official SEC EDGAR {form} regulatory disclosure for {sub.get('company_name') or ticker}. Report period: {f.get('report_date') or 'N/A'}.",
                    "url": full_url,
                    "event_date": ev_dt,
                    "source": f"SEC EDGAR {form}",
                    "event_type": "SEC_FILING_DISCLOSURE",
                    "is_sec_disclosure": True,
                })
                if len(items) >= 4:
                    break
            return {
                "api": "SEC EDGAR Submissions",
                "status": "ok",
                "fetched": len(items),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": items,
            }
        except Exception as exc:
            return {
                "api": "SEC EDGAR Submissions",
                "status": "unavailable",
                "fetched": 0,
                "reason": str(exc),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "items": [],
            }

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_rss = pool.submit(fetch_yahoo_rss)
        f_gdelt = pool.submit(fetch_gdelt)
        f_sec = pool.submit(fetch_sec_filings)
        source_reports = [f_rss.result(), f_gdelt.result(), f_sec.result()]

    new_stored = 0
    seen_titles: set[str] = set()
    for rep in source_reports:
        for item in rep.get("items") or []:
            norm_title = item["title"][:290]
            if norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)
            exists = (
                db.query(MarketIntelligenceEvent)
                .filter(MarketIntelligenceEvent.title == norm_title)
                .first()
            )
            if exists:
                continue
            if item.get("is_sec_disclosure"):
                # Neutral regulatory disclosure unless item text sentiment is parsed (zero fabrication).
                impact_cat = "REGULATORY"
                sev = "MEDIUM" if "8-K" in item["source"] or "6-K" in item["source"] else "LOW"
                sentiment = "NEUTRAL"
                sent_score = 0.50
                sent_method = "sec_disclosure_neutral"
                conf = 0.85
                sectors = [company.sector] if company.sector else []
                affected = [ticker]
            else:
                classified = MarketIntelligenceService.classify_external_event(
                    f"{item['title']}. {item['summary']}"
                )
                impact_cat = classified["impact_category"]
                sev = classified["severity"]
                sentiment = classified["sentiment"]
                sent_score = classified.get("sentiment_score")
                sent_method = classified.get("sentiment_method")
                conf = classified["confidence_score"]
                sectors = classified["affected_sectors"] or ([company.sector] if company.sector else [])
                affected = classified["affected_tickers"] or []
                if ticker not in affected:
                    affected.append(ticker)

            db.add(
                MarketIntelligenceEvent(
                    title=norm_title,
                    summary=item["summary"][:2000],
                    event_type=item["event_type"],
                    impact_category=impact_cat,
                    severity=sev,
                    sentiment=sentiment,
                    sentiment_score=sent_score,
                    sentiment_method=sent_method,
                    confidence_score=conf,
                    source=item["source"],
                    source_url=item["url"],
                    affected_sectors=json.dumps(sectors),
                    affected_tickers=json.dumps(affected),
                    event_date=item["event_date"],
                )
            )
            new_stored += 1

    if new_stored > 0:
        db.commit()

    telemetry = [
        {k: v for k, v in rep.items() if k != "items"}
        for rep in source_reports
    ]
    return {"new_events_stored": new_stored, "sources": telemetry}


def assess_event(
    event: MarketIntelligenceEvent,
    company: Company,
    metrics: Optional[StructuredMetric],
    exposure: Optional[Dict[str, float]] = None,
    reference_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    ref = reference_time or datetime.utcnow()
    severity = (event.severity or "MEDIUM").upper()
    magnitude = SEVERITY_MAGNITUDE_PCT.get(severity, 1.5)
    sentiment = (event.sentiment or "NEUTRAL").upper()
    polarity = _polarity_strength(event)
    category = (event.impact_category or "FINANCIAL").upper()
    channels = CHANNELS.get(category, CHANNELS["FINANCIAL"])
    relevance = _relevance(event, company)
    decay, age_days = _temporal_decay(event.event_date, ref)
    authority = _source_authority(event.source)

    exp = exposure or _exposure_modifiers(metrics, {})
    leverage_factor = exp["leverage_factor"]
    margin_buffer = exp["margin_buffer"]
    cash_buffer = exp["cash_buffer"]

    base = polarity * magnitude * relevance["score"] * decay
    impacts = {}
    for dimension, multiplier in zip(DIMENSIONS, channels):
        value = base * multiplier
        if dimension == "cost_impact_pct" and category in COST_INVERSE_CATEGORIES:
            value = -value
        if dimension in {"cash_flow_impact_pct", "profitability_impact_pp"}:
            value *= leverage_factor
        if dimension == "profitability_impact_pp" and value < 0:
            value *= margin_buffer
        if dimension == "cash_flow_impact_pct" and value < 0:
            value *= cash_buffer
        impacts[dimension] = round(value, 3)

    data_completeness = 0.65 if metrics is None else 1.0
    confidence = (
        float(event.confidence_score or 0.5)
        * authority
        * (0.45 + 0.55 * relevance["score"])
        * (0.40 + 0.60 * decay)
        * data_completeness
    )
    confidence = round(_clamp(confidence, 0.05, 0.95), 3)

    direction_label = "positive" if polarity > 0 else ("negative" if polarity < 0 else "neutral")
    return {
        "event_id": event.id,
        "title": event.title,
        "event_type": event.event_type,
        "impact_category": category,
        "severity": severity,
        "sentiment": sentiment,
        "sentiment_score": getattr(event, "sentiment_score", None),
        "sentiment_method": getattr(event, "sentiment_method", None),
        "polarity_strength": polarity,
        "temporal_decay": decay,
        "age_days": age_days,
        "source_authority": authority,
        "source": event.source,
        "source_url": event.source_url,
        "event_date": event.event_date.isoformat() if event.event_date else None,
        "relevance": relevance,
        "direction": direction_label,
        **impacts,
        "confidence": confidence,
        "relationship": (
            f"{category.title()} event ({severity.lower()} severity, {sentiment.lower()}, "
            f"rel {relevance['score']:.2f}, decay {decay:.2f}, auth {authority:.2f}) "
            f"affects {company.ticker} via {relevance['basis']}; "
            f"revenue {impacts['revenue_impact_pct']:+.2f}%, "
            f"EBITDA {impacts['ebitda_impact_pct']:+.2f}%, "
            f"costs {impacts['cost_impact_pct']:+.2f}%."
        ),
    }


def _aggregate_cluster_damped(assessments: List[Dict[str, Any]]) -> Tuple[Dict[str, float], Dict[str, Dict[str, float]]]:
    """Sub-linear harmonic cluster damping + smooth tanh saturation to avoid overcounting correlated news."""
    aggregate: Dict[str, float] = {}
    ci_bands: Dict[str, Dict[str, float]] = {}

    if not assessments:
        for dim in DIMENSIONS:
            aggregate[dim] = 0.0
            ci_bands[dim] = {"low": 0.0, "high": 0.0, "half_width": 0.0}
        return aggregate, ci_bands

    # Rank events within each (category, direction) cluster by credibility-weighted impact magnitude.
    clusters: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for a in assessments:
        key = (a["impact_category"], a["direction"])
        clusters.setdefault(key, []).append(a)

    weighted_events: List[Tuple[Dict[str, Any], float]] = []
    for cluster_items in clusters.values():
        ordered = sorted(
            cluster_items,
            key=lambda x: abs(x["revenue_impact_pct"]) * x["confidence"],
            reverse=True,
        )
        for rank_idx, item in enumerate(ordered, start=1):
            cluster_weight = 1.0 / math.sqrt(rank_idx)
            item["cluster_weight"] = round(cluster_weight, 4)
            weighted_events.append((item, cluster_weight))

    for dim in DIMENSIONS:
        cap = AGGREGATE_CAPS[dim]
        raw_sum = sum(item[dim] * cw for item, cw in weighted_events)
        saturated = cap * math.tanh(raw_sum / cap) if cap > 0 else raw_sum
        aggregate[dim] = round(saturated, 3)

        vals = [item[dim] for item in assessments if item[dim] != 0.0]
        if vals:
            mean_v = sum(vals) / len(vals)
            std_v = math.sqrt(sum((v - mean_v) ** 2 for v in vals) / len(vals))
            half_w = round(_clamp(0.45 * abs(saturated) + 0.65 * std_v, 0.15, cap * 0.5), 3)
        else:
            half_w = 0.0
        ci_bands[dim] = {
            "low": round(max(-cap, saturated - half_w), 3),
            "high": round(min(cap, saturated + half_w), 3),
            "half_width": half_w,
        }

    return aggregate, ci_bands


class ImpactAssessmentService:
    """Service entry points for multi-source, zero-hallucination impact quantification."""

    @staticmethod
    def assess_company(
        db: Session,
        ticker: str,
        include_sample: bool = False,
        max_events: int = 50,
        persist: bool = True,
        refresh_live: bool = False,
    ) -> Dict[str, Any]:
        ticker = (ticker or "").upper().strip()
        company = db.query(Company).filter(Company.ticker == ticker).first()
        if not company:
            return {"status": "NOT_FOUND", "ticker": ticker, "message": f"ticker {ticker} not found"}

        live_telemetry: Optional[Dict[str, Any]] = None
        if refresh_live:
            live_telemetry = _collect_live_web_events(db, company)

        query = db.query(MarketIntelligenceEvent).order_by(
            MarketIntelligenceEvent.event_date.desc()
        )
        if not include_sample:
            query = query.filter(MarketIntelligenceEvent.source != "SAMPLE_SEED")
        events = query.limit(max_events).all()

        metrics = _latest_metrics(db, company.id)
        macro = _macro_regime_context(db)
        exposure = _exposure_modifiers(metrics, macro)
        ref_now = datetime.utcnow()

        all_evaluated = [assess_event(ev, company, metrics, exposure=exposure, reference_time=ref_now) for ev in events]
        assessments = [a for a in all_evaluated if a["relevance"]["score"] > 0.0]
        filtered_out = [a for a in all_evaluated if a["relevance"]["score"] <= 0.0]

        aggregate, ci_bands = _aggregate_cluster_damped(assessments)

        if assessments:
            weights = [a["confidence"] for a in assessments]
            overall_confidence = round(
                sum(w * w for w in weights) / max(sum(weights), 1e-9), 3
            )
        else:
            overall_confidence = 0.0

        # Absolute USD estimates from latest stored financial baseline.
        absolute: Dict[str, Optional[float]] = {}
        if metrics is not None:
            if metrics.revenue is not None:
                absolute["revenue_impact_usd"] = round(
                    metrics.revenue * aggregate["revenue_impact_pct"] / 100.0, 2
                )
                operating_costs = (metrics.revenue - metrics.ebit) if metrics.ebit is not None else None
                absolute["cost_impact_usd"] = (
                    round(operating_costs * aggregate["cost_impact_pct"] / 100.0, 2)
                    if operating_costs is not None
                    else None
                )
            if metrics.ebitda is not None:
                absolute["ebitda_impact_usd"] = round(
                    metrics.ebitda * aggregate["ebitda_impact_pct"] / 100.0, 2
                )
            if metrics.operating_cash_flow is not None:
                absolute["cash_flow_impact_usd"] = round(
                    metrics.operating_cash_flow * aggregate["cash_flow_impact_pct"] / 100.0, 2
                )

        source_breakdown: Dict[str, int] = {}
        for a in assessments:
            src = a.get("source") or "Unknown"
            source_breakdown[src] = source_breakdown.get(src, 0) + 1

        net = aggregate["revenue_impact_pct"] + aggregate["ebitda_impact_pct"]
        stance = "NET_POSITIVE" if net > 0.5 else ("NET_NEGATIVE" if net < -0.5 else "BROADLY_NEUTRAL")
        summary = (
            f"{len(assessments)} relevant external event(s) assessed for {ticker} "
            f"({len(filtered_out)} unrelated filtered out): {stance}. "
            f"Damped aggregate impact — revenue {aggregate['revenue_impact_pct']:+.2f}%, "
            f"EBITDA {aggregate['ebitda_impact_pct']:+.2f}%, "
            f"profitability {aggregate['profitability_impact_pp']:+.2f} pp, "
            f"costs {aggregate['cost_impact_pct']:+.2f}%, "
            f"cash flow {aggregate['cash_flow_impact_pct']:+.2f}%, "
            f"market share {aggregate['market_share_impact_pp']:+.2f} pp. "
            f"Overall confidence {overall_confidence:.2f}."
        )
        if not assessments:
            summary = (
                f"No relevant external events matched {ticker} ({len(filtered_out)} off-target event(s) filtered). "
                "Enable live web API fetch (Yahoo RSS + GDELT DOC 2.0 + SEC EDGAR) or ingest news first; "
                "unrelated company headlines and sample seeds are never forced onto this company."
            )

        methodology = {
            "model_name": "FinIntel Quantitative Multi-Source Impact Engine v2",
            "aggregation_formula": "I_hat_d = K_d * tanh( (1/K_d) * sum_c sum_k (p_ik * M_sev * r_ik * lambda_ik * C_cd * phi_d / sqrt(k)) )",
            "temporal_decay_formula": f"lambda_i = max(0.15, exp(-ln(2) * age_days / {int(HALF_LIFE_DAYS)}))",
            "polarity_formula": "p_i = 2 * score_FinBERT - 1 (with |p_i| < 0.08 deadband on NEUTRAL)",
            "events_considered": len(events),
            "events_filtered_unrelated": len(filtered_out),
            "source_breakdown": source_breakdown,
            "live_collection": live_telemetry,
            "macro_context": macro,
        }

        result = {
            "status": "COMPLETED",
            "ticker": ticker,
            "company_name": company.name,
            "sector": company.sector,
            "events_assessed": len(assessments),
            "events_considered": len(events),
            "events_filtered_unrelated": len(filtered_out),
            "include_sample": include_sample,
            "refresh_live": refresh_live,
            "stance": stance,
            "aggregate_impact": aggregate,
            "confidence_intervals": ci_bands,
            "absolute_estimates": absolute,
            "exposure_profile": exposure,
            "overall_confidence": overall_confidence,
            "summary": summary,
            "event_assessments": assessments,
            "baseline_metrics_period": metrics.fiscal_period if metrics else None,
            "live_sources": live_telemetry,
            "methodology": methodology,
            "assumptions": [
                "Entity Relevance Gating: direct ticker/name = 1.0, sector match = 0.65, macro-only = 0.35, unrelated entity = 0.00 (excluded).",
                f"Exponential Temporal Decay: {int(HALF_LIFE_DAYS)}-day half-life with 0.15 floor down-weights stale headlines.",
                "Source Authority Weighting: SEC EDGAR (1.00) > Wire/Regulatory (0.92) > Yahoo Finance RSS (0.82) > GDELT DOC 2.0 (0.68).",
                "Continuous FinBERT Polarity & Empirical Exposure: signed sentiment intensity scaled by leverage (debt ratio + FRED rate stress), operating margin buffer, and FCF buffer.",
                "Sub-Linear Cluster Damping + Tanh Saturation: 1/sqrt(k) harmonic decay per (category, direction) cluster followed by K*tanh(S/K) prevents double-counting and spillover hallucinations.",
            ],
        }

        if persist:
            run = ImpactAssessmentRun(
                company_id=company.id,
                ticker=ticker,
                status="COMPLETED",
                events_assessed=len(assessments),
                net_revenue_impact_pct=aggregate["revenue_impact_pct"],
                net_ebitda_impact_pct=aggregate["ebitda_impact_pct"],
                net_profitability_impact_pp=aggregate["profitability_impact_pp"],
                net_cost_impact_pct=aggregate["cost_impact_pct"],
                net_cash_flow_impact_pct=aggregate["cash_flow_impact_pct"],
                net_market_share_impact_pp=aggregate["market_share_impact_pp"],
                overall_confidence=overall_confidence,
                summary=summary,
                result_json=json.dumps(result),
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            result["run_id"] = run.id
            result["created_at"] = run.created_at.isoformat() if run.created_at else None
        return result

    @staticmethod
    def history(db: Session, ticker: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        query = db.query(ImpactAssessmentRun).order_by(ImpactAssessmentRun.created_at.desc())
        if ticker:
            query = query.filter(ImpactAssessmentRun.ticker == ticker.upper())
        return [
            {
                "run_id": run.id,
                "ticker": run.ticker,
                "status": run.status,
                "events_assessed": run.events_assessed,
                "net_revenue_impact_pct": run.net_revenue_impact_pct,
                "net_ebitda_impact_pct": run.net_ebitda_impact_pct,
                "overall_confidence": run.overall_confidence,
                "summary": run.summary,
                "created_at": run.created_at.isoformat() if run.created_at else None,
            }
            for run in query.limit(limit).all()
        ]
