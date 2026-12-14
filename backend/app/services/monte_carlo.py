"""Phase 5: Monte Carlo scenario simulation.

Quarterly revenue growth and operating-margin change are simulated as
correlated normals. Parameters come from the company's own quarterly
history when available, else dataset medians (ml/phase5_elasticities.py:
median company rev-growth std 0.141, margin std 0.061, correlation
0.377, growth mean-reversion -0.24). Seeded for reproducibility.

This is a distribution around stated assumptions, not a forecast:
percentiles describe simulation spread under those assumptions.
"""

import json
import logging
import math
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_DEFAULTS = {
    "rev_growth_std": 0.1414,
    "op_margin_std": 0.0607,
    "correlation": 0.377,
    "mean_reversion": -0.24,
}


def _load_defaults() -> Dict[str, float]:
    path = Path(__file__).with_name("elasticities.json")
    try:
        payload = json.loads(path.read_text())
        vol = payload["volatility"]
        lag = payload["regressions"]["rev_growth"]["coefficients"]["lag_rev_growth"]["estimate"]
        return {
            "rev_growth_std": float(vol["rev_growth_std_median_company"]),
            "op_margin_std": float(vol["op_margin_std_median_company"]),
            "correlation": float(vol["corr_rev_growth_op_margin_change"]),
            "mean_reversion": float(lag),
        }
    except Exception:
        return dict(_DEFAULTS)


def _percentile(sorted_values: List[float], q: float) -> float:
    if not sorted_values:
        return float("nan")
    index = min(len(sorted_values) - 1, max(0, int(q * len(sorted_values))))
    return sorted_values[index]


def monte_carlo(
    db,
    ticker: str,
    quarters: int = 12,
    paths: int = 10000,
    shock_revenue_pct: float = 0.0,
    seed: int = 42,
) -> Dict[str, Any]:
    """Simulate revenue/profit paths for a ticker. Never raises."""
    from backend.app.models.company import Company
    from backend.app.models.structured_metrics import StructuredMetric

    ticker = (ticker or "").upper().strip()
    quarters = max(1, min(20, int(quarters)))
    paths = max(100, min(50000, int(paths)))
    try:
        company = db.query(Company).filter(Company.ticker == ticker).first()
        if not company:
            return {"available": False, "reason": f"ticker {ticker} not found"}
        history = (
            db.query(StructuredMetric)
            .filter(
                StructuredMetric.company_id == company.id,
                StructuredMetric.period_type == "QUARTERLY",
            )
            .order_by(StructuredMetric.period_end_date.asc())
            .all()
        )
        revenues = [m.revenue for m in history if m.revenue]
        if not revenues:
            return {"available": False, "reason": f"no quarterly revenue history for {ticker}"}
        margins = [m.operating_margin for m in history if m.operating_margin is not None]
        defaults = _load_defaults()

        growths = [
            max(-0.9, min(2.0, revenues[i] / revenues[i - 1] - 1.0))
            for i in range(1, len(revenues))
            if revenues[i - 1]
        ]
        if len(growths) >= 4:
            mu = sum(growths) / len(growths)
            sigma = math.sqrt(sum((g - mu) ** 2 for g in growths) / len(growths))
            param_source = f"company history ({len(growths)} quarterly growth observations)"
        else:
            mu, sigma = 0.02, defaults["rev_growth_std"]
            param_source = "dataset medians (insufficient company history)"
        mu = max(-0.10, min(0.15, mu))
        sigma = max(0.02, min(0.50, sigma))
        base_margin = margins[-1] if margins else 0.10
        margin_sigma = defaults["op_margin_std"]
        rho = max(-0.9, min(0.9, defaults["correlation"]))
        mean_reversion = defaults["mean_reversion"]

        rng = random.Random(seed)
        start_revenue = revenues[-1]
        final_revenues: List[float] = []
        final_profits: List[float] = []
        decline_paths = 0
        yearly: Dict[int, List[float]] = {q: [] for q in (4, 8, 12) if q <= quarters}
        for _ in range(paths):
            revenue = start_revenue
            margin = base_margin
            last_growth = growths[-1] if growths else mu
            for quarter in range(1, quarters + 1):
                z1 = rng.gauss(0.0, 1.0)
                z2 = rng.gauss(0.0, 1.0)
                growth = mu + mean_reversion * (last_growth - mu) + sigma * z1
                growth = max(-0.9, min(2.0, growth))
                if quarter <= 4 and shock_revenue_pct:
                    growth += (shock_revenue_pct / 100.0) / 4.0
                margin_change = margin_sigma * (rho * z1 + math.sqrt(1 - rho * rho) * z2)
                margin = max(-0.5, min(0.8, margin + margin_change))
                revenue *= 1.0 + growth
                last_growth = growth
                if quarter in yearly:
                    yearly[quarter].append(revenue)
            final_revenues.append(revenue)
            final_profits.append(revenue * margin)
            if revenue < start_revenue:
                decline_paths += 1

        final_revenues.sort()
        final_profits.sort()
        result: Dict[str, Any] = {
            "available": True,
            "ticker": ticker,
            "quarters": quarters,
            "paths": paths,
            "seed": seed,
            "shock_revenue_pct": shock_revenue_pct,
            "start_quarterly_revenue": start_revenue,
            "parameters": {
                "mean_quarterly_growth": round(mu, 4),
                "growth_std": round(sigma, 4),
                "base_operating_margin": round(base_margin, 4),
                "margin_change_std": margin_sigma,
                "correlation": rho,
                "mean_reversion": mean_reversion,
                "source": param_source,
            },
            "final_revenue_percentiles": {
                f"p{int(q * 100)}": round(_percentile(final_revenues, q), 2)
                for q in (0.05, 0.25, 0.50, 0.75, 0.95)
            },
            "final_quarterly_profit_percentiles": {
                f"p{int(q * 100)}": round(_percentile(final_profits, q), 2)
                for q in (0.05, 0.25, 0.50, 0.75, 0.95)
            },
            "probability_revenue_below_start": round(decline_paths / paths, 4),
            "note": (
                "Quarterly revenue is seasonal for many companies, which inflates "
                "growth volatility and can bias mean growth; treat percentiles as "
                "spread, not prediction. Simulation spread under stated assumptions (correlated normal "
                "growth/margin shocks), not a forecast or confidence interval "
                "for the real outcome."
            ),
        }
        for quarter, values in yearly.items():
            values.sort()
            result[f"revenue_p10_p50_p90_q{quarter}"] = [
                round(_percentile(values, q), 2) for q in (0.10, 0.50, 0.90)
            ]
        return result
    except Exception as exc:
        logger.exception("[MonteCarlo] failed for %s", ticker)
        return {"available": False, "reason": f"unexpected error: {exc}"}
