# FinIntel Data Integration — Roadmap Phase 3

## Implemented connectors

### SEC EDGAR
- Ticker → CIK mapping from `company_tickers.json`
- Submissions API for recent filings
- Company Facts API for structured us-gaap concepts: Revenue, Net Income, Gross Profit, Operating Income, Assets, Liabilities, Equity, Operating Cash Flow
- Records include form, period end, fiscal year/period, filed date, accession number, unit/currency and provenance

Endpoints:
- `GET /api/data-integration/sec/{ticker}/submissions`
- `GET /api/data-integration/sec/{ticker}/company-facts`

Live smoke check on 2026-12-15: AAPL submissions and Company Facts returned successfully with provenance.

### FRED
- Series: CPIAUCSL, FEDFUNDS, DGS10, UNRATE, SP500
- Uses FRED API with realtime/vintage fields when `FRED_API_KEY` is configured
- Otherwise uses public fredgraph CSV and labels the method honestly
- Endpoint: `GET /api/data-integration/fred/{series_id}`

Live smoke check: FEDFUNDS returned through CSV fallback because no API key is configured.

### GDELT
- DOC API article discovery with query, domain, language, source country, seen date and provenance
- Endpoint: `GET /api/data-integration/gdelt?query=...`
- Discovery only; material events must be verified against primary sources

Live smoke check: GDELT rate-limited the request. Connector returned `status: unavailable` with no fabricated articles. This is the required failure behaviour, but GDELT cannot yet be claimed live-verified.

### Existing Yahoo paths
Existing Yahoo RSS news and chart paths remain in market intelligence. They are not a licensed market-data provider and are not sufficient for recommendation backtesting.

## Shared guardrails
- Provenance on every record: source, source ID, source URL, retrieval timestamp, connector version
- Retry with exponential backoff
- File cache with TTL under `data/connector_cache/` (gitignored)
- API keys from environment variables only
- Provider failure returns unavailable/empty, never fabricated values
- Connector registry endpoint: `GET /api/data-integration/status`

## Remaining gaps before Roadmap Phase 4 agents rely on this layer
- Configure `FRED_API_KEY` for vintage/release metadata
- Configure a real SEC contact in `SEC_EDGAR_USER_AGENT`
- Select licensed market/news provider for prices, volume and backtesting
- Add persistent freshness monitoring and provider contract tests with recorded fixtures
- Re-test GDELT after rate limit clears
- Persist normalised records into database tables with deduplication keys

## Gate decision
SEC and FRED are usable evidence connectors. GDELT is implemented but currently rate-limited. Roadmap Phase 4 agent redesign may proceed only if agents treat unavailable/rate-limited sources as missing evidence and abstain accordingly.
