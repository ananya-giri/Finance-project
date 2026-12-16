# Production data cleanup and RAG corpus rebuild

How to rebuild the local production database (`data/fintech.db`) so it
contains no fabricated/sample rows and RAG answers from real SEC filings.
Written 2026-12-16, after the stored-data cleanup described below was run
on the development database.

**Binaries are local-only.** Do not commit or push `data/fintech.db`,
`data/chroma_db/`, `data/uploads/` filing texts, or model artifacts.
`.gitignore` already covers `data/*.db` and `data/uploads/`; note that
`data/fintech.db` was force-added to git in the past, so it can still
show up as a modified tracked file after a rebuild — leave it
uncommitted. Every clone rebuilds its own corpus with the commands
below.

## Prerequisites

- Python environment with the backend dependencies:
  `pip install -r requirements.txt` (indexing needs `fastembed`; the
  `BAAI/bge-small-en-v1.5` embedding model, 384-dim, downloads from
  Hugging Face on first use).
- Network access to SEC EDGAR (`data.sec.gov`, `www.sec.gov`) and, for
  the first indexing run, Hugging Face.
- Set a real contact in the SEC user agent, per SEC fair-access rules:
  `SEC_EDGAR_USER_AGENT="FinIntel/1.0 (research; you@example.com)"`.
- Run everything from the repository root. Stop the backend first so
  nothing else writes to the database during cleanup.

## Step 0 — back up first

```bash
cp data/fintech.db /path/outside/the/repo/fintech-db-backup-$(date +%Y%m%d-%H%M%S).db
```

Keep the backup outside the repo tree and verify it (size/hash, and
`PRAGMA integrity_check;` returns `ok`) before deleting anything.

## Step 1 — remove fabricated/sample stored rows

The repair script (Step 2) only *quarantines* sample documents and
*labels* seed events; it does not delete fabricated financial rows or
stale indicators. On a database that still contains the pre-cleanup
rows, delete exactly the identified content. Check the counts first
(`SELECT COUNT(*) ...` with the same predicates); on the
2026-12-16 development database they were: 4 sample documents,
30 `SEC_EDGAR_ARCHIVE` statements, 2 sample-derived `MANUAL_UPLOAD`
statements, 10 derived `APPLE`/`TCS` metrics, 10 seed events,
28 stale indicators, 2 invented companies (`APPLE`, `TCS`) plus their
27 update logs. If your counts differ, stop and inspect — do not
delete real `SEC_EDGAR_*` (other than `SEC_EDGAR_ARCHIVE`), `YFINANCE*`,
or FRED-sourced rows.

```sql
PRAGMA foreign_keys=ON;
BEGIN;
DELETE FROM document_chunks
 WHERE document_id IN (SELECT id FROM unstructured_documents
                        WHERE file_name IN ('sample_earnings_transcript.txt',
                                            'sample_balance_sheet.csv'));
DELETE FROM unstructured_documents
 WHERE file_name IN ('sample_earnings_transcript.txt',
                     'sample_balance_sheet.csv');
-- Fabricated archive rows (identical invented series for APPLE and TCS)
-- and the statements derived from the sample balance sheet.
DELETE FROM financial_statements WHERE source = 'SEC_EDGAR_ARCHIVE';
DELETE FROM financial_statements
 WHERE source = 'MANUAL_UPLOAD' AND ticker = 'AAPL' AND fiscal_period = '2024-FY';
DELETE FROM structured_metrics
 WHERE ticker IN ('APPLE', 'TCS')
   AND source = 'SEC_EDGAR_HISTORICAL_INGESTION';
-- The 10 seeded demo events (titles in
-- backend/app/services/repair_service.py: SEEDED_EVENT_TITLES).
DELETE FROM market_intelligence_events
 WHERE title IN (
  'US Section 301 EV and Semiconductor Tariff Restructuring',
  'Multilateral Export Controls Imposed on Advanced Gate-All-Around (GAA) Tech',
  'OFAC Secondary Financial Sanctions Target Cross-Border Payment Gateways',
  'Export Quotas Tightened on Critical Battery Minerals and Rare Earth Elements',
  'OECD Pillar Two 15% Global Minimum Corporate Tax Enactment',
  'European Union Corporate Sustainability Due Diligence Directive (CSDDD)',
  'Global Semiconductor Supply Resilience & Capacity Report 2025-2027',
  'Federal Reserve Monetary Policy Committee Signal & Neutral Rate Assessment',
  'EPA Clean Power Plan Greenhouse Gas Emission Standards Finalized',
  'Breakthrough Generative Enterprise AI Models Intensify Cloud Hyperscaler Rivalry');
-- All 28 pre-cleanup indicator rows claimed sources the code never
-- called (Eurostat/ONS/ECB/Gartner/BLS/exchange names) with unverifiable
-- values. They are deleted, not relabelled; Step 3 repopulates only
-- live-sourced indicators. Skip this on a database whose indicators
-- already carry Yahoo Finance / FRED / ETF-proxy source labels.
DELETE FROM economic_indicators;
-- Invented company rows and their logs (after their statements,
-- metrics and documents above are gone).
DELETE FROM update_logs WHERE ticker IN ('APPLE', 'TCS');
DELETE FROM companies  WHERE ticker IN ('APPLE', 'TCS');
COMMIT;
PRAGMA foreign_key_check;   -- must return no rows
PRAGMA integrity_check;     -- must return ok
VACUUM;                     -- purge deleted text from the file
```

