# FinIntel Phase 9 — Portfolio, Comparison, Watchlist, Reports (2026-12-14)

## What was built

- **Watchlist**: persistent table + CRUD API (`/api/watchlist`), each
  item enriched with latest agent stance/conviction and FinBERT
  sentiment. Duplicates are idempotent.
- **Portfolio**: holdings with weights (`/api/portfolio/holdings`),
  summary with normalized shares, concentration HHI + label,
  weight-averaged sentiment and conviction, and a coverage note
  stating what share of weight actually has each signal.
- **Comparison**: `/api/compare?tickers=AAPL,TSLA` (up to 6) — latest
  annual revenue/net profit/operating margin/ROE, stance, sentiment.
  Missing data is null/unavailable, never zero.
- **Automated report**: `/api/reports/{ticker}` markdown aggregating
  snapshot, event impact, Monte Carlo percentiles, hybrid-RAG
  evidence citations and limits. Impact runs with persist=False so
  report generation does not write assessment rows.
- **Frontend**: new Portfolio & Reports tab (watchlist, holdings,
  comparison table, report viewer), sidebar + header wiring.

## Live verification (2026-12-14, test entries removed after)

- AAPL 60% / TSLA 40%: total weight 100, HHI 0.52 (highly
  concentrated), weighted sentiment 0.624, weighted conviction 0.636
  (AAPL BUY run; TSLA has no run yet — coverage disclosed).
- Comparison: AAPL revenue $478.8B BUY sentiment 0.658; TSLA $94.8B,
  stance none, sentiment 0.573.
- Report generated with impact (9 events, net revenue +0.17%,
  BROADLY_NEUTRAL), Monte Carlo p50 $164.4B, RAG evidence cited.
- 18 regression tests pass; frontend build passes.

## Limits

- Single-user tables (no auth/multi-tenancy), matching the rest of
  the app.
- Weighted conviction averages adjusted convictions; holdings without
  an agent run contribute nothing and coverage says so.
- No price/returns data, so no portfolio return or VaR claim is made.
