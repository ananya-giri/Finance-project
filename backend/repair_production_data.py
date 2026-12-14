"""Repair FinIntel production data (Core Reliability, Phase 1).

Usage (from repo root):
    python -m backend.repair_production_data --dry-run
    python -m backend.repair_production_data --apply --index
    python -m backend.repair_production_data --apply --index --sec AAPL TSLA

Quarantines mislabelled/duplicate/sample documents, labels seeded demo
events, removes ineligible chunks, optionally indexes eligible documents
and ingests the latest SEC EDGAR filing per ticker. Idempotent.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.database import SessionLocal, init_db  # noqa: E402
from backend.app.services.repair_service import run_repair  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Report only; change nothing.")
    group.add_argument("--apply", action="store_true", help="Apply the repair.")
    parser.add_argument("--index", action="store_true", help="Index eligible documents after repair.")
    parser.add_argument(
        "--sec",
        nargs="*",
        default=[],
        metavar="TICKER",
        help="Ingest latest SEC EDGAR 10-K/10-Q for these tickers.",
    )
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        result = run_repair(
            db,
            apply=args.apply,
            index=args.index,
            sec_tickers=[t.upper() for t in args.sec],
        )
    finally:
        db.close()
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
