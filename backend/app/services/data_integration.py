"""Roadmap Phase 3 real-world data connectors with provenance.

Connectors return evidence records, not bare values. Every record carries
source, source identifier/URL, publication/filing date where available,
retrieval timestamp, units/currency where applicable and connector version.
No API key is hard-coded; FRED uses FRED_API_KEY when configured and otherwise
falls back to the public fredgraph CSV endpoint, labelled as such.

Failure contract (validated 2026-12-16): a provider failure, timeout, rate
limit, empty response or malformed payload returns an explicit
``status="unavailable"`` result with a reason. No connector fabricates
articles, prices, observations or scores, and no connector silently switches
to a different source when the configured source fails. A 429/4xx response is
never retried. ``retrieved_at`` is when the payload was actually fetched from
the provider, including for cache hits (``from_cache`` says which).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from backend.app.config import DATA_DIR, SEC_EDGAR_USER_AGENT

CONNECTOR_VERSION = "roadmap-phase3-v1"
CACHE_DIR = DATA_DIR / "connector_cache"
SEC_CONCEPTS = {
    "Revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"],
    "NetIncome": ["NetIncomeLoss"],
    "GrossProfit": ["GrossProfit"],
    "OperatingIncome": ["OperatingIncomeLoss"],
    "Assets": ["Assets"],
    "Liabilities": ["Liabilities"],
    "Equity": ["StockholdersEquity"],
    "OperatingCashFlow": ["NetCashProvidedByUsedInOperatingActivities"],
    "CostOfRevenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "OperatingExpenses": ["OperatingExpenses"],
    "SellingGeneralAdministrative": ["SellingGeneralAndAdministrativeExpense"],
    "ResearchDevelopment": ["ResearchAndDevelopmentExpense"],
    "NonOperatingIncome": ["NonoperatingIncomeExpense"],
    "InterestExpense": ["InterestExpense"],
    "PretaxIncome": ["IncomeBeforeTaxExpenseBenefit"],
    "IncomeTax": ["IncomeTaxExpenseBenefit"],
    "ContinuingOperations": ["IncomeLossFromContinuingOperations"],
    "CurrentAssets": ["AssetsCurrent"],
    "NoncurrentAssets": ["AssetsNoncurrent"],
    "CurrentLiabilities": ["LiabilitiesCurrent"],
    "NoncurrentLiabilities": ["LiabilitiesNoncurrent"],
    "InvestingCashFlow": ["NetCashProvidedByUsedInInvestingActivities"],
    "DividendsPaid": ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
}
FRED_SERIES = {
    "CPIAUCSL": "Consumer Price Index for All Urban Consumers",
    "FEDFUNDS": "Federal Funds Effective Rate",
    "DGS10": "10-Year Treasury Constant Maturity Rate",
    "UNRATE": "Unemployment Rate",
    "SP500": "S&P 500",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact_url(url: str) -> str:
    """Strip credentials from a URL before it reaches errors/logs/results."""
    return re.sub(r"([?&](?:api_key|apikey|key|token)=)[^&]*", r"\1REDACTED", url)


def _clamp_limit(limit: int, maximum: int) -> int:
    # rows[-0:] would return every row; a non-positive limit means 1 here,
    # never "unbounded".
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 1
    return max(1, min(limit, maximum))


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _cache_path(key: str) -> Path:
    digest = hashlib.sha256(key.encode()).hexdigest()
    return CACHE_DIR / f"{digest}.json"


def _read_cache(key: str, ttl_seconds: int) -> tuple[Any, float] | None:
    """Return (value, cached_at_epoch) or None. The epoch is the real
    retrieval time; provenance must report it, not the parse time."""
    path = _cache_path(key)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text())
        age = time.time() - payload["cached_at_epoch"]
        if age <= ttl_seconds:
            return payload["value"], float(payload["cached_at_epoch"])
    except Exception:
        return None
    return None


def _write_cache(key: str, value: Any) -> float:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    _cache_path(key).write_text(json.dumps(
        {"cached_at_epoch": now, "value": value}, default=str))
    return now


def _fetch(url: str, *, headers: dict | None, ttl_seconds: int, retries: int,
           session: requests.Session | None, want_json: bool) -> tuple[Any, str, bool]:
    """Fetch with cache + bounded retries. Returns (value, retrieved_at, from_cache).

    429 and other 4xx responses are never retried: retrying a rate limit or a
    client error only hammers the provider. Only network errors and 5xx
    responses are retried, with backoff.
    """
    cached = _read_cache(url, ttl_seconds)
    if cached is not None and (not want_json or not isinstance(cached[0], str)):
        value, epoch = cached
        if want_json or isinstance(value, str):
            retrieved = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
            return value, retrieved, True
    client = session or requests
    last_error: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            response = client.get(url, headers=headers or {}, timeout=30)
            if response.status_code == 429 or 400 <= response.status_code < 500:
                raise RuntimeError(
                    f"GET {_redact_url(url)} failed with HTTP {response.status_code} "
                    "(not retried)")
            response.raise_for_status()
            value = response.json() if want_json else response.text
            epoch = _write_cache(url, value)
            retrieved = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
            return value, retrieved, False
        except RuntimeError:
            raise
        except ValueError as exc:  # malformed JSON body on a 200 response
            raise RuntimeError(
                f"GET {_redact_url(url)} returned a malformed payload: {exc}") from exc
        except Exception as exc:  # network error or 5xx: transient, retry
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(
        f"GET failed after {attempts} attempts: {_redact_url(url)}: {last_error}")


def fetch_json_with_meta(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
                         retries: int = 3, session: requests.Session | None = None
                         ) -> tuple[Any, str, bool]:
    return _fetch(url, headers=headers, ttl_seconds=ttl_seconds, retries=retries,
                  session=session, want_json=True)


def fetch_text_with_meta(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
                         retries: int = 3, session: requests.Session | None = None
                         ) -> tuple[str, str, bool]:
    return _fetch(url, headers=headers, ttl_seconds=ttl_seconds, retries=retries,
                  session=session, want_json=False)


def fetch_json(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
               retries: int = 3, session: requests.Session | None = None) -> Any:
    return fetch_json_with_meta(url, headers=headers, ttl_seconds=ttl_seconds,
                                retries=retries, session=session)[0]


def fetch_text(url: str, *, headers: dict | None = None, ttl_seconds: int = 3600,
               retries: int = 3, session: requests.Session | None = None) -> str:
    return fetch_text_with_meta(url, headers=headers, ttl_seconds=ttl_seconds,
                                retries=retries, session=session)[0]


def _call_fetcher(fetcher: Callable[..., Any], default: Callable[..., Any],
                  meta_default: Callable[..., tuple], url: str, **kwargs
                  ) -> tuple[Any, str, bool | None]:
    """Call a connector fetcher, preserving the real retrieval timestamp.

    The default fetchers report when the payload was actually retrieved
    (cache hits included). An injected fetcher (tests/fixtures) cannot, so
    retrieved_at is the call time and from_cache is None (unknown).
    """
    if fetcher is default:
        return meta_default(url, **kwargs)
    return fetcher(url, **kwargs), utc_now(), None


def provenance(source: str, source_id: str, url: str, retrieved_at: str | None = None,
               from_cache: bool | None = None, **extra) -> dict:
    return {
        "source": source,
        "source_id": source_id,
        "source_url": url,
        "retrieved_at": retrieved_at or utc_now(),
        "from_cache": from_cache,
        "connector_version": CONNECTOR_VERSION,
        **extra,
    }


def _unavailable(reason: str, **extra) -> dict:
    return {"status": "unavailable", "reason": str(reason)[:500], **extra}


class SECConnector:
    def __init__(self, fetcher: Callable[..., Any] = fetch_json):
        self.fetcher = fetcher
        self.headers = {"User-Agent": SEC_EDGAR_USER_AGENT,
                        "Accept-Encoding": "gzip, deflate", "Host": "www.sec.gov"}

    def _fetch(self, url: str, headers: dict, ttl_seconds: int):
        return _call_fetcher(self.fetcher, fetch_json, fetch_json_with_meta, url,
                             headers=headers, ttl_seconds=ttl_seconds)

    def cik_for_ticker(self, ticker: str) -> int | None:
        url = "https://www.sec.gov/files/company_tickers.json"
        payload, _, _ = self._fetch(url, self.headers, ttl_seconds=86400)
        if not isinstance(payload, dict):
            raise ValueError("SEC company_tickers payload is not an object")
        wanted = ticker.upper()
        for item in payload.values():
            if isinstance(item, dict) and str(item.get("ticker", "")).upper() == wanted:
                return int(item["cik_str"])
        return None

    def submissions(self, ticker: str, limit: int = 20,
                    as_of: str | date | None = None) -> dict:
        """Recent filings. With as_of, only filings filed on/before that date
        are returned (forecast-cutoff honesty)."""
        ticker = ticker.upper()
        limit = _clamp_limit(limit, 100)
        cutoff = _parse_date(as_of) if as_of else None
        try:
            cik = self.cik_for_ticker(ticker)
            if cik is None:
                return {"status": "not_found", "ticker": ticker}
            url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
            headers = {**self.headers, "Host": "data.sec.gov"}
            payload, retrieved_at, from_cache = self._fetch(url, headers, ttl_seconds=3600)
        except Exception as exc:
            return _unavailable(f"SEC EDGAR submissions failed: {exc}",
                                ticker=ticker, filings=[])
        if not isinstance(payload, dict):
            return _unavailable("SEC EDGAR submissions payload is malformed",
                                ticker=ticker, filings=[])
        recent = payload.get("filings", {}).get("recent", {})
        if not isinstance(recent, dict):
            recent = {}

        def column(name: str, i: int):
            values = recent.get(name)
            return values[i] if isinstance(values, list) and i < len(values) else None

        filings = []
        accessions = recent.get("accessionNumber")
        for i in range(len(accessions) if isinstance(accessions, list) else 0):
            accession = accessions[i]
            filing_date = column("filingDate", i)
            filed = _parse_date(filing_date)
            if cutoff and (filed is None or filed > cutoff):
                continue
            if not isinstance(accession, str) or not accession:
                continue
            filings.append({
                "form": column("form", i),
                "filing_date": filing_date,
                "report_date": column("reportDate", i),
                "accession_number": accession,
                "primary_document": column("primaryDocument", i),
                "provenance": provenance(
                    "SEC EDGAR submissions", accession,
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/",
                    retrieved_at=retrieved_at, from_cache=from_cache,
                    ticker=ticker, cik=cik),
            })
            if len(filings) >= limit:
                break
        return {"status": "ok", "ticker": ticker, "cik": cik,
                "company_name": payload.get("name"), "filings": filings}

    def company_facts(self, ticker: str, limit_per_concept: int = 12,
                      as_of: str | date | None = None) -> dict:
        """XBRL facts per concept, newest period first.

        Each record carries period_start/period_end/duration_days/period_kind
        because Company Facts mixes instant (balance-sheet), quarter, YTD and
        annual values for the same concept; consumers must not treat adjacent
        records as consecutive quarters. Duplicate periods reported in later
        filings (comparatives/restatements) are deduplicated, keeping the
        latest filing on/before as_of (default: today, so future-dated
        filings never leak in).
        """
        ticker = ticker.upper()
        limit_per_concept = _clamp_limit(limit_per_concept, 100)
        cutoff = _parse_date(as_of) if as_of else datetime.now(timezone.utc).date()
        try:
            cik = self.cik_for_ticker(ticker)
            if cik is None:
                return {"status": "not_found", "ticker": ticker}
            url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
            headers = {**self.headers, "Host": "data.sec.gov"}
            payload, retrieved_at, from_cache = self._fetch(url, headers, ttl_seconds=21600)
        except Exception as exc:
            return _unavailable(f"SEC EDGAR Company Facts failed: {exc}",
                                ticker=ticker, concepts={})
        if not isinstance(payload, dict) or not isinstance(payload.get("facts"), dict):
            return _unavailable("SEC EDGAR Company Facts payload is malformed",
                                ticker=ticker, concepts={})
        gaap = payload["facts"].get("us-gaap", {})
        if not isinstance(gaap, dict):
            gaap = {}
        concepts: dict[str, list] = {}
        dropped = 0
        for label, candidates in SEC_CONCEPTS.items():
            by_period: dict[tuple, dict] = {}
            for concept in candidates:
                units = gaap.get(concept, {}).get("units", {}) \
                    if isinstance(gaap.get(concept), dict) else {}
                if not isinstance(units, dict):
                    continue
                for unit, values in units.items():
                    if not isinstance(values, list):
                        continue
                    for item in values:
                        if not isinstance(item, dict) \
                                or item.get("form") not in {"10-K", "10-Q"}:
                            continue
                        filed = _parse_date(item.get("filed"))
                        period_end = _parse_date(item.get("end"))
                        value = item.get("val")
                        if filed is None or period_end is None \
                                or not isinstance(value, (int, float)) \
                                or isinstance(value, bool) or not math.isfinite(value):
                            dropped += 1
                            continue
                        if filed > cutoff:
                            continue  # not yet public at the cutoff
                        period_start = _parse_date(item.get("start"))
                        duration = (period_end - period_start).days + 1 \
                            if period_start else None
                        if duration is None:
                            period_kind = "instant"
                        elif 300 <= duration <= 400:
                            period_kind = "annual"
                        elif 60 <= duration <= 120:
                            period_kind = "quarter"
                        elif duration > 120:
                            period_kind = "year_to_date"
                        else:
                            period_kind = "other_duration"
                        record = {
                            "concept": concept, "value": value,
                            "unit": unit, "currency": unit if len(unit) == 3 else None,
                            "period_start": item.get("start"),
                            "period_end": item.get("end"),
                            "duration_days": duration,
                            "period_kind": period_kind,
                            # fy/fp describe the filing, not necessarily this
                            # period (comparatives carry the filing's fy).
                            "fiscal_year": item.get("fy"),
                            "fiscal_period": item.get("fp"), "form": item.get("form"),
                            "filed_date": item.get("filed"),
                            "accession_number": item.get("accn"),
                            "frame": item.get("frame"),
                            "provenance": provenance(
                                "SEC EDGAR Company Facts", str(item.get("accn")), url,
                                retrieved_at=retrieved_at, from_cache=from_cache,
                                ticker=ticker, cik=cik),
                        }
                        key = (concept, unit, item.get("start"), item.get("end"))
                        existing = by_period.get(key)
                        if existing is None or (record["filed_date"] or "") >= \
                                (existing["filed_date"] or ""):
                            by_period[key] = record
                if by_period:
                    break
            records = sorted(
                by_period.values(),
                key=lambda x: (x["period_end"] or "", x["duration_days"] or 0,
                               x["filed_date"] or ""),
                reverse=True)
            concepts[label] = records[:limit_per_concept]
        empty = [label for label, records in concepts.items() if not records]
        result = {"status": "ok", "ticker": ticker, "cik": cik,
                  "entity_name": payload.get("entityName"), "concepts": concepts,
                  "as_of": cutoff.isoformat(),
                  "dropped_malformed_records": dropped,
                  "limitations": [
                      "Records mix instant/quarter/year-to-date/annual durations; "
                      "check period_kind and duration_days before comparing",
                      "fiscal_year/fiscal_period describe the filing, which for "
                      "comparative periods differs from the period itself",
                  ]}
        if empty:
            result["limitations"].append(
                f"No 10-K/10-Q facts on/before {cutoff.isoformat()} for: "
                + ", ".join(empty))
        if all(not records for records in concepts.values()):
            result["status"] = "unavailable"
            result["reason"] = "SEC Company Facts returned no usable 10-K/10-Q facts"
        return result


class FREDConnector:
    def __init__(self, json_fetcher: Callable[..., Any] = fetch_json,
                 text_fetcher: Callable[..., str] = fetch_text):
        self.json_fetcher = json_fetcher
        self.text_fetcher = text_fetcher

    def observations(self, series_id: str, limit: int = 24,
                     as_of: str | date | None = None) -> dict:
        """Latest observations, newest first. Observation dates are period
        starts (e.g. 2026-11-01 for November), not publication dates; the
        fredgraph CSV fallback carries no vintage/realtime dates. With as_of,
        observations dated after the cutoff are excluded (note: this cannot
        undo later revisions, which need the API's realtime vintages)."""
        series_id = series_id.upper()
        if series_id not in FRED_SERIES:
            return {"status": "invalid_series", "allowed_series": sorted(FRED_SERIES)}
        limit = _clamp_limit(limit, 1000)
        cutoff = _parse_date(as_of) if as_of else datetime.now(timezone.utc).date()
        api_key = os.getenv("FRED_API_KEY")
        dropped = 0
        try:
            if api_key:
                url = ("https://api.stlouisfed.org/fred/series/observations"
                       f"?series_id={series_id}&api_key={quote(api_key)}&file_type=json"
                       f"&sort_order=desc&limit={limit}")
                payload, retrieved_at, from_cache = _call_fetcher(
                    self.json_fetcher, fetch_json, fetch_json_with_meta, url,
                    ttl_seconds=21600)
                if not isinstance(payload, dict) \
                        or not isinstance(payload.get("observations"), list):
                    return _unavailable("FRED API payload is malformed",
                                        series_id=series_id, observations=[])
                raw_records = []
                for item in payload["observations"]:
                    if not isinstance(item, dict):
                        dropped += 1
                        continue
                    raw_records.append((item.get("date"), item.get("value"),
                                        item.get("realtime_start"),
                                        item.get("realtime_end")))
                source = "FRED API"
                method = "FRED API"
            else:
                url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
                text, retrieved_at, from_cache = _call_fetcher(
                    self.text_fetcher, fetch_text, fetch_text_with_meta, url,
                    ttl_seconds=21600)
                if not isinstance(text, str):
                    return _unavailable("FRED fredgraph payload is malformed",
                                        series_id=series_id, observations=[])
                raw_records = []
                for item in csv.DictReader(io.StringIO(text)):
                    raw_records.append((
                        item.get("observation_date") or item.get("DATE"),
                        item.get(series_id), None, None))
                source = "FRED fredgraph CSV (no API key configured)"
                method = "fredgraph CSV fallback"
        except Exception as exc:
            # Never silently switch source on failure: report unavailable.
            return _unavailable(
                f"FRED {'API' if api_key else 'fredgraph CSV'} request failed: {exc}",
                series_id=series_id, observations=[],
                method="FRED API" if api_key else "fredgraph CSV fallback")
        by_date: dict[str, dict] = {}
        for obs_date_raw, raw_value, realtime_start, realtime_end in raw_records:
            obs_date = _parse_date(obs_date_raw)
            if obs_date is None:
                dropped += 1
                continue
            if obs_date > cutoff:
                continue  # future-dated / after the forecast cutoff
            if raw_value in {".", "", None}:
                value = None  # provider-reported missing, kept as missing
            else:
                try:
                    value = float(raw_value)
                except (TypeError, ValueError):
                    dropped += 1
                    continue
                if not math.isfinite(value):
                    dropped += 1
                    continue
            by_date[obs_date.isoformat()] = {
                "date": obs_date.isoformat(),
                "value": value,
                "realtime_start": realtime_start,
                "realtime_end": realtime_end,
                "provenance": provenance(
                    source, series_id,
                    f"https://fred.stlouisfed.org/series/{series_id}",
                    retrieved_at=retrieved_at, from_cache=from_cache),
            }
        records = [by_date[key] for key in sorted(by_date, reverse=True)][:limit]
        if not records:
            return _unavailable(
                f"FRED returned no observations for {series_id} on/before "
                f"{cutoff.isoformat()}",
                series_id=series_id, observations=[], method=method,
                freshness=None, dropped_malformed_records=dropped)
        limitations = ["Observation dates are period starts, not publication dates"]
        if method != "FRED API":
            limitations.append(
                "fredgraph CSV fallback: no vintage/realtime dates, so revised "
                "values cannot be distinguished from first releases")
        return {"status": "ok", "series_id": series_id,
                "title": FRED_SERIES[series_id], "method": method,
                "observations": records,
                "freshness": records[0]["date"],
                "as_of": cutoff.isoformat(),
                "dropped_malformed_records": dropped,
                "limitations": limitations}


class GDELTConnector:
    def __init__(self, fetcher: Callable[..., Any] = fetch_json):
        self.fetcher = fetcher

    def search(self, query: str, limit: int = 20, timespan: str = "7d",
               as_of: str | date | datetime | None = None) -> dict:
        url = ("https://api.gdeltproject.org/api/v2/doc/doc"
               f"?query={quote(query)}&mode=artlist&format=json"
               f"&maxrecords={_clamp_limit(limit, 250)}&timespan={quote(timespan)}&sort=datedesc")
        try:
            payload, retrieved_at, from_cache = _call_fetcher(
                self.fetcher, fetch_json, fetch_json_with_meta, url,
                ttl_seconds=900, retries=1)
        except Exception as exc:
            return {"status": "unavailable", "query": query, "articles": [],
                    "reason": str(exc)[:500],
                    "limitations": ["Provider unavailable or rate-limited; no fabricated events returned"]}
        if not isinstance(payload, dict) or not isinstance(payload.get("articles", []), list):
            return {"status": "unavailable", "query": query, "articles": [],
                    "reason": "GDELT payload is malformed",
                    "limitations": ["Provider returned a malformed payload; no fabricated events returned"]}
        cutoff = None
        if as_of is not None:
            cutoff = as_of if isinstance(as_of, datetime) else \
                datetime.combine(_parse_date(as_of) or date.max,
                                 datetime.max.time(), tzinfo=timezone.utc)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        articles = []
        seen_urls = set()
        dropped = 0
        for item in payload.get("articles", []):
            if not isinstance(item, dict) or not item.get("url") or not item.get("title"):
                dropped += 1
                continue
            if item["url"] in seen_urls:
                continue
            published = None
            raw_seen = item.get("seendate")
            if isinstance(raw_seen, str):
                try:
                    published = datetime.strptime(
                        raw_seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                except ValueError:
                    published = None
            if published is not None and published > now:
                dropped += 1
                continue  # future-dated: never leak into evidence
            if cutoff is not None and (published is None or published > cutoff):
                continue
            seen_urls.add(item["url"])
            articles.append({
                "title": item.get("title"), "url": item.get("url"),
                "domain": item.get("domain"), "language": item.get("language"),
                "source_country": item.get("sourcecountry"),
                "published_at": item.get("seendate"),
                "provenance": provenance("GDELT DOC API", str(item.get("url")), url,
                                         retrieved_at=retrieved_at,
                                         from_cache=from_cache, query=query),
            })
        limitations = ["Discovery source only; verify material events against primary sources"]
        if not articles:
            limitations.append("No matching GDELT articles returned for query")
        return {"status": "ok", "query": query, "articles": articles,
                "freshness": articles[0]["published_at"] if articles else None,
                "dropped_malformed_or_future_records": dropped,
                "limitations": limitations}


def connector_status() -> dict:
    cache_files = list(CACHE_DIR.glob("*.json")) if CACHE_DIR.exists() else []
    # "configured" means credentials/endpoints are set up. This endpoint does
    # not call the providers, so it must not claim they are live.
    return {
        "connector_version": CONNECTOR_VERSION,
        "connectors": {
            "sec_edgar": {"status": "configured", "auth": "User-Agent header",
                          "user_agent_configured": bool(SEC_EDGAR_USER_AGENT),
                          "live_verified_by_this_endpoint": False},
            "fred": {"status": "configured",
                     "method": "FRED API" if os.getenv("FRED_API_KEY") else "fredgraph CSV fallback",
                     "api_key_configured": bool(os.getenv("FRED_API_KEY")),
                     "live_verified_by_this_endpoint": False},
            "gdelt": {"status": "configured", "auth": "none",
                      "live_verified_by_this_endpoint": False},
            "stooq_market_prices": {"status": "configured", "auth": "none",
                                    "note": "Research/demo daily OHLCV; not a licensed institutional feed",
                                    "live_verified_by_this_endpoint": False},
            "yahoo_news_market": {"status": "existing", "auth": "none",
                                  "note": "Existing RSS/chart paths remain; licensed provider still required for backtesting",
                                  "live_verified_by_this_endpoint": False},
        },
        "cache": {"directory": str(CACHE_DIR), "entries": len(cache_files)},
        "guardrails": [
            "No fabricated values on provider failure",
            "Every record carries provenance and retrieval timestamp",
            "GDELT is discovery only, not primary evidence",
            "API keys come from environment variables only",
            "Configured does not mean live-verified; check each connector result status",
        ],
    }


class MarketPriceConnector:
    """Daily OHLCV from Stooq public CSV.

    This is a configured market-data source for research/demo use. It is not
    a licensed institutional feed and must not be represented as one for
    backtesting or redistribution.
    """
    def __init__(self, text_fetcher: Callable[..., str] = fetch_text):
        self.text_fetcher = text_fetcher

    def daily_prices(self, ticker: str, limit: int = 30,
                     as_of: str | date | None = None) -> dict:
        symbol = f"{ticker.lower()}.us"
        url = f"https://stooq.com/q/d/l/?s={quote(symbol)}&i=d"
        limit = _clamp_limit(limit, 1000)
        cutoff = _parse_date(as_of) if as_of else datetime.now(timezone.utc).date()
        try:
            text, retrieved_at, from_cache = _call_fetcher(
                self.text_fetcher, fetch_text, fetch_text_with_meta, url,
                ttl_seconds=3600, retries=1)
            if not isinstance(text, str):
                raise ValueError("Stooq payload is not text")
            rows = list(csv.DictReader(io.StringIO(text)))
        except Exception as exc:
            return {"status": "unavailable", "ticker": ticker.upper(), "prices": [],
                    "reason": str(exc)[:500],
                    "limitations": ["Market price provider unavailable; no fabricated prices returned"]}
        by_date: dict[str, dict] = {}
        dropped = 0
        for item in rows:
            price_date = _parse_date(item.get("Date")) if isinstance(item, dict) else None
            if price_date is None:
                dropped += 1
                continue
            if price_date > cutoff:
                continue  # future-dated / after the forecast cutoff
            try:
                record = {
                    "date": price_date.isoformat(),
                    "open": float(item["Open"]), "high": float(item["High"]),
                    "low": float(item["Low"]), "close": float(item["Close"]),
                    "volume": float(item["Volume"]),
                    "provenance": provenance(
                        "Stooq daily CSV (research/demo, not licensed institutional feed)",
                        symbol, url, retrieved_at=retrieved_at,
                        from_cache=from_cache, ticker=ticker.upper()),
                }
            except (KeyError, TypeError, ValueError):
                dropped += 1
                continue
            if not all(math.isfinite(record[k]) for k in
                       ("open", "high", "low", "close", "volume")) \
                    or record["volume"] < 0:
                dropped += 1
                continue
            by_date[record["date"]] = record
        prices = [by_date[key] for key in sorted(by_date, reverse=True)][:limit]
        limitations = ["Stooq public CSV is not a licensed institutional market-data feed"]
        if dropped:
            limitations.append(f"{dropped} malformed Stooq row(s) dropped, not repaired")
        if not prices:
            limitations.append("No usable Stooq prices returned; none fabricated")
        return {"status": "ok" if prices else "unavailable", "ticker": ticker.upper(),
                "prices": prices, "freshness": prices[0]["date"] if prices else None,
                "as_of": cutoff.isoformat(),
                "dropped_malformed_records": dropped,
                "limitations": limitations}
