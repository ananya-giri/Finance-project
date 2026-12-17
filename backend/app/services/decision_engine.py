"""Decision engine utilities for FinIntel's multi-agent architecture.

Provides domain-calibrated freshness scoring, evidence-weighted vs equal-weight
signal aggregation with redundancy damping, multi-metric disagreement detection,
reliable abstention (INSUFFICIENT_EVIDENCE) gates, and run telemetry metrics.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable


FRESHNESS_POLICIES: dict[str, dict[str, float]] = {
    "news": {"fresh_days": 2.0, "aging_days": 7.0, "stale_days": 14.0, "floor": 0.25},
    "market_price": {"fresh_days": 4.0, "aging_days": 10.0, "stale_days": 30.0, "floor": 0.25},
    "macro": {"fresh_days": 45.0, "aging_days": 90.0, "stale_days": 180.0, "floor": 0.30},
    # Annual reports cover a 365-day fiscal cycle plus ~90-100d reporting lag; match document_rag annual tolerance.
    "financial_filing": {"fresh_days": 120.0, "aging_days": 365.0, "stale_days": 465.0, "floor": 0.30},
    "document_rag": {"fresh_days": 120.0, "aging_days": 365.0, "stale_days": 540.0, "floor": 0.30},
    "ml_model": {"fresh_days": 180.0, "aging_days": 365.0, "stale_days": 540.0, "floor": 0.35},
    "default": {"fresh_days": 30.0, "aging_days": 90.0, "stale_days": 180.0, "floor": 0.30},
}

DEFAULT_SOURCE_GROUP: dict[str, str] = {
    "financial_data": "sec_fundamentals",
    "financial_health": "sec_fundamentals",
    "FINANCIAL_ANALYSIS": "sec_fundamentals",
    "market_data": "market_macro",
    "ECONOMIC_INTELLIGENCE": "market_macro",
    "news_event": "news_discovery",
    "GEOPOLITICAL_RISK": "geopolitical_events",
    "INDUSTRY_INTELLIGENCE": "industry_sector",
    "document_rag": "verified_documents",
    "ml_forecasting": "ml_phase3",
    "FORECASTING": "forecasting_projections",
    "scenario_risk": "derived_scenario",
    "explainability": "shap_explainability",
    "EXPLAINABILITY": "shap_explainability",
}

DEFAULT_INDEPENDENCE_FACTOR: dict[str, float] = {
    "scenario_risk": 0.60,
    "news_event": 0.65,
}

USABLE_STATUSES = {"ok", "incomplete", "completed"}
STALE_THRESHOLD_SCORE = 0.50


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def parse_timestamp(value: Any) -> datetime | None:
    """Parse ISO dates/datetimes, GDELT compact UTC strings, or date objects."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    # GDELT compact format e.g. 20261215T120000Z
    if re.fullmatch(r"\d{8}T\d{6}Z?", text):
        fmt = "%Y%m%dT%H%M%SZ" if text.endswith("Z") else "%Y%m%dT%H%M%S"
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    # Standard ISO formats
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # Date-only prefix fallback (e.g. "2026-11-26 18:00:22.441758")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def assess_freshness(
    value: Any,
    category: str = "default",
    reference_time: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate age and freshness score in [0.15, 1.0] under a domain SLA."""
    policy = FRESHNESS_POLICIES.get(category, FRESHNESS_POLICIES["default"])
    ref = reference_time or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    parsed = parse_timestamp(value)
    if parsed is None:
        return {
            "timestamp": str(value) if value else None,
            "age_days": None,
            "status": "unknown",
            "score": 0.50,
            "category": category,
            "stale": False,
        }

    delta_days = (ref - parsed).total_seconds() / 86400.0
    age_days = max(0.0, round(delta_days, 2))
    fresh_d = policy["fresh_days"]
    aging_d = policy["aging_days"]
    stale_d = policy["stale_days"]
    floor = policy["floor"]

    if age_days <= fresh_d:
        status = "fresh"
        score = 1.0
    elif age_days <= aging_d:
        status = "aging"
        ratio = (age_days - fresh_d) / max(1e-9, aging_d - fresh_d)
        score = 1.0 - 0.35 * ratio  # decays 1.0 -> 0.65
    elif age_days <= stale_d:
        status = "stale"
        ratio = (age_days - aging_d) / max(1e-9, stale_d - aging_d)
        score = 0.65 - (0.65 - floor) * ratio  # decays 0.65 -> floor
    else:
        status = "stale"
        excess = min(1.0, (age_days - stale_d) / max(1.0, stale_d))
        score = max(0.15, floor * (1.0 - 0.40 * excess))

    return {
        "timestamp": parsed.date().isoformat() if parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0 else parsed.isoformat(),
        "age_days": age_days,
        "status": status,
        "score": round(score, 4),
        "category": category,
        "stale": status == "stale",
    }


def combine_freshness(
    assessments: Iterable[dict[str, Any]],
    category: str = "default",
) -> dict[str, Any]:
    """Combine multiple component freshness records into an aggregate summary."""
    valid = [a for a in assessments if a]
    if not valid:
        return {
            "timestamp": None,
            "age_days": None,
            "status": "unknown",
            "score": 0.50,
            "category": category,
            "stale": False,
        }
    known = [a for a in valid if a.get("age_days") is not None]
    avg_score = sum(float(a.get("score", 0.5)) for a in valid) / len(valid)
    min_score = min(float(a.get("score", 0.5)) for a in valid)
    # Blend mean and min so one severely stale component visibly lowers score.
    score = round(0.65 * avg_score + 0.35 * min_score, 4)
    if any(a.get("status") == "stale" for a in valid):
        status = "stale" if score < 0.60 else "aging"
    elif known and all(a.get("status") == "fresh" for a in known):
        status = "fresh"
    elif known:
        status = "aging"
    else:
        status = "unknown"

    newest = min(known, key=lambda a: a["age_days"]) if known else None
    oldest = max(known, key=lambda a: a["age_days"]) if known else None
    return {
        "timestamp": newest.get("timestamp") if newest else None,
        "age_days": oldest.get("age_days") if oldest else None,
        "newest_age_days": newest.get("age_days") if newest else None,
        "status": status,
        "score": score,
        "category": category,
        "stale": status == "stale",
    }


def status_reliability(status: str | None) -> float:
    norm = str(status or "").lower().strip()
    if norm in {"ok", "completed"}:
        return 1.0
    if norm in {"incomplete", "partial"}:
        return 0.50
    return 0.0


def _extract_freshness_details(payload: dict[str, Any], reference_time: datetime | None) -> dict[str, Any]:
    results = payload.get("results") or {}
    details = results.get("freshness_details")
    if isinstance(details, dict) and isinstance(details.get("score"), (int, float)):
        return details
    agent = str(payload.get("agent") or payload.get("agent_id") or "")
    cat_map = {
        "financial_data": "financial_filing",
        "financial_health": "financial_filing",
        "FINANCIAL_ANALYSIS": "financial_filing",
        "market_data": "market_price",
        "ECONOMIC_INTELLIGENCE": "macro",
        "news_event": "news",
        "GEOPOLITICAL_RISK": "news",
        "INDUSTRY_INTELLIGENCE": "market_price",
        "document_rag": "document_rag",
        "ml_forecasting": "ml_model",
        "FORECASTING": "financial_filing",
        "explainability": "ml_model",
    }
    category = cat_map.get(agent, "default")
    return assess_freshness(payload.get("data_freshness"), category=category, reference_time=reference_time)


def _resolve_source_group(payload: dict[str, Any]) -> str:
    agent = str(payload.get("agent") or payload.get("agent_id") or "unknown")
    results = payload.get("results") or {}
    if results.get("source_group"):
        return str(results["source_group"])
    if agent == "scenario_risk":
        upstream = results.get("upstream_directional_sources") or []
        if len(upstream) == 1:
            return DEFAULT_SOURCE_GROUP.get(str(upstream[0]), str(upstream[0]))
    return DEFAULT_SOURCE_GROUP.get(agent, agent)


def aggregate_evidence(
    outputs: list[dict[str, Any]],
    reference_time: datetime | None = None,
) -> dict[str, Any]:
    """Compute evidence-weighted and equal-weight aggregations side by side.

    Weight formula per usable directional agent i:
        w_i = quality_i * completeness_i * freshness_i
              * (1 - 0.55 * uncertainty_i) * status_reliability_i * independence_i
    """
    usable_items: list[dict[str, Any]] = []
    for out in outputs:
        status_norm = str(out.get("status") or "").lower().strip()
        signal = out.get("signal")
        if status_norm not in USABLE_STATUSES or signal is None:
            continue
        agent_name = str(out.get("agent") or out.get("agent_id") or "unknown")
        quality = clamp(out.get("evidence_quality", 0.0))
        completeness = clamp(out.get("data_completeness", 0.0))
        freshness_info = _extract_freshness_details(out, reference_time)
        freshness_score = clamp(freshness_info.get("score", 0.5), 0.10, 1.0)
        uncertainty_raw = out.get("prediction_uncertainty")
        uncertainty = clamp(1.0 - quality if uncertainty_raw is None else uncertainty_raw)
        uncertainty_factor = max(0.20, 1.0 - 0.55 * uncertainty)
        rel_factor = status_reliability(status_norm)
        results = out.get("results") or {}
        indep_factor = float(
            results.get("independence_factor", DEFAULT_INDEPENDENCE_FACTOR.get(agent_name, 1.0))
        )
        raw_weight = (
            quality * completeness * freshness_score * uncertainty_factor * rel_factor * indep_factor
        )
        usable_items.append({
            "agent": agent_name,
            "status": status_norm,
            "signal": clamp(float(signal), -1.0, 1.0),
            "evidence_quality": quality,
            "data_completeness": completeness,
            "freshness_score": freshness_score,
            "freshness_status": freshness_info.get("status", "unknown"),
            "uncertainty": uncertainty,
            "status_reliability": rel_factor,
            "independence_factor": round(indep_factor, 4),
            "source_group": _resolve_source_group(out),
            "raw_weight": raw_weight,
        })

    if not usable_items:
        return {
            "usable_count": 0,
            "usable_agents": [],
            "independent_groups": [],
            "weighted_signal": None,
            "equal_weight_signal": None,
            "signal_delta_vs_equal": None,
            "total_weight": 0.0,
            "effective_agent_count": 0.0,
            "weighted_quality": 0.0,
            "weighted_completeness": 0.0,
            "weighted_freshness": 0.0,
            "max_usable_freshness": 0.0,
            "weighted_uncertainty": 1.0,
            "items": [],
            "per_agent_weights": {},
            "equal_weights": {},
        }

    total_weight = sum(item["raw_weight"] for item in usable_items)
    n = len(usable_items)
    equal_w = 1.0 / n
    equal_weight_signal = sum(item["signal"] for item in usable_items) / n

    if total_weight <= 1e-9:
        for item in usable_items:
            item["normalized_weight"] = 0.0
            item["equal_weight"] = round(equal_w, 4)
        return {
            "usable_count": n,
            "usable_agents": [item["agent"] for item in usable_items],
            "independent_groups": sorted({item["source_group"] for item in usable_items}),
            "weighted_signal": None,
            "equal_weight_signal": round(equal_weight_signal, 4),
            "signal_delta_vs_equal": None,
            "total_weight": 0.0,
            "effective_agent_count": 0.0,
            "weighted_quality": 0.0,
            "weighted_completeness": 0.0,
            "weighted_freshness": 0.0,
            "max_usable_freshness": max(item["freshness_score"] for item in usable_items),
            "weighted_uncertainty": 1.0,
            "items": usable_items,
            "per_agent_weights": {item["agent"]: 0.0 for item in usable_items},
            "equal_weights": {item["agent"]: round(equal_w, 4) for item in usable_items},
        }

    for item in usable_items:
        item["normalized_weight"] = item["raw_weight"] / total_weight
        item["equal_weight"] = equal_w

    weighted_signal = sum(item["signal"] * item["normalized_weight"] for item in usable_items)
    sum_w_sq = sum(item["raw_weight"] ** 2 for item in usable_items)
    effective_n = (total_weight ** 2) / sum_w_sq if sum_w_sq > 1e-12 else 0.0

    weighted_quality = sum(item["evidence_quality"] * item["normalized_weight"] for item in usable_items)
    weighted_completeness = sum(item["data_completeness"] * item["normalized_weight"] for item in usable_items)
    weighted_freshness = sum(item["freshness_score"] * item["normalized_weight"] for item in usable_items)
    weighted_uncertainty = sum(item["uncertainty"] * item["normalized_weight"] for item in usable_items)
    max_usable_freshness = max(item["freshness_score"] for item in usable_items)

    return {
        "usable_count": n,
        "usable_agents": [item["agent"] for item in usable_items],
        "independent_groups": sorted({item["source_group"] for item in usable_items}),
        "weighted_signal": round(weighted_signal, 4),
        "equal_weight_signal": round(equal_weight_signal, 4),
        "signal_delta_vs_equal": round(weighted_signal - equal_weight_signal, 4),
        "total_weight": round(total_weight, 4),
        "effective_agent_count": round(effective_n, 4),
        "weighted_quality": round(weighted_quality, 4),
        "weighted_completeness": round(weighted_completeness, 4),
        "weighted_freshness": round(weighted_freshness, 4),
        "max_usable_freshness": round(max_usable_freshness, 4),
        "weighted_uncertainty": round(weighted_uncertainty, 4),
        "items": [
            {
                **item,
                "raw_weight": round(item["raw_weight"], 4),
                "normalized_weight": round(item["normalized_weight"], 4),
                "equal_weight": round(item["equal_weight"], 4),
            }
            for item in usable_items
        ],
        "per_agent_weights": {item["agent"]: round(item["normalized_weight"], 4) for item in usable_items},
        "equal_weights": {item["agent"]: round(equal_w, 4) for item in usable_items},
    }


def equal_weight_aggregation(outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Naive equal-weight baseline over all directional usable agents."""
    usable = [
        o for o in outputs
        if str(o.get("status") or "").lower().strip() in USABLE_STATUSES and o.get("signal") is not None
    ]
    if not usable:
        return {"signal": None, "usable_count": 0, "weights": {}}
    n = len(usable)
    mean = sum(float(o["signal"]) for o in usable) / n
    return {
        "signal": round(mean, 4),
        "usable_count": n,
        "weights": {str(o.get("agent") or o.get("agent_id")): round(1.0 / n, 4) for o in usable},
    }