Run it with any SQLite client, e.g.
`sqlite3 data/fintech.db < cleanup.sql` (the `sqlite3` CLI is a system
package, not a Python dependency).

Optional, before Step 2: pre-create company rows for tickers that have
none, with the real SEC name/CIK and unknown sector/industry left
`NULL`. Otherwise ingestion creates a placeholder
(`"<TICKER> Enterprise"`, sector `General`). For MSFT/NVDA:

```sql
INSERT INTO companies (ticker, name, cik, years_of_data_available,
                       has_five_year_history, auto_sync_enabled,
                       created_at, updated_at)
VALUES ('MSFT', 'Microsoft Corporation', '789019', 0, 0, 1,
        datetime('now'), datetime('now')),
       ('NVDA', 'NVIDIA Corporation', '1045810', 0, 0, 1,
        datetime('now'), datetime('now'));
```

## Step 2 — repair, ingest latest SEC filings, index

```bash
python -m backend.repair_production_data --dry-run
python -m backend.repair_production_data --apply --index --sec AAPL TSLA MSFT NVDA
```

`--dry-run` reports only. `--apply --index --sec ...` quarantines any
remaining mislabelled/duplicate/sample documents, labels any remaining
seed events `SAMPLE_SEED`, downloads each ticker's latest 10-K/10-Q
from SEC EDGAR (stored under `data/uploads/`, metadata
`source=SEC_EDGAR`, `verification_status=VERIFIED`, with accession
number and source URL), and indexes eligible documents into
`document_chunks` (SQLite vectors; Chroma dual-write only if
`chromadb` is installed — it is not required). Re-running is safe:
exact-duplicate filings are detected by content hash and not stored
twice. There is no fabricated fallback: if SEC or the embedding model
is unreachable, the command reports the failure and the corpus stays
empty/unindexed.

Observed on 2026-12-16 (latest filing per ticker that day; a rebuild
on another date ingests whatever is latest then, so forms, accessions
and chunk counts will differ):

| Ticker | Form | Filed | Accession | Chunks |
|---|---|---|---|---|
| AAPL | 10-K | 2026-11-03 | 0000320193-26-000026 | 609 |
| TSLA | 10-Q | 2026-10-22 | 0001628280-26-066775 | 385 |
| MSFT | 10-Q | 2026-10-28 | 0001193125-26-436133 | 485 |
| NVDA | 10-Q | 2026-12-09 | 0001045810-26-000101 | 640 |

Total: 4 documents, 2,119 chunks, RAG status `READY`, indexed tickers
AAPL/MSFT/NVDA/TSLA. Treat these as a dated observation, not a
guarantee for future rebuilds. Note the stored `fiscal_period` label
is calendar-derived (e.g. MSFT's fiscal-Q1 10-Q is labelled
`2026-Q3`); use the filing/report dates in the document metadata for
anything fiscal.

## Step 3 — indicators repopulate from live sources only

After Step 1 the indicator table is empty. The first
`GET /api/market-intelligence/indicators` call (or
`POST /api/market-intelligence/indicators/sync`) runs
`MarketIntelligenceService.collect_all_indicators`, which stores only
values it actually fetched — Yahoo Finance chart API for market
symbols, FRED fredgraph CSV for US CPI/fed funds, sector-ETF 1-year
price change labelled as a proxy for industry growth — and reports
the rest unavailable. Eurozone HICP, UK CPI and the ECB rate have no
live source configured and stay absent rather than being filled with
constants.

## Verify

```bash
python -m backend.repair_production_data --dry-run   # rag_status: READY
```

Expected after a successful rebuild: every ingested document
`VERIFIED`/`SEC_EDGAR`, `indexed_documents_count` equals the document
count, `unindexed_document_ids` empty, and zero rows matching the
Step 1 predicates (no `SEC_EDGAR_ARCHIVE`, no `APPLE`/`TCS`, no
`sample_*` documents, no seed events, no indicator claiming
Eurostat/ONS/ECB/Gartner/BLS). Then ask one ticker-scoped question per
company through the RAG API/UI (e.g. "What was NVIDIA's revenue and
gross margin in the quarter?" with ticker `NVDA`) and confirm every
citation belongs to that company's filing. "Grounded" means retrieved
passages passed a topical support check — it is not proof the answer
is correct; the 2026-12-16 retrieval metrics (Recall@5 0.8438,
citation correctness 0.8438, n=32) are in-sample on this same
single-filing-per-company corpus and must be reported as such.
