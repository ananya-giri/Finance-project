# FinIntel Phase 3 — Real News + FinBERT Sentiment (2026-12-14)

## What changed

- **FinBERT sentiment service** (`backend/app/services/sentiment_service.py`):
  ProsusAI FinBERT, quantized ONNX export, run locally with onnxruntime +
  tokenizers (no torch). Model downloads from Hugging Face on first use and
  caches; `FININTEL_FINBERT_DIR` supports fully offline use. If the model
  cannot load, the old keyword lexicon is used and **labelled**
  `lexicon_fallback` in every result — never passed off as FinBERT.
- **Event classification** (FR-009): sentiment now comes from FinBERT with
  label, 0–1 score and confidence; category/severity remain keyword-based
  (disclosed). Score + method are stored on each event
  (`sentiment_score`, `sentiment_method` columns, additive SQLite migration).
- **News ingestion** (FR-008): Yahoo Finance RSS headlines are FinBERT-scored
  at ingestion. Stored events were backfilled.
- **Per-ticker aggregate**: `GET /api/market-intelligence/sentiment/{ticker}`
  (14-day mean, sample events excluded, honest empty state) and
  `GET /api/market-intelligence/sentiment-status`.
- **ML feature**: "Market Sentiment (0-1)" is no longer a neutral 0.5
  placeholder when recent news exists — it is the FinBERT mean, and the
  forecast response states the source. Note the training data's sentiment
  column was a rule-based proxy, so this is a distribution change for that
  one feature; the model barely uses it (Phase 2 ablation), and OOD
  suppression still applies.
- **Frontend**: Market Intelligence tab shows per-event sentiment + score +
  method; invented fallback events and invented sector risk scores removed.

## Verification

- Sanity headlines: earnings beat → POSITIVE 0.885 (conf 0.81); guidance cut
  + layoffs → NEGATIVE 0.026 (conf 0.96); board meeting → NEUTRAL (conf 0.78).
- Backfill of 9 stored real headlines: FinBERT vs old lexicon agreed on 5/9.
  FinBERT is more conservative on opinion pieces (mostly NEUTRAL with
  mid-range scores), where the lexicon forced POSITIVE/NEGATIVE from single
  keywords. No labelled ground truth exists for these headlines, so this is
  an agreement check, not an accuracy claim.
- Live AAPL aggregate: 3 events, mean score 0.658 (1 positive, 2 neutral).
- 12 regression tests pass; frontend build passes.

## Limits

- Headline+summary only (RSS), not full article text.
- FinBERT is a general financial-sentiment model, not fine-tuned on this
  project's data; probabilities are model confidence, not calibrated truth.
- News coverage is Yahoo RSS for tracked tickers + SPY; broader sources
  (exchange filings, paid news APIs) remain future work.
- Retraining the ML model with real FinBERT sentiment history would need a
  historical headline corpus aligned to quarters — not available; the
  sentiment feature's distribution shift is disclosed instead.