def detect_disagreement(aggregate: dict[str, Any]) -> dict[str, Any]:
    """Detect signal spread, high-weight conflicts, and opposing polarity camps."""
    items = aggregate.get("items") or []
    if len(items) < 2:
        return {
            "weighted_std": 0.0,
            "unweighted_std": 0.0,
            "raw_range": 0.0,
            "effective_range": 0.0,
            "opposing_polarity_conflict": 0.0,
            "disagreement_score": 0.0,
            "severity": "none",
            "conflict_pairs": [],
        }

    signals = [item["signal"] for item in items]
    weights = [item["normalized_weight"] for item in items]
    w_sum = sum(weights)
    if w_sum <= 1e-9:
        weights = [1.0 / len(items)] * len(items)
    w_mean = sum(s * w for s, w in zip(signals, weights))
    weighted_var = sum(w * (s - w_mean) ** 2 for s, w in zip(signals, weights))
    weighted_std = math.sqrt(max(0.0, weighted_var))

    u_mean = sum(signals) / len(signals)
    unweighted_std = math.sqrt(sum((s - u_mean) ** 2 for s in signals) / len(signals))
    raw_range = max(signals) - min(signals)

    significant = [item for item in items if item["normalized_weight"] >= 0.10]
    if len(significant) < 2:
        significant = items
    sig_signals = [item["signal"] for item in significant]
    effective_range = max(sig_signals) - min(sig_signals)

    bull_mass = sum(item["normalized_weight"] * item["signal"] for item in items if item["signal"] > 0.10)
    bear_mass = sum(item["normalized_weight"] * abs(item["signal"]) for item in items if item["signal"] < -0.10)
    pos_signals = [item["signal"] for item in significant if item["signal"] > 0.10]
    neg_signals = [abs(item["signal"]) for item in significant if item["signal"] < -0.10]
    if bull_mass > 0 and bear_mass > 0 and pos_signals and neg_signals:
        balance = (2.0 * min(bull_mass, bear_mass)) / (bull_mass + bear_mass)
        min_side_strength = min(max(pos_signals), max(neg_signals))
        magnitude_scale = min(1.0, min_side_strength / 0.45)
        polarity_conflict = balance * magnitude_scale
    else:
        polarity_conflict = 0.0

    conflict_pairs = []
    for i in range(len(significant)):
        for j in range(i + 1, len(significant)):
            a, b = significant[i], significant[j]
            gap = abs(a["signal"] - b["signal"])
            opposite = (a["signal"] > 0.15 and b["signal"] < -0.15) or (a["signal"] < -0.15 and b["signal"] > 0.15)
            if opposite or gap >= 0.90:
                conflict_pairs.append({
                    "agents": [a["agent"], b["agent"]],
                    "signals": [round(a["signal"], 3), round(b["signal"], 3)],
                    "gap": round(gap, 3),
                    "opposing_signs": opposite,
                })
    conflict_pairs.sort(key=lambda pair: pair["gap"], reverse=True)

    std_norm = min(1.0, weighted_std / 0.70)
    range_norm = min(1.0, effective_range / 2.0)
    disagreement_score = min(
        1.0,
        0.35 * std_norm
        + 0.25 * range_norm
        + 0.40 * polarity_conflict,
    )
    if disagreement_score >= 0.68:
        severity = "severe"
    elif disagreement_score >= 0.45:
        severity = "high"
    elif disagreement_score >= 0.25:
        severity = "moderate"
    elif disagreement_score > 0.05:
        severity = "low"
    else:
        severity = "none"

    return {
        "weighted_std": round(weighted_std, 4),
        "unweighted_std": round(unweighted_std, 4),
        "raw_range": round(raw_range, 4),
        "effective_range": round(effective_range, 4),
        "opposing_polarity_conflict": round(polarity_conflict, 4),
        "disagreement_score": round(disagreement_score, 4),
        "severity": severity,
        "conflict_pairs": conflict_pairs,
    }


