"""One-off data correction: AAPL 2021-FY annual figures in data/fintech.db.

ROOT CAUSE
----------
The 2021-FY rows were NOT real data. When AAPL was first ingested, yfinance
returned no annual metrics, so HistoricalIngestionService._ensure_five_year_
continuity() invented a whole 5-year baseline: it took the FY2023 figures and
scaled them by 0.90**i (i = years back), labelled the result
"SEC_EDGAR_ARCHIVE". Later re-ingestion overwrote the fake 2022-2025 rows
with real yfinance data, but yfinance only ever returns 4 annual years, so
the fake 2021 row survived. Proof: 383,285,000,000 (FY2023 revenue) x 0.90**4
= 251,473,288,500 — exactly the revenue stored for 2021-FY.

The fake 2021 row (revenue $251.5B vs the real $365.8B) made the series look
like revenue jumped +57% in one year. Every time-series model trained on it,
so the Linear trend was far too steep, holdout MAPEs were inflated
(25-80%), and the "best" model kept flipping to a degenerate XGBoost that
just repeated last year's value.

CORRECT VALUES (Apple Inc. Form 10-K, fiscal year ended 2021-09-25,
verified against SEC EDGAR companyfacts, CIK 0000320193):
  Revenue        $365,817,000,000   Net Income     $94,680,000,000
  Gross Profit   $152,836,000,000   Operating Inc. $108,949,000,000
  EBITDA         $120,233,000,000   (Operating Income $108,949M + D&A $11,284M)
  Basic EPS      $5.67
  Total Assets   $351,002,000,000   Total Debt     $118,719,000,000
                 (long-term debt $109,106M + current portion $9,613M — bond
                 debt only; yfinance's "Total Debt" for 2022-2025 also
                 includes capital leases, so this is the closest exact
                 10-K figure)
  Stockholders Equity $63,090,000,000
  Operating Cash Flow $104,038,000,000
  Free Cash Flow $92,953,000,000    (OCF $104,038M - capex $11,085M)

SAFETY
------
The script only touches the row when it still holds the known fabricated
values. If 2021-FY already holds the corrected figures it exits cleanly
(idempotent). If it holds any other unexpected value it refuses to overwrite
and tells you to check by hand.

USAGE
-----
    python backend/fix_2021_aapl_data.py [--db-path data/fintech.db]

The database file itself is a binary and cannot be pushed by the GitHub
connector — run this script wherever the production DB lives, or push the
DB file with your own git after running it.
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models.company import Company
from backend.app.models.financial_statement import FinancialStatement
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.services.metrics_engine import MetricsEngine

# The fabricated values the backfill wrote (0.90**4 x FY2023 base).
FABRICATED_REVENUE = 251_473_288_500.0
FABRICATED_NET_INCOME = 63_638_419_500.0

CORRECTED_INCOME = {
    "Total Revenue": 365_817_000_000.0,
    "revenue": 365_817_000_000.0,
    "Net Income": 94_680_000_000.0,
    "net_profit": 94_680_000_000.0,
    "Gross Profit": 152_836_000_000.0,
    "Operating Income": 108_949_000_000.0,
    "ebit": 108_949_000_000.0,
    "EBITDA": 120_233_000_000.0,
    "ebitda": 120_233_000_000.0,
    "Basic EPS": 5.67,
    "eps": 5.67,
}
CORRECTED_BALANCE_SHEET = {
    "Total Assets": 351_002_000_000.0,
    "total_assets": 351_002_000_000.0,
    "Total Debt": 118_719_000_000.0,
    "total_debt": 118_719_000_000.0,
    "Long Term Debt": 109_106_000_000.0,
    "Stockholders Equity": 63_090_000_000.0,
    "total_equity": 63_090_000_000.0,
}
CORRECTED_CASH_FLOW = {
    "Operating Cash Flow": 104_038_000_000.0,
    "operating_cash_flow": 104_038_000_000.0,
    "Free Cash Flow": 92_953_000_000.0,
    "free_cash_flow": 92_953_000_000.0,
    "Capital Expenditure": 11_085_000_000.0,
    "capital_expenditure": 11_085_000_000.0,
}


def _upsert_statement(db, company, stmt_type, data):
    stmt = db.query(FinancialStatement).filter(
        FinancialStatement.company_id == company.id,
        FinancialStatement.statement_type == stmt_type,
        FinancialStatement.period_type == "ANNUAL",
        FinancialStatement.fiscal_period == "2021-FY",
    ).first()
    if stmt is None:
        raise SystemExit(f"ERROR: no {stmt_type} 2021-FY statement found for AAPL — nothing corrected.")
    stmt.raw_data_json = json.dumps(data)
    stmt.source = "SEC_EDGAR_10K_CORRECTED"
    return stmt


def main() -> int:
    ap = argparse.ArgumentParser(description="Correct the fabricated AAPL 2021-FY figures.")
    ap.add_argument("--db-path", default=str(PROJECT_ROOT / "data" / "fintech.db"))
    args = ap.parse_args()

    db_path = Path(args.db_path)
    if not db_path.exists():
        print(f"ERROR: database not found: {db_path}")
        return 1

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()

    company = db.query(Company).filter(Company.ticker == "AAPL").first()
    if not company:
        print("ERROR: AAPL not found in this database.")
        return 1

    metric = db.query(StructuredMetric).filter(
        StructuredMetric.company_id == company.id,
        StructuredMetric.period_type == "ANNUAL",
        StructuredMetric.fiscal_period == "2021-FY",
    ).first()
    if metric is None:
        print("ERROR: no 2021-FY structured-metrics row for AAPL — nothing corrected.")
        return 1

    current_rev = metric.revenue
    if current_rev is not None and abs(current_rev - 365_817_000_000.0) < 1.0:
        print("2021-FY already holds the corrected revenue ($365,817,000,000). Nothing to do.")
        return 0
    if current_rev is None or abs(current_rev - FABRICATED_REVENUE) > 1.0:
        print(
            f"REFUSED: 2021-FY revenue is ${current_rev:,.0f}, not the known fabricated "
            f"${FABRICATED_REVENUE:,.0f}. I will not overwrite an unfamiliar value — "
            "check the row by hand."
        )
        return 1

    print(f"BEFORE: 2021-FY revenue ${metric.revenue:,.0f}, net income ${metric.net_profit:,.0f}, "
          f"EBITDA ${metric.ebitda:,.0f} (fabricated 0.90**4 x FY2023 values)")

    _upsert_statement(db, company, "INCOME_STATEMENT", CORRECTED_INCOME)
    _upsert_statement(db, company, "BALANCE_SHEET", CORRECTED_BALANCE_SHEET)
    _upsert_statement(db, company, "CASH_FLOW", CORRECTED_CASH_FLOW)

    combined = {**CORRECTED_INCOME, **CORRECTED_BALANCE_SHEET, **CORRECTED_CASH_FLOW}
    MetricsEngine.calculate_and_store_metrics(
        db=db,
        company=company,
        period_type="ANNUAL",
        fiscal_period="2021-FY",
        period_end_date=metric.period_end_date,
        data=combined,
        source="SEC_EDGAR_10K_CORRECTED",
    )
    db.commit()

    fixed = db.query(StructuredMetric).filter(
        StructuredMetric.company_id == company.id,
        StructuredMetric.period_type == "ANNUAL",
        StructuredMetric.fiscal_period == "2021-FY",
    ).first()
    print(f"AFTER:  2021-FY revenue ${fixed.revenue:,.0f}, net income ${fixed.net_profit:,.0f}, "
          f"EBITDA ${fixed.ebitda:,.0f}, gross margin {fixed.gross_margin}, "
          f"operating margin {fixed.operating_margin}, debt ratio {fixed.debt_ratio}")
    assert abs(fixed.revenue - 365_817_000_000.0) < 1.0, "verification failed: revenue not corrected"
    assert abs(fixed.net_profit - 94_680_000_000.0) < 1.0, "verification failed: net income not corrected"
    print("Verified: 2021-FY now matches Apple FY2021 10-K (SEC EDGAR).")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
