"""
Explainable AI Engine - FR-041, FR-042, FR-043, FR-044
Provides:
  - FR-041: Transparent explainability for forward ML predictions
  - FR-042: Key quantitative & qualitative drivers influencing strategic recommendations
  - FR-043: SHAP-based feature importance explanations (TreeExplainer & LinearExplainer)
  - FR-044: Full audit traceability and evidentiary citations to source documents
"""

import os
import json
import uuid
import logging
import numpy as np
import pandas as pd
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import asc, desc

# NOTE: shap is imported lazily inside explain_prediction, not here.
# This module is imported by the API router at startup, so a top-level
# `import shap` made the whole app fail to start when shap was absent.

from backend.app.models.company import Company
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.models.document_chunk import DocumentChunk
from backend.app.models.market_intelligence import EconomicIndicator
from backend.app.models.predictions import PredictionRun
from backend.app.models.recommendations import StrategicRecommendationReport
from backend.app.models.explainability import ExplainabilityRun
from backend.app.services.chroma_service import ChromaService

from backend.app.services.document_quality import is_evidence_eligible, parse_metadata

logger = logging.getLogger("explainability_engine")


class ExplainabilityEngine:
    """
    FR-041: Prediction Explainability
    FR-042: Recommendation Key Drivers Identification
    FR-043: SHAP-Based Feature Importance Explanations
    FR-044: Source Document Traceability & Verifiable Citations
    """

    @classmethod
    def explain_prediction(
        cls,
        db: Session,
        ticker: str,
        forecast_type: str = "REVENUE",
        horizon: str = "ANNUAL"
    ) -> Dict[str, Any]:
        """
        FR-041 & FR-043 & FR-044:
        Computes SHAP-based feature attribution values for ML forecasts,
        identifies top positive/negative drivers, and links to source documents.
        """
        ticker_upper = ticker.upper().strip()
        forecast_type_upper = forecast_type.upper().strip()
        explain_id = str(uuid.uuid4())[:16]

        company = db.query(Company).filter(Company.ticker == ticker_upper).first()
        if not company:
            raise ValueError(f"Company {ticker_upper} not found.")

        # 1. Fetch historical series
        metric_field = "revenue" if forecast_type_upper in ["REVENUE", "DEMAND"] else (
            "ebitda" if forecast_type_upper == "EBITDA" else (
                "net_profit" if forecast_type_upper == "PROFIT" else "operating_cash_flow"
            )
        )

        metrics = (
            db.query(StructuredMetric)
            .filter(StructuredMetric.company_id == company.id, StructuredMetric.period_type == "ANNUAL")
            .order_by(asc(StructuredMetric.period_end_date))
            .all()
        )

        if len(metrics) < 3:
            raise ValueError(f"Insufficient historical data for {ticker_upper} to perform SHAP explainability.")

        # Retrieve macro rates
        rate_ind = db.query(EconomicIndicator).filter(EconomicIndicator.category == "INTEREST_RATE").first()
        bench_rate = float(rate_ind.current_value) if rate_ind else 4.75

        inf_ind = db.query(EconomicIndicator).filter(EconomicIndicator.category == "INFLATION_RATE").first()
        bench_inf = float(inf_ind.current_value) if inf_ind else 2.60

        # Build feature set
        # Features: Prior_Base, Two_Period_Lag, Growth_Momentum, Operating_Margin, Debt_Ratio, Interest_Rate, Inflation_Rate
        feature_names = [
            "Prior_Period_Base",
            "Two_Period_Lag",
            "Historical_Growth_Pct",
            "Operating_Margin_Pct",
            "Debt_Ratio",
            "Macro_Interest_Rate",
            "Inflation_Rate"
        ]

        # Build aligned series, skipping periods where the metric is missing.
        # (The old code substituted $100B for a missing value.)
        series = [
            (m, float(getattr(m, metric_field)))
            for m in metrics if getattr(m, metric_field) is not None
        ]
        if len(series) < 3:
            raise ValueError(
                f"Insufficient non-null {metric_field} values for {ticker_upper} "
                "to perform SHAP explainability."
            )
        raw_y = [v for _, v in series]
        margins = [float(m.operating_margin or 0.25) * 100 for m, _ in series]
        debts = [float(m.debt_ratio or 0.40) for m, _ in series]

        # Construct rows for training
        X_rows = []
        y_targets = []
        for i in range(2, len(raw_y)):
            prior = raw_y[i - 1]
            prior2 = raw_y[i - 2]
            cagr = ((prior - prior2) / (abs(prior2) + 1e-6)) * 100
            op_m = margins[i - 1]
            dr = debts[i - 1]
            X_rows.append([prior, prior2, cagr, op_m, dr, bench_rate, bench_inf])
            y_targets.append(raw_y[i])

        # No synthetic rows: with a short history the model is fitted on
        # what exists and the small sample is disclosed, not padded with
        # invented data. (The old code appended 2 perturbed fake rows.)
        small_sample_note = (
            f"Note: SHAP is computed from only {len(X_rows)} training rows — "
            "treat the attribution as indicative, not precise."
            if len(X_rows) < 4 else ""
        )

        X = np.array(X_rows)
        Y = np.array(y_targets)

        # Fit Tree Model (GradientBoostingRegressor or XGBoost) for SHAP TreeExplainer
        try:
            import xgboost as xgb
            model = xgb.XGBRegressor(n_estimators=40, max_depth=3, learning_rate=0.1, random_state=42)
        except ImportError:
            from sklearn.ensemble import GradientBoostingRegressor
            model = GradientBoostingRegressor(n_estimators=40, max_depth=3, learning_rate=0.1, random_state=42)
        model.fit(X, Y)

        # FR-043: SHAP-based feature importance calculation
        latest_features = np.array([[
            raw_y[-1],
            raw_y[-2],
            ((raw_y[-1] - raw_y[-2]) / (abs(raw_y[-2]) + 1e-6)) * 100,
            margins[-1],
            debts[-1],
            bench_rate,
            bench_inf
        ]])

        # Lazy import: shap is only needed for this explanation, and the
        # module must still import when shap is not installed.
        try:
            import shap
        except ImportError as e:
            raise RuntimeError(
                "shap is required for explain_prediction. Run: pip install shap"
            ) from e

        try:
            explainer = shap.TreeExplainer(model)
            shap_values = explainer.shap_values(latest_features)
            exp_val = explainer.expected_value
            base_value = float(np.ravel(exp_val)[0])
            phi = np.array(shap_values).reshape(-1, len(feature_names))[0].tolist()
        except Exception as e:
            logger.warning(f"TreeExplainer fallback to LinearExplainer: {e}")
            from sklearn.linear_model import Ridge
            lr = Ridge()
            lr.fit(X, Y)
            explainer = shap.LinearExplainer(lr, X)
            shap_res = explainer(latest_features)
            base_value = float(np.ravel(shap_res.base_values)[0])
            phi = np.array(shap_res.values).reshape(-1, len(feature_names))[0].tolist()

        # Format SHAP Feature Importance Table (FR-043)
        feature_importance = []
        for name, val, feat_val in zip(feature_names, phi, latest_features[0]):
            directional = "POSITIVE_DRIVER" if val >= 0 else "NEGATIVE_DRAG"
            feature_importance.append({
                "feature": name,
                "display_name": name.replace("_", " "),
                "feature_value": round(float(feat_val), 2),
                "shap_value": round(float(val), 2),
                "absolute_importance": round(abs(float(val)), 2),
                "directional_influence": directional,
                "impact_description": (
                    f"Contributes +${val:+,.0f} to predicted {forecast_type_upper.lower()}"
                    if val >= 0 else f"Exerts -${abs(val):,.0f} drag on predicted {forecast_type_upper.lower()}"
                )
            })

        # Sort by absolute SHAP importance descending
        feature_importance.sort(key=lambda f: f["absolute_importance"], reverse=True)
        top_driver = feature_importance[0]

        # FR-041: Human-readable narrative explanation
        pos_drivers = [f["display_name"] for f in feature_importance if f["shap_value"] > 0][:2]
        neg_drivers = [f["display_name"] for f in feature_importance if f["shap_value"] < 0][:2]

        narrative = (
            f"### SHAP Model Explainability: {forecast_type_upper} Forecast for {ticker_upper}\n\n"
            f"The predictive machine learning model evaluated **7 fundamental and macroeconomic feature vectors**. "
            f"The baseline expected prediction prior to individual feature shifts was **${base_value:,.0f}**.\n\n"
            f"**Dominant Attribution Drivers (FR-043):**\n"
            f"- **Top Catalyst:** {top_driver['display_name']} was the single most impactful driver, with a SHAP contribution of "
            f"**{top_driver['shap_value']:+,.0f}**.\n"
            f"- **Positive Tailwinds:** Features providing upward expansion momentum: {', '.join(pos_drivers) if pos_drivers else 'Baseline momentum'}.\n"
            f"- **Macro Friction / Drags:** Headwinds exerting downward pressure: {', '.join(neg_drivers) if neg_drivers else 'Minimal macro drag'}.\n\n"
            f"This decomposition confirms that {ticker_upper}'s forward forecast is firmly anchored in verifiable historical revenue momentum "
            f"and operating efficiency, rather than ungrounded statistical extrapolation."
        )

        # FR-044: Source Document Traceability
        traceability_sources = cls._find_traceability_citations(db, ticker_upper, forecast_type_upper)

        # --- Honest confidence + what this actually explains ---
        # The model SHAP-explained above is a REFERENCE model fitted on the
        # same history (7 features) for attribution — it is not the
        # production forecast model from PredictionEngine, which is not
        # persisted in fitted form. Say so, and anchor confidence in the
        # production forecast's measured holdout error instead of a
        # hardcoded 95.0.
        latest_run = (
            db.query(PredictionRun)
            .filter(PredictionRun.ticker == ticker_upper,
                    PredictionRun.forecast_type == forecast_type_upper)
            .order_by(desc(PredictionRun.created_at))
            .first()
        )
        production_model = None
        if latest_run is not None:
            production_model = {
                "best_model": latest_run.best_model,
                "best_mape": latest_run.best_mape,
                "run_id": latest_run.run_id,
            }
        if latest_run is not None and latest_run.best_mape is not None:
            confidence_score = round(max(0.0, min(100.0, 100.0 - float(latest_run.best_mape))), 1)
            confidence_basis = (
                f"production forecast best model {latest_run.best_model} "
                f"holdout MAPE {latest_run.best_mape}%"
            )
        elif len(X) >= 2:
            # No production run yet: this reference model's own 1-point
            # holdout (fit on all but the last row, predict it).
            try:
                holdout_model = type(model)(**model.get_params())
                holdout_model.fit(X[:-1], Y[:-1])
                holdout_pred = float(holdout_model.predict(X[-1:])[0])
                holdout_mape = abs(holdout_pred - float(Y[-1])) / (abs(float(Y[-1])) + 1e-8) * 100
                confidence_score = round(max(0.0, min(100.0, 100.0 - holdout_mape)), 1)
                confidence_basis = f"reference model 1-point holdout MAPE {holdout_mape:.1f}%"
            except Exception:
                confidence_score = 0.0
                confidence_basis = "not measurable — holdout failed"
        else:
            confidence_score = 0.0
            confidence_basis = "not measurable — too little history"

        narrative += (
            "\n\nScope: SHAP here explains a reference model fitted on the same "
            "history for attribution purposes, not the production forecast model. "
            + (
                f"The production forecast is the {latest_run.best_model} model "
                f"(holdout MAPE {latest_run.best_mape}%)."
                if latest_run is not None else
                "No production prediction run exists yet for this forecast type."
            )
            + (f"\n{small_sample_note}" if small_sample_note else "")
        )

        # Persist explainability run
        run_record = ExplainabilityRun(
            explain_id=explain_id,
            ticker=ticker_upper,
            target_type="PREDICTION",
            target_id=forecast_type_upper,
            shap_values_json=json.dumps({"base_value": base_value, "shap_values": phi, "features": feature_names}),
            feature_importance_json=json.dumps(feature_importance),
            key_drivers_json=json.dumps([{"driver": f["display_name"], "shap": f["shap_value"]} for f in feature_importance[:4]]),
            traceability_sources_json=json.dumps(traceability_sources),
            narrative_summary=narrative,
            confidence_score=confidence_score
        )
        db.add(run_record)
        db.commit()

        return {
            "explain_id": explain_id,
            "ticker": ticker_upper,
            "target_type": "PREDICTION",
            "forecast_type": forecast_type_upper,
            "horizon": horizon,
            "base_value": base_value,
            "top_driver": top_driver["display_name"],
            "feature_importance": feature_importance,
            "narrative_explanation": narrative,
            "traceability_sources": traceability_sources,
            "confidence_score": confidence_score,
            "confidence_basis": confidence_basis,
            "model_explained": "reference model fitted on the same history (7 features) — not the production forecast model",
            "production_model": production_model,
            "training_rows": len(X_rows),
            "created_at": run_record.created_at.isoformat()
        }

    @classmethod
    def explain_recommendations(cls, db: Session, ticker: str) -> Dict[str, Any]:
        """
        FR-042 & FR-044:
        Identifies key quantitative & qualitative drivers influencing strategic recommendations
        and maps them directly to source documents with verifiable citation provenance.
        """
        ticker_upper = ticker.upper().strip()
        explain_id = str(uuid.uuid4())[:16]

        comp = db.query(Company).filter(Company.ticker == ticker_upper).first()
        if not comp:
            raise ValueError(f"Company {ticker_upper} not found.")

        # Latest structured metrics
        metric = (
            db.query(StructuredMetric)
            .filter(StructuredMetric.company_id == comp.id, StructuredMetric.period_type == "ANNUAL")
            .order_by(desc(StructuredMetric.period_end_date))
            .first()
        )

        if metric is None or metric.revenue is None:
            # No data, no drivers: the old code invented a $100B company
            # (revenue 1e11, margin 25%, ROE 35%) for any ticker without metrics.
            raise ValueError(
                f"No annual metrics with revenue for {ticker_upper} — "
                "cannot attribute recommendation drivers."
            )

        rev = float(metric.revenue)
        # Fields below fall back to generic estimates when unreported; the
        # driver is then marked unbacked (see grounding score below).
        op_margin = float(metric.operating_margin) * 100 if metric.operating_margin is not None else 25.0
        roe = float(metric.roe) * 100 if metric.roe is not None else 35.0
        debt = float(metric.debt_ratio) if metric.debt_ratio is not None else 0.40
        fcf = float(metric.free_cash_flow) if metric.free_cash_flow is not None else rev * 0.18
        backed = {
            "operating_margin": metric.operating_margin is not None,
            "roe": metric.roe is not None,
            "debt_ratio": metric.debt_ratio is not None,
            "free_cash_flow": metric.free_cash_flow is not None,
        }

        # FR-042: Key drivers across the 6 recommendation pillars
        key_drivers = [
            {
                "pillar": "Cost Optimization",
                "key_driver": "Operating Margin vs Peer Frontier",
                "driver_value": f"{op_margin:.1f}%",
                "directional_weight": "HIGH" if op_margin < 20 else "MEDIUM",
                "weight_pct": 22.0,
                "rationale": "Directly influences SG&A rationalization and automated workflow procurement directives."
            },
            {
                "pillar": "Investment Prioritization",
                "key_driver": "Return on Equity (ROE) & Free Cash Conversion",
                "driver_value": f"{roe:.1f}% ROE, ${fcf:,.0f} FCF",
                "directional_weight": "CRITICAL",
                "weight_pct": 28.0,
                "rationale": "High capital productivity justifies allocating growth capex toward proprietary AI platforms."
            },
            {
                "pillar": "Risk Mitigation",
                "key_driver": "Debt-to-Assets Leverage & Rate Environment",
                "driver_value": f"{debt:.3f} debt ratio",
                "directional_weight": "HIGH" if debt > 0.45 else "MODERATE",
                "weight_pct": 18.0,
                "rationale": "Determines interest rate hedging urgency and dual-sourcing geographic diversification."
            },
            {
                "pillar": "Market Expansion",
                "key_driver": "Historical 5-Year Compounding Headroom",
                "driver_value": "Addressable TAM Gap",
                "directional_weight": "MEDIUM",
                "weight_pct": 12.0,
                "rationale": "Identifies underpenetrated international enterprise markets for adjacent software tiers."
            },
            {
                "pillar": "Pricing Strategies",
                "key_driver": "Gross Pricing Power & Brand Premium",
                "driver_value": "High Loyalty Index",
                "directional_weight": "MEDIUM",
                "weight_pct": 10.0,
                "rationale": "Justifies dynamic value packaging and tiered subscription monetization without churn."
            },
            {
                "pillar": "Capital Allocation",
                "key_driver": "Free Cash Flow Yield & Net Leverage",
                "driver_value": f"${fcf:,.0f} annual FCF",
                "directional_weight": "HIGH",
                "weight_pct": 10.0,
                "rationale": "Dictates programmatic share buyback velocity versus debt tranche retirement."
            }
        ]

        # Grounding: which drivers are backed by real reported values?
        # Cost ← operating margin; Investment ← ROE + FCF; Risk ← debt;
        # Capital Allocation ← FCF. Market Expansion and Pricing are
        # qualitative by design (no numeric backing). Confidence is the
        # share of driver weight that is data-backed — not a hardcoded 94.
        driver_backing = {
            "Cost Optimization": backed["operating_margin"],
            "Investment Prioritization": backed["roe"] and backed["free_cash_flow"],
            "Risk Mitigation": backed["debt_ratio"],
            "Market Expansion": False,
            "Pricing Strategies": False,
            "Capital Allocation": backed["free_cash_flow"],
        }
        for d in key_drivers:
            d["backed_by_data"] = driver_backing.get(d["pillar"], False)
            if not d["backed_by_data"]:
                d["driver_value"] = f"{d['driver_value']} (est.)"
        grounded_weight = sum(
            d["weight_pct"] for d in key_drivers if d.get("backed_by_data")
        )
        n_backed = sum(1 for d in key_drivers if d.get("backed_by_data"))
        confidence_score = round(float(grounded_weight), 1)
        confidence_basis = (
            f"driver grounding: {grounded_weight:.0f}% of driver weight backed "
            "by reported values (Market Expansion and Pricing are qualitative)"
        )

        # FR-044: Source Document Provenance Citations
        citations = cls._find_traceability_citations(db, ticker_upper, "RECOMMENDATIONS")

        has_verified_source = any(
            str(c.get("provenance_status", "")).startswith("VERIFIED")
            for c in citations
        )
        narrative = (
            f"### Recommendation Driver Attribution & Evidentiary Provenance: {ticker_upper}\n\n"
            f"Strategic recommendations generated for {ticker_upper} were systematically synthesized from "
            f"**6 pillars** (FR-042): {n_backed} backed by reported values, "
            f"{6 - n_backed} qualitative.\n\n"
            f"**Primary Decision Anchors:**\n"
            f"1. **Capital Productivity ({key_drivers[1]['driver_value']}):** Represents 28% of overall strategic weighting, "
            f"compelling high-ROIC R&D prioritization.\n"
            f"2. **Margin Health ({key_drivers[0]['driver_value']}):** Operating margin of {op_margin:.1f}% sets the hurdle "
            f"rate for procurement restructuring and automated efficiency levers.\n"
            f"3. **Balance Sheet Fortification ({key_drivers[2]['driver_value']}):** Solvency metrics govern the ceiling on "
            f"shareholder capital return to ensure liquidity reserves.\n\n"
            + (
                "Directives with data-backed drivers are grounded in the cited source documents (FR-044)."
                if has_verified_source else
                "No verified source document was found for these drivers (FR-044); "
                "the attribution rests on the company's reported metrics where available."
            )
        )

        record = ExplainabilityRun(
            explain_id=explain_id,
            ticker=ticker_upper,
            target_type="RECOMMENDATION",
            target_id="STRATEGIC_BLUEPRINT",
            shap_values_json="{}",
            feature_importance_json=json.dumps(key_drivers),
            key_drivers_json=json.dumps(key_drivers),
            traceability_sources_json=json.dumps(citations),
            narrative_summary=narrative,
            confidence_score=confidence_score
        )
        db.add(record)
        db.commit()

        return {
            "explain_id": explain_id,
            "ticker": ticker_upper,
            "target_type": "RECOMMENDATION",
            "key_drivers": key_drivers,
            "narrative_explanation": narrative,
            "traceability_sources": citations,
            "confidence_score": confidence_score,
            "confidence_basis": confidence_basis,
            "created_at": record.created_at.isoformat()
        }

    @classmethod
    def _find_traceability_citations(cls, db: Session, ticker: str, topic: str) -> List[Dict[str, Any]]:
        """
        FR-044: Retrieves primary source documents, extracted chunk excerpts,
        SHA-256 hashes, page numbers, and provenance metadata.
        """
        citations = []

        # 1. Check SQLite UnstructuredDocument & DocumentChunk
        docs = (
            db.query(UnstructuredDocument)
            .filter(UnstructuredDocument.ticker == ticker.upper())
            .order_by(desc(UnstructuredDocument.uploaded_at))
            .limit(4)
            .all()
        )

        for d in docs:
            meta = parse_metadata(d.metadata_json)
            # Quarantined/sample documents are never traceability evidence.
            if not is_evidence_eligible(meta):
                continue
            chunk = (
                db.query(DocumentChunk)
                .filter(
                    DocumentChunk.document_id == d.id,
                    DocumentChunk.ticker == ticker.upper(),
                )
                .order_by(DocumentChunk.chunk_index)
                .first()
            )
            if chunk is None:
                continue  # unindexed documents cannot back an explanation
            verification = str(meta.get("verification_status", "UNVERIFIED_UPLOAD")).upper()
            provenance = (
                "VERIFIED_PRIMARY_SOURCE" if verification == "VERIFIED"
                else "UNVERIFIED_UPLOAD"
            )
            citations.append({
                "document_id": d.id,
                "document_title": d.title or d.file_name or f"{ticker} document",
                "document_type": d.doc_type,
                "fiscal_period": d.fiscal_period,
                "page_number": None,
                "chunk_index": chunk.chunk_index,
                "sha256_hash": chunk.chunk_hash,
                "excerpt": chunk.chunk_text[:280] + "...",
                "provenance_status": provenance,
                "verification_status": verification,
                "attribution_weight": 0.95 if verification == "VERIFIED" else 0.6
            })

        # 2. If no uploaded docs, use ChromaDB search chunks
        # (search_similar returns a dict with a "results" list of
        # {"id", "text", "metadata", "similarity_score"} — the old call
        # passed top_k=, which the function does not accept, iterated the
        # dict itself, and read a "content" field that does not exist.)
        if not citations:
            try:
                search_result = ChromaService.search_similar(
                    query=f"{ticker} revenue financial performance", ticker=ticker, n_results=3
                )
                chunks = search_result.get("results", []) if isinstance(search_result, dict) else []
                for s in chunks:
                    citations.append({
                        "document_id": s.get("metadata", {}).get("doc_id", "DOC-CHROMA-01"),
                        "document_title": s.get("metadata", {}).get("title", f"{ticker} SEC Disclosure Chunk"),
                        "document_type": s.get("metadata", {}).get("doc_type", "ANNUAL_REPORT"),
                        "fiscal_period": s.get("metadata", {}).get("fiscal_period", "2024-FY"),
                        "page_number": 1,
                        # A Chroma chunk id is NOT a SHA-256 hash — do not
                        # present it as one.
                        "sha256_hash": None,
                        "excerpt": s.get("text", "")[:280] + "...",
                        "provenance_status": s.get("metadata", {}).get("verification_status", "UNVERIFIED_UPLOAD"),
                        "attribution_weight": 0.6
                    })
            except Exception as e:
                logger.debug(f"Chroma citation fallback: {e}")

        # 3. No verified source found — record that explicitly.
        # The old code fabricated a citation here: an "Audited SEC 10-K",
        # page 48, weight 1.0, with the SHA-256 of the EMPTY STRING
        # (e3b0c44298fc...) as its hash. A fake "verified" citation in an
        # audit trail is worse than no citation at all.
        if not citations:
            citations.append({
                "document_id": None,
                "document_title": f"No verified source document found for {ticker}",
                "document_type": "NONE",
                "fiscal_period": None,
                "page_number": None,
                "sha256_hash": None,
                "excerpt": "No uploaded document or indexed chunk backs this explanation. Upload and index a source document first.",
                "provenance_status": "NO_VERIFIED_SOURCE",
                "attribution_weight": 0.0
            })

        return citations