def evaluate_abstention(
    outputs: list[dict[str, Any]],
    aggregate: dict[str, Any],
    disagreement: dict[str, Any],
    *,
    min_usable_agents: int = 2,
    min_effective_agents: float = 1.45,
    min_overall_completeness: float = 0.25,
    min_weighted_completeness: float = 0.35,
    min_weighted_quality: float = 0.40,
    min_freshness_score: float = 0.42,
    max_disagreement_score: float = 0.68,
    max_weighted_uncertainty: float = 0.78,
) -> dict[str, Any]:
    """Determine whether the supervisor must abstain with INSUFFICIENT_EVIDENCE."""
    reasons: list[str] = []
    gates: list[str] = []

    usable_count = aggregate.get("usable_count", 0)
    independent_groups = aggregate.get("independent_groups") or []
    effective_n = aggregate.get("effective_agent_count", 0.0)
    total_weight = aggregate.get("total_weight", 0.0)

    if usable_count < min_usable_agents:
        gates.append("insufficient_directional_agents")
        reasons.append(
            f"Only {usable_count} usable directional agent(s); at least {min_usable_agents} required."
        )
    elif len(independent_groups) < 2:
        gates.append("insufficient_independent_sources")
        reasons.append(
            f"Directional signals come from only {len(independent_groups)} independent source group "
            f"({', '.join(independent_groups)}); at least 2 independent sources required."
        )
    elif effective_n < min_effective_agents:
        gates.append("low_effective_sample_size")
        reasons.append(
            f"Effective agent count is {effective_n:.2f} (< {min_effective_agents:.2f}); "
            "one source dominates without sufficient corroboration."
        )

    non_rec = [o for o in outputs if str(o.get("agent") or "") != "recommendation_consensus"]
    mean_completeness_all = (
        sum(clamp(o.get("data_completeness", 0.0)) for o in non_rec) / len(non_rec)
        if non_rec else 0.0
    )
    weighted_completeness = aggregate.get("weighted_completeness", 0.0)
    if mean_completeness_all < min_overall_completeness or (usable_count > 0 and weighted_completeness < min_weighted_completeness):
        gates.append("low_data_completeness")
        reasons.append(
            f"Data completeness too low (overall {mean_completeness_all:.2f}, weighted {weighted_completeness:.2f})."
        )

    weighted_quality = aggregate.get("weighted_quality", 0.0)
    if usable_count > 0 and (weighted_quality < min_weighted_quality or total_weight < 0.15):
        gates.append("low_evidence_quality")
        reasons.append(
            f"Evidence quality too low (weighted quality {weighted_quality:.2f}, total weight {total_weight:.2f})."
        )

    weighted_freshness = aggregate.get("weighted_freshness", 0.0)
    max_usable_freshness = aggregate.get("max_usable_freshness", 0.0)
    if usable_count > 0 and (weighted_freshness < min_freshness_score or max_usable_freshness < min_freshness_score):
        gates.append("stale_evidence")
        reasons.append(
            f"Usable evidence is critically stale (weighted freshness {weighted_freshness:.2f}, "
            f"max {max_usable_freshness:.2f} < {min_freshness_score:.2f})."
        )

    if usable_count >= 2 and (
        disagreement["disagreement_score"] >= max_disagreement_score
        or (disagreement["weighted_std"] > 0.58 and disagreement["opposing_polarity_conflict"] > 0.50)
        or (disagreement["effective_range"] > 1.20 and disagreement["opposing_polarity_conflict"] > 0.55)
    ):
        gates.append("severe_disagreement")
        reasons.append(
            f"Severe inter-agent disagreement (score {disagreement['disagreement_score']:.2f}, "
            f"weighted std {disagreement['weighted_std']:.2f}, effective range {disagreement['effective_range']:.2f})."
        )

    weighted_uncertainty = aggregate.get("weighted_uncertainty", 1.0)
    if usable_count > 0 and weighted_uncertainty > max_weighted_uncertainty:
        gates.append("excessive_uncertainty")
        reasons.append(
            f"Aggregate uncertainty {weighted_uncertainty:.2f} exceeds ceiling {max_weighted_uncertainty:.2f}."
        )

    failed_agents = [
        str(o.get("agent") or o.get("agent_id"))
        for o in non_rec
        if str(o.get("status") or "").lower().strip() == "failed"
    ]
    by_name = {str(o.get("agent") or o.get("agent_id")): str(o.get("status") or "").lower().strip() for o in non_rec}
    if non_rec and len(failed_agents) >= max(2, math.ceil(len(non_rec) * 0.5)):
        gates.append("excessive_agent_failures")
        reasons.append(
            f"{len(failed_agents)}/{len(non_rec)} agents failed ({', '.join(failed_agents)})."
        )
    if (
        by_name.get("financial_data") in {"failed", "unavailable"}
        and by_name.get("market_data") in {"failed", "unavailable"}
    ):
        gates.append("primary_data_unavailable")
        reasons.append("Both primary financial_data and market_data agents are unavailable or failed.")

    return {
        "abstain": bool(gates),
        "gates_triggered": gates,
        "reasons": reasons,
    }


