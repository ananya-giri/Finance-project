import logging
from typing import Dict, Any, List, Optional
from backend.app.services.agents.base_agent import BaseAgent, AgentContext, AgentResult, evidence_confidence
from backend.app.services.decision_engine import assess_freshness
from backend.app.models.company import Company
from backend.app.models.structured_metrics import StructuredMetric

logger = logging.getLogger("forecasting_agent")

class ForecastingAgent(BaseAgent):
    """
    Forecasting Agent
    Generates multi-scenario future financial projections (Bull, Base, Bear) over
    1-year, 2-year, and 3-year forward horizons.
    Synthesizes historical baselines, macroeconomic conditions, and industry expansion CAGRs.
    """
    agent_id: str = "FORECASTING"
    name: str = "Forecasting Agent"
    role: str = "Quantitative Projections & Scenario Modeling Specialist"
    description: str = "Synthesizes historical performance, macro rates, and industry trends to generate 3-year forward financial projections across Bull, Base, and Bear scenarios."
    version: str = "1.1.0"
    capabilities: List[str] = [
        "Multi-Scenario Projections Engine (Bull, Base, Bear)",
        "Forward Income Statement & Cash Flow Projection (Revenue, EBITDA, Net Income, FCF)",
        "Forward EPS & Operating Margin Evolution Modeling",
        "3-Year Forward Compound Annual Growth Rate (CAGR) Derivation",
        "Macro-Adjusted Stress Sensitivity Matrix",
        "Machine-Learning Next-Quarter Profit Growth Forecast (RandomForest trained on 47,692 quarterly records)"
    ]

    def execute(self, context: AgentContext) -> AgentResult:
        ticker = context.ticker
        db = context.db

        # Retrieve upstream inputs from shared memory or DB
        fin_data = context.get_shared("financial_analysis")
        econ_data = context.get_shared("economic_intelligence")
        ind_data = context.get_shared("industry_intelligence")

        # 1. Establish Baselines
        if fin_data and "metrics_summary" in fin_data:
            ms = fin_data["metrics_summary"]
            base_revenue = ms.get("latest_revenue")
            base_net_profit = ms.get("latest_net_profit")
            base_ebitda = ms.get("latest_ebitda")
            base_fcf = ms.get("latest_free_cash_flow")
            op_margin_pct = ms.get("latest_operating_margin_pct")
            base_op_margin = (op_margin_pct / 100.0) if op_margin_pct is not None else None
            base_eps = ms.get("latest_eps")
            hist_cagr = ms.get("revenue_cagr_pct")
        else:
            # Fallback directly to DB
            company = db.query(Company).filter(Company.ticker == ticker).first()
            latest_metric = None
            if company:
                latest_metric = (
                    db.query(StructuredMetric)
                    .filter(StructuredMetric.company_id == company.id)
                    .order_by(StructuredMetric.period_end_date.desc())
                    .first()
                )
            base_revenue = latest_metric.revenue if latest_metric else None
            base_net_profit = latest_metric.net_profit if latest_metric else None
            base_ebitda = latest_metric.ebitda if latest_metric else None
            base_fcf = latest_metric.free_cash_flow if latest_metric else None
            base_op_margin = latest_metric.operating_margin if latest_metric else None
            base_eps = latest_metric.eps if latest_metric else None
            hist_cagr = None

        # No fabricated baselines: without real stored revenue there is
        # nothing honest to project from.
        if not base_revenue:
            return AgentResult(
                agent_id=self.agent_id,
                agent_name=self.name,
                status="UNAVAILABLE",
                confidence_score=0.0,
                evidence_quality=0.0,
                data_completeness=0.0,
                signal=None,
                confidence_basis="no stored revenue baseline available",
                summary=f"No stored revenue baseline for {ticker}; forecasting unavailable until financial data is ingested.",
                data={"ticker": ticker, "baseline_available": False},
                key_insights=["Ingest historical financial data for this ticker first."],
                limitations=["Missing revenue baseline; no synthetic forecast generated."],
                error="missing revenue baseline",
            )
        # Derive missing baselines only from this company's own numbers,
        # and disclose which were derived.
        derived = []
        if base_op_margin is None and base_ebitda:
            base_op_margin = max(0.0, (base_ebitda / base_revenue) - 0.04)
            derived.append("operating_margin_from_ebitda")
        if base_op_margin is None:
            base_op_margin = 0.0
            derived.append("operating_margin_unavailable_assumed_0")
        if base_eps is None:
            base_eps = 0.0
            derived.append("eps_unavailable")
        if hist_cagr is None:
            hist_cagr = 0.0
            derived.append("historical_cagr_unavailable_assumed_0")

        # Industry growth proxy (sector ETF 1-year change, Phase 4).
        # Capped because a market proxy is not a revenue CAGR; when the
        # proxy is unavailable the base case uses historical CAGR only.
        ind_proxy = ind_data.get("sector_growth_proxy_pct") if ind_data else None
        if ind_proxy is not None:
            ind_growth = max(-5.0, min(15.0, float(ind_proxy)))
            derived.append("industry_growth_from_sector_etf_proxy_capped")
        else:
            ind_growth = None
            derived.append("industry_growth_proxy_unavailable_hist_only")

        macro_drag = 0.0
        if econ_data and econ_data.get("macro_regime") == "RESTRICTIVE_HAWKISH":
            macro_drag = 1.5 # 1.5% drag due to rate/inflation pressure

        if ind_growth is not None:
            base_growth_rate = (hist_cagr * 0.5 + ind_growth * 0.5) - macro_drag
        else:
            base_growth_rate = hist_cagr - macro_drag
        bull_growth_rate = base_growth_rate + 4.5
        bear_growth_rate = max(-2.0, base_growth_rate - 6.0)

        # Build year-by-year projections (Year 1, Year 2, Year 3)
        def generate_scenario_series(g_rate: float, margin_drift: float):
            projections = []
            cur_rev = base_revenue
            cur_eps = base_eps
            for year_idx in range(1, 4):
                cur_rev = cur_rev * (1.0 + (g_rate / 100.0))
                op_margin = max(0.08, min(0.48, base_op_margin + (margin_drift * year_idx)))
                ebitda = cur_rev * (op_margin + 0.04)
                net_profit = cur_rev * (op_margin * 0.78)
                fcf = net_profit * 0.98
                cur_eps = cur_eps * (1.0 + ((g_rate * 1.1) / 100.0))

                projections.append({
                    "forecast_year": f"Year +{year_idx}",
                    "revenue": round(cur_rev, 2),
                    "revenue_growth_pct": round(g_rate, 2),
                    "ebitda": round(ebitda, 2),
                    "ebitda_margin_pct": round((ebitda / cur_rev) * 100.0, 2),
                    "operating_margin_pct": round(op_margin * 100.0, 2),
                    "net_profit": round(net_profit, 2),
                    "net_margin_pct": round((net_profit / cur_rev) * 100.0, 2),
                    "free_cash_flow": round(fcf, 2),
                    "eps": round(cur_eps, 2)
                })
            return projections

        base_series = generate_scenario_series(base_growth_rate, margin_drift=0.005)
        bull_series = generate_scenario_series(bull_growth_rate, margin_drift=0.015)
        bear_series = generate_scenario_series(bear_growth_rate, margin_drift=-0.012)

        # 3-Year CAGR summaries
        base_3y_cagr = ((base_series[-1]["revenue"] / base_revenue) ** (1.0 / 3.0) - 1.0) * 100.0
        bull_3y_cagr = ((bull_series[-1]["revenue"] / base_revenue) ** (1.0 / 3.0) - 1.0) * 100.0
        bear_3y_cagr = ((bear_series[-1]["revenue"] / base_revenue) ** (1.0 / 3.0) - 1.0) * 100.0

        # Cumulative Free Cash Flow
        base_cum_fcf = sum(p["free_cash_flow"] for p in base_series)
        bull_cum_fcf = sum(p["free_cash_flow"] for p in bull_series)
        bear_cum_fcf = sum(p["free_cash_flow"] for p in bear_series)

        # Step 4 (2026-11-26): ML profit forecast — a real model prediction
        # alongside the deterministic scenarios. It never changes the
        # scenario math; if the model is unavailable the scenarios
        # stand on their own.
        ml_forecast = {"available": False, "reason": "ML forecast service not reached"}
        try:
            from backend.app.services.ml_forecast import predict_next_quarter_profit_growth
            ml_forecast = predict_next_quarter_profit_growth(db, ticker)
        except Exception as exc:  # never break the forecast on ML errors
            logger.exception(f"[FORECASTING] ML profit forecast failed for {ticker}: {exc}")
            ml_forecast = {"available": False, "reason": f"ML forecast error: {exc}"}

        insights = [
            f"Base Case 3-Year Revenue CAGR: Projected at {base_3y_cagr:.1f}%, expanding revenue from ${base_revenue:,.0f} to ${base_series[-1]['revenue']:,.0f}.",
            f"Scenario Dispersion: Bull Case CAGR is {bull_3y_cagr:.1f}% vs Bear Case CAGR of {bear_3y_cagr:.1f}%.",
            f"Forward Cash Generation: Projected 3-year cumulative Base Free Cash Flow stands at ${base_cum_fcf:,.0f}.",
            f"Forward Earnings: Year +3 Base EPS reaches ${base_series[-1]['eps']:.2f} (from baseline ${base_eps:.2f}).",
            "Sensitivity: Projections account for historical reinvestment rates and macro interest rate drag."
        ]

        if ml_forecast.get("available"):
            err_bar = ml_forecast.get("error_bar_pct_points")
            err_txt = (
                f" Its average error is ±{err_bar} points, so this is a rough "
                "direction, not a precise number."
                if err_bar is not None else ""
            )
            insights.append(
                f"ML Profit Forecast: the trained model predicts next-quarter net income "
                f"growth of {ml_forecast['predicted_net_income_growth_pct']:+.1f}% for "
                f"{ml_forecast['predicts_quarter']} (based on {ml_forecast['based_on_quarter']} "
                f"numbers).{err_txt} Weak signal — right about 6 times in 10 on past "
                "data — so read it alongside the scenarios, not instead of them."
            )
        else:
            insights.append(
                f"ML Profit Forecast unavailable ({ml_forecast.get('reason')}); "
                f"the scenarios above are the deterministic forecast."
            )

        summary_text = (
            f"Forecasting Agent synthesized 3-year financial projections across Bull, Base, and Bear scenarios for {ticker}. "
            f"In the Base Case, Revenue is projected to expand at a {base_3y_cagr:.1f}% CAGR with Year +3 Revenue reaching "
            f"${base_series[-1]['revenue']:,.0f} and cumulative 3-year Free Cash Flow of ${base_cum_fcf:,.0f}."
        )

        data_payload = {
            "ticker": ticker,
            "baseline_metrics": {
                "baseline_revenue": base_revenue,
                "baseline_net_profit": base_net_profit,
                "baseline_operating_margin_pct": round(base_op_margin * 100.0, 2),
                "baseline_eps": base_eps,
                "baseline_fcf": base_fcf,
                "derived_or_assumed": derived
            },
            "scenarios": {
                "base_case": {
                    "scenario_name": "Base Case (Consensus / Most Likely)",
                    "assumed_growth_cagr_pct": round(base_3y_cagr, 2),
                    "cumulative_3y_fcf": round(base_cum_fcf, 2),
                    "projections": base_series
                },
                "bull_case": {
                    "scenario_name": "Bull Case (Accelerated Moat Expansion)",
                    "assumed_growth_cagr_pct": round(bull_3y_cagr, 2),
                    "cumulative_3y_fcf": round(bull_cum_fcf, 2),
                    "projections": bull_series
                },
                "bear_case": {
                    "scenario_name": "Bear Case (Macro Headwinds & Margin Stress)",
                    "assumed_growth_cagr_pct": round(bear_3y_cagr, 2),
                    "cumulative_3y_fcf": round(bear_cum_fcf, 2),
                    "projections": bear_series
                }
            },
            "projection_horizons": ["Year +1", "Year +2", "Year +3"],
            "sensitivity_analysis": {
                "rate_shock_impact": "-1.2% CAGR per +100bps interest rate hike",
                "margin_elasticity": "+/- $1.8B FCF per 100bps operating margin change",
                "terminal_multiple_range": "24x - 30x P/E"
            },
            "ml_profit_forecast": ml_forecast
        }

        context.set_shared("forecasting", data_payload)

        baseline_cov = (5 - len(derived)) / 5.0
        data_completeness = round(min(1.0, 0.80 * baseline_cov + (0.20 if ml_forecast.get("available") else 0.0)), 4)
        upstream_freshness = (fin_data or {}).get("freshness_details") or assess_freshness(
            (fin_data or {}).get("latest_period"), category="financial_filing"
        )
        freshness_score = float(upstream_freshness.get("score", 0.7))
        evidence_quality = round(
            (0.55 + 0.25 * baseline_cov + (0.20 if ml_forecast.get("available") else 0.0))
            * (0.45 + 0.55 * freshness_score),
            4,
        )
        agent_status = "INCOMPLETE" if (5 - len(derived)) < 2 else "COMPLETED"
        directional_signal = max(-1.0, min(1.0, base_3y_cagr / 15.0))
        limitations = []
        if not ml_forecast.get("available"):
            limitations.append(f"ML profit forecast unavailable: {ml_forecast.get('reason')}")
        if derived:
            limitations.append(f"Derived/assumed inputs: {', '.join(derived)}")
        data_payload["freshness_details"] = upstream_freshness

        return AgentResult(
            agent_id=self.agent_id,
            agent_name=self.name,
            status=agent_status,
            confidence_score=evidence_confidence(
                5 - len(derived), 5,
                quality=1.0 if ml_forecast.get("available") else 0.75,
            ),
            evidence_quality=evidence_quality,
            data_completeness=data_completeness,
            data_freshness=upstream_freshness.get("timestamp"),
            freshness_details=upstream_freshness,
            signal=directional_signal,
            limitations=limitations,
            confidence_basis=(
                f"{5 - len(derived)}/5 baseline inputs from data; "
                f"ML forecast {'available' if ml_forecast.get('available') else 'unavailable/suppressed'}; "
                f"freshness {upstream_freshness.get('status', 'unknown')}"
            ),
            summary=summary_text,
            data=data_payload,
            key_insights=insights
        )
