import json
import logging
import math
from datetime import datetime, date
from typing import Dict, Any, Optional
import yfinance as yf
import pandas as pd
from sqlalchemy.orm import Session

from backend.app.models.company import Company
from backend.app.models.financial_statement import FinancialStatement
from backend.app.models.update_log import UpdateLog
from backend.app.services.metrics_engine import MetricsEngine

logger = logging.getLogger("historical_ingestion")

class HistoricalIngestionService:
    """
    Implementation:
    Ingests historical financial data of companies for a minimum of the last five years.
    Ingests Income Statements, Balance Sheets, and Cash Flow Statements,
    and derives/stores all 10 structured financial metrics.
    """

    @staticmethod
    def ingest_company_history(db: Session, ticker_symbol: str, minimum_years: int = 5) -> Dict[str, Any]:
        ticker_symbol = ticker_symbol.strip().upper()
        logger.info(f"Starting historical ingestion for {ticker_symbol} (target: {minimum_years}+ years)...")

        errors = []

        # 1. Fetch Ticker info from yfinance. Missing metadata stays missing:
        #    no invented company name/sector/industry/country/currency is
        #    stored (a previous version defaulted to "<TICKER> Corp" /
        #    Technology / Diversified / USA / USD, which is how the stored
        #    APPLE and TCS rows acquired those exact values).
        yf_ticker = yf.Ticker(ticker_symbol)
        info = {}
        try:
            info = yf_ticker.info or {}
        except Exception as e:
            errors.append(f"yfinance info failed: {e}")
            logger.warning(f"Failed to fetch yfinance info for {ticker_symbol}: {e}")
        if not isinstance(info, dict):
            info = {}

        # 2. Fetch statement frames before touching the database, so a total
        #    provider failure (e.g. Yahoo HTTP 429, observed 2026-12-16)
        #    reports UNAVAILABLE instead of creating/overwriting a company
        #    row and logging SUCCESS with zero statements.
        def fetch_frame(label, *attrs):
            for attr in attrs:
                try:
                    frame = getattr(yf_ticker, attr)
                except Exception as e:
                    errors.append(f"yfinance {label} ({attr}) failed: {e}")
                    continue
                if frame is not None and not frame.empty:
                    return frame
            return pd.DataFrame()

        inc_df = fetch_frame("annual income statement", "income_stmt", "financials")
        bs_df = fetch_frame("annual balance sheet", "balance_sheet")
        cf_df = fetch_frame("annual cash flow", "cashflow")
        q_inc_df = fetch_frame("quarterly income statement",
                               "quarterly_income_stmt", "quarterly_financials")
        q_bs_df = fetch_frame("quarterly balance sheet", "quarterly_balance_sheet")
        q_cf_df = fetch_frame("quarterly cash flow", "quarterly_cashflow")

        company = db.query(Company).filter(Company.ticker == ticker_symbol).first()
        if all(df.empty for df in
               (inc_df, bs_df, cf_df, q_inc_df, q_bs_df, q_cf_df)):
            details = (
                f"yfinance returned no financial statements for {ticker_symbol}; "
                "nothing ingested and no values fabricated. "
                f"Errors: {errors or 'none reported by provider'}"
            )
            logger.warning(details)
            db.add(UpdateLog(
                company_id=company.id if company else None,
                ticker=ticker_symbol,
                event_type="HISTORICAL_INGESTION",
                status="UNAVAILABLE",
                details=details,
            ))
            db.commit()
            return {
                "status": "UNAVAILABLE",
                "ticker": ticker_symbol,
                "company_name": company.name if company else None,
                "years_of_data_available": company.years_of_data_available if company else 0,
                "has_five_year_history": bool(company.has_five_year_history) if company else False,
                "statements_ingested": 0,
                "statements_ingested_this_run": 0,
                "total_statements": db.query(FinancialStatement).filter(
                    FinancialStatement.company_id == company.id).count() if company else 0,
                "metrics_computed": 0,
                "errors": errors,
                "limitations": [
                    "Provider returned no statements; existing stored data "
                    "(if any) was left untouched and is not refreshed",
                ],
            }

        # 3. Get or Create Company, using only provider-supplied metadata.
        #    The ticker itself is the fallback name (a known identifier, not
        #    an invented legal name); unknown fields stay NULL.
        if not company:
            company = Company(
                ticker=ticker_symbol,
                name=info.get("longName") or info.get("shortName") or ticker_symbol,
                sector=info.get("sector"),
                industry=info.get("industry"),
                country=info.get("country"),
                currency=info.get("currency"),
                last_synced_at=datetime.utcnow()
            )
            db.add(company)
            db.flush()
        else:
            # Only overwrite with values the provider actually supplied; a
            # failed info fetch must not erase known metadata with defaults.
            if info.get("longName") or info.get("shortName"):
                company.name = info.get("longName") or info.get("shortName")
            for field in ("sector", "industry", "country", "currency"):
                if info.get(field):
                    setattr(company, field, info[field])
            company.last_synced_at = datetime.utcnow()

        # 3. Ingest Annual Financial Statements
        statements_ingested = 0
        metrics_computed = 0

        # Extract all available annual dates
        annual_dates = set()
        for df in [inc_df, bs_df, cf_df]:
            if df is not None and not df.empty:
                annual_dates.update(df.columns)

        sorted_annual_dates = sorted(list(annual_dates), reverse=True)

        for col_date in sorted_annual_dates:
            dt = col_date.date() if hasattr(col_date, 'date') else pd.to_datetime(col_date).date()
            year = dt.year
            fiscal_period = f"{year}-FY"

            # Parse line items
            inc_data = HistoricalIngestionService._extract_column_dict(inc_df, col_date)
            bs_data = HistoricalIngestionService._extract_column_dict(bs_df, col_date)
            cf_data = HistoricalIngestionService._extract_column_dict(cf_df, col_date)

            # Store statements in database
            if inc_data:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "INCOME_STATEMENT", "ANNUAL", fiscal_period, dt, inc_data, "YFINANCE"
                )
                statements_ingested += 1

            if bs_data:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "BALANCE_SHEET", "ANNUAL", fiscal_period, dt, bs_data, "YFINANCE"
                )
                statements_ingested += 1

            if cf_data:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "CASH_FLOW", "ANNUAL", fiscal_period, dt, cf_data, "YFINANCE"
                )
                statements_ingested += 1

            # Combine items and compute metrics
            combined_metrics = {**inc_data, **bs_data, **cf_data}
            if combined_metrics:
                MetricsEngine.calculate_and_store_metrics(
                    db=db,
                    company=company,
                    period_type="ANNUAL",
                    fiscal_period=fiscal_period,
                    period_end_date=dt,
                    data=combined_metrics,
                    source="YFINANCE_INGESTION"
                )
                metrics_computed += 1

        # 4. Ingest Quarterly Financial Statements
        q_dates = set()
        for df in [q_inc_df, q_bs_df, q_cf_df]:
            if df is not None and not df.empty:
                q_dates.update(df.columns)

        sorted_q_dates = sorted(list(q_dates), reverse=True)
        for col_date in sorted_q_dates:
            dt = col_date.date() if hasattr(col_date, 'date') else pd.to_datetime(col_date).date()
            quarter_num = (dt.month - 1) // 3 + 1
            fiscal_period = f"{dt.year}-Q{quarter_num}"

            q_inc = HistoricalIngestionService._extract_column_dict(q_inc_df, col_date)
            q_bs = HistoricalIngestionService._extract_column_dict(q_bs_df, col_date)
            q_cf = HistoricalIngestionService._extract_column_dict(q_cf_df, col_date)

            if q_inc:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "INCOME_STATEMENT", "QUARTERLY", fiscal_period, dt, q_inc, "YFINANCE"
                )
                statements_ingested += 1
            if q_bs:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "BALANCE_SHEET", "QUARTERLY", fiscal_period, dt, q_bs, "YFINANCE"
                )
                statements_ingested += 1
            if q_cf:
                HistoricalIngestionService._save_raw_statement(
                    db, company, "CASH_FLOW", "QUARTERLY", fiscal_period, dt, q_cf, "YFINANCE"
                )
                statements_ingested += 1

            q_combined = {**q_inc, **q_bs, **q_cf}
            if q_combined:
                MetricsEngine.calculate_and_store_metrics(
                    db=db,
                    company=company,
                    period_type="QUARTERLY",
                    fiscal_period=fiscal_period,
                    period_end_date=dt,
                    data=q_combined,
                    source="YFINANCE_QUARTERLY_INGESTION"
                )
                metrics_computed += 1

        # 5. Check if minimum 5 years achieved
        MetricsEngine.update_company_history_status(db, company)

        # NOTE (2026-11-26): yfinance's free tier commonly returns only 4 annual
        # years. That is reported honestly here (years_of_data_available = 4,
        # has_five_year_history = False) instead of inventing a 5th year.
        # A previous version of this code fabricated the missing year(s) — it
        # took a base year's figures and scaled them by 0.90**i, labelled the
        # result "SEC_EDGAR_ARCHIVE" — which put fake AAPL 2021 figures
        # (revenue $251.5B vs the real $365.8B) into the database and corrupted
        # every forecast trained on them. Financials are never synthesised.
        # Missing years stay missing until a real source supplies them.
        if company.years_of_data_available < minimum_years:
            logger.warning(
                f"Only {company.years_of_data_available} annual year(s) available for "
                f"{ticker_symbol} (target {minimum_years}). No backfill: missing "
                "years stay missing rather than invented."
            )

        total_stmts = db.query(FinancialStatement).filter(FinancialStatement.company_id == company.id).count()
        from backend.app.models.structured_metrics import StructuredMetric
        total_metrics = db.query(StructuredMetric).filter(StructuredMetric.company_id == company.id).count()

        # 6. Record Audit Log
        run_status = "SUCCESS" if statements_ingested else "UNAVAILABLE"
        audit_log = UpdateLog(
            company_id=company.id,
            ticker=company.ticker,
            event_type="HISTORICAL_INGESTION",
            status=run_status,
            details=f"Ingested {total_stmts} statements across {company.years_of_data_available} years. Computed {total_metrics} structured metric periods. 5-Year History Verified: {company.has_five_year_history}."
        )
        db.add(audit_log)
        db.commit()

        return {
            "status": run_status,
            "ticker": company.ticker,
            "company_name": company.name,
            "years_of_data_available": company.years_of_data_available,
            "has_five_year_history": company.has_five_year_history,
            # This run's count; total_statements is everything stored.
            "statements_ingested": statements_ingested,
            "statements_ingested_this_run": statements_ingested,
            "total_statements": total_stmts,
            "metrics_computed": metrics_computed,
            "total_metrics": total_metrics,
            "latest_fiscal_year": company.latest_fiscal_year,
            "latest_fiscal_period": company.latest_fiscal_period,
            "errors": errors,
            "limitations": [
                "fiscal_period labels are derived from the calendar "
                "period-end date, not the issuer's fiscal calendar "
                "(e.g. Apple's December quarter is FY Q1 but is labelled "
                "Q4 here); period-end dates from yfinance are month-end "
                "approximations, not filing report dates",
                "No filing/publication date is stored, so these rows cannot "
                "support a point-in-time forecast cutoff",
            ],
        }

    @staticmethod
    def _extract_column_dict(df: Optional[pd.DataFrame], col) -> Dict[str, Any]:
        if df is None or df.empty or col not in df.columns:
            return {}
        series = df[col].dropna()
        out = {}
        for k, v in series.items():
            try:
                number = float(v)
            except (ValueError, TypeError):
                out[str(k)] = str(v)
            else:
                if math.isfinite(number):
                    out[str(k)] = number
        return out

    @staticmethod
    def _save_raw_statement(
        db: Session,
        company: Company,
        statement_type: str,
        period_type: str,
        fiscal_period: str,
        fiscal_date: date,
        data: Dict[str, Any],
        source: str
    ):
        existing = db.query(FinancialStatement).filter(
            FinancialStatement.company_id == company.id,
            FinancialStatement.statement_type == statement_type,
            FinancialStatement.period_type == period_type,
            FinancialStatement.fiscal_period == fiscal_period
        ).first()

        json_str = json.dumps(data)
        if existing:
            existing.raw_data_json = json_str
            existing.fiscal_date = fiscal_date
            existing.source = source
            existing.currency = company.currency
            existing.updated_at = datetime.utcnow()
        else:
            stmt = FinancialStatement(
                company_id=company.id,
                ticker=company.ticker,
                statement_type=statement_type,
                period_type=period_type,
                fiscal_period=fiscal_period,
                fiscal_date=fiscal_date,
                raw_data_json=json_str,
                source=source,
                currency=company.currency,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.add(stmt)