def benchmark_aggregation_methods(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare evidence-weighted aggregation vs equal-weight aggregation over labelled scenarios.

    Each scenario dict contains:
        name: str
        outputs: list[dict] (agent outputs)
        expected_signal: float in [-1, 1]
        reference_time: optional datetime
    """
    ew_errors = []
    eq_errors = []
    ew_correct_dir = 0
    eq_correct_dir = 0
    details = []

    for sc in scenarios:
        ref = sc.get("reference_time")
        expected = float(sc["expected_signal"])
        agg = aggregate_evidence(sc["outputs"], reference_time=ref)
        eq = equal_weight_aggregation(sc["outputs"])
        ew_sig = agg.get("weighted_signal")
        eq_sig = eq.get("signal")
        if ew_sig is None or eq_sig is None:
            continue
        ew_err = abs(ew_sig - expected)
        eq_err = abs(eq_sig - expected)
        ew_errors.append(ew_err)
        eq_errors.append(eq_err)
        expected_dir = 1 if expected > 0.1 else (-1 if expected < -0.1 else 0)
        ew_dir = 1 if ew_sig > 0.1 else (-1 if ew_sig < -0.1 else 0)
        eq_dir = 1 if eq_sig > 0.1 else (-1 if eq_sig < -0.1 else 0)
        if ew_dir == expected_dir:
            ew_correct_dir += 1
        if eq_dir == expected_dir:
            eq_correct_dir += 1
        details.append({
            "scenario": sc.get("name", "unnamed"),
            "expected_signal": round(expected, 4),
            "evidence_weighted_signal": ew_sig,
            "equal_weight_signal": eq_sig,
            "evidence_weighted_abs_error": round(ew_err, 4),
            "equal_weight_abs_error": round(eq_err, 4),
            "improvement": round(eq_err - ew_err, 4),
        })

    count = len(ew_errors)
    if count == 0:
        return {"scenario_count": 0, "details": []}
    ew_mae = sum(ew_errors) / count
    eq_mae = sum(eq_errors) / count
    ew_rmse = math.sqrt(sum(e ** 2 for e in ew_errors) / count)
    eq_rmse = math.sqrt(sum(e ** 2 for e in eq_errors) / count)
    return {
        "scenario_count": count,
        "evidence_weighted": {
            "mae": round(ew_mae, 4),
            "rmse": round(ew_rmse, 4),
            "directional_accuracy": round(ew_correct_dir / count, 4),
        },
        "equal_weight": {
            "mae": round(eq_mae, 4),
            "rmse": round(eq_rmse, 4),
            "directional_accuracy": round(eq_correct_dir / count, 4),
        },
        "mae_reduction": round(eq_mae - ew_mae, 4),
        "rmse_reduction": round(eq_rmse - ew_rmse, 4),
        "details": details,
    }


def compute_run_telemetry(
    agent_outputs: list[dict[str, Any]],
    validation_map: dict[str, list[str]],
    *,
    parallel_stage_ms: int = 0,
    total_execution_ms: int = 0,
    reference_time: datetime | None = None,
) -> dict[str, Any]:
    """Compute run-level execution time, success rate, schema validity, and quality telemetry."""
    status_counts = {
        "ok": 0,
        "incomplete": 0,
        "unavailable": 0,
        "failed": 0,
        "insufficient_evidence": 0,
    }
    agent_exec_ms: dict[str, int] = {}
    quality_per_agent: dict[str, float] = {}
    completeness_per_agent: dict[str, float] = {}
    freshness_per_agent: dict[str, dict[str, Any]] = {}
    schema_per_agent: dict[str, bool] = {}

    usable_qualities: list[float] = []
    usable_completeness: list[float] = []
    stale_agents: list[str] = []

    for out in agent_outputs:
        name = str(out.get("agent") or "unknown")
        status_norm = str(out.get("status") or "failed").lower().strip()
        if status_norm in status_counts:
            status_counts[status_norm] += 1
        else:
            status_counts[status_norm] = status_counts.get(status_norm, 0) + 1

        exec_ms = int(out.get("execution_time_ms") or 0)
        agent_exec_ms[name] = exec_ms

        q = clamp(out.get("evidence_quality", 0.0))
        c = clamp(out.get("data_completeness", 0.0))
        quality_per_agent[name] = round(q, 4)
        completeness_per_agent[name] = round(c, 4)
        if status_norm in USABLE_STATUSES:
            usable_qualities.append(q)
            usable_completeness.append(c)

        f_info = _extract_freshness_details(out, reference_time)
        freshness_per_agent[name] = {
            "status": f_info.get("status", "unknown"),
            "score": round(float(f_info.get("score", 0.5)), 4),
            "age_days": f_info.get("age_days"),
        }
        if f_info.get("stale") and status_norm in USABLE_STATUSES:
            stale_agents.append(name)

        errs = validation_map.get(name, [])
        schema_per_agent[name] = len(errs) == 0

    total = len(agent_outputs)
    valid_count = sum(1 for ok in schema_per_agent.values() if ok)
    usable_count = status_counts["ok"] + status_counts["incomplete"]
    non_rec = [o for o in agent_outputs if o.get("agent") != "recommendation_consensus"]
    non_rec_total = len(non_rec)
    non_rec_ok = sum(1 for o in non_rec if o.get("status") == "ok")
    non_rec_usable = sum(1 for o in non_rec if o.get("status") in USABLE_STATUSES)

    mean_q_all = sum(quality_per_agent.values()) / max(1, total)
    mean_q_usable = sum(usable_qualities) / max(1, len(usable_qualities)) if usable_qualities else 0.0
    mean_c_all = sum(completeness_per_agent.values()) / max(1, total)
    mean_c_usable = sum(usable_completeness) / max(1, len(usable_completeness)) if usable_completeness else 0.0
    freshness_scores = [v["score"] for v in freshness_per_agent.values()]
    mean_freshness = sum(freshness_scores) / max(1, len(freshness_scores))

    return {
        "total_execution_ms": int(total_execution_ms),
        "parallel_stage_ms": int(parallel_stage_ms),
        "sum_agent_execution_ms": sum(agent_exec_ms.values()),
        "agent_execution_ms": agent_exec_ms,
        "status_counts": status_counts,
        "success_rate": round(status_counts["ok"] / max(1, total), 4),
        "specialist_success_rate": round(non_rec_ok / max(1, non_rec_total), 4),
        "usable_rate": round(usable_count / max(1, total), 4),
        "specialist_usable_rate": round(non_rec_usable / max(1, non_rec_total), 4),
        "failure_rate": round((status_counts["failed"] + status_counts["unavailable"]) / max(1, total), 4),
        "schema_validity": {
            "valid_count": valid_count,
            "total_count": total,
            "validity_rate": round(valid_count / max(1, total), 4),
            "all_valid": valid_count == total,
            "per_agent": schema_per_agent,
            "errors": {k: v for k, v in validation_map.items() if v},
        },
        "evidence_quality": {
            "mean_all": round(mean_q_all, 4),
            "mean_usable": round(mean_q_usable, 4),
            "min_usable": round(min(usable_qualities), 4) if usable_qualities else 0.0,
            "per_agent": quality_per_agent,
        },
        "data_completeness": {
            "mean_all": round(mean_c_all, 4),
            "mean_usable": round(mean_c_usable, 4),
            "per_agent": completeness_per_agent,
        },
        "freshness": {
            "mean_score": round(mean_freshness, 4),
            "stale_agents": stale_agents,
            "per_agent": freshness_per_agent,
        },
    }
