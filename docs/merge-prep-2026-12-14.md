# Merge Preparation — finintel-core-reliability → main (2026-12-14)

## State checked

- Remote `main` head: `8ea30be` — merge of PR #3 (Phase 1 Core
  Reliability, commit `c248c12`), merged by the user 2026-12-14.
- Remote branch head: `c747453` (Phase 9). The branch contains
  Phases 2–9 on top of the same `c248c12` already in main, so the
  merge base is `c248c12` and main added only the merge commit —
  no content conflicts expected.
- No open pull requests at check time.
- Full diff vs pre-Phase-1 base: 88 files, +8,466 / −1,661
  (excluding the binary database).
- Verification at branch head: 18 backend regression tests pass,
  frontend production build passes.

## Not in the branch (by design)

- `data/fintech.db` — binary, tracked but not pushable via the
  connector; production state is reproducible with
  `backend/repair_production_data.py` plus ingestion/sync endpoints.
- `backend/models/*.pkl` — gitignored (production RF ~933MB, Phase 2
  models ~1.7MB total). Fresh clone: ML endpoints report unavailable
  honestly until models are trained/copied
  (`ml/train_phase2_models.py` for Phase 2 models).
- SEC filing text under `data/uploads/` — gitignored, re-ingestible
  via repair script.
- `GOOGLE_API_KEY` — must be set in `backend/.env` for CrewAI/Gemini;
  deterministic agents work without it.

## PR text

Title: FinIntel Phases 2–9: forecasting, FinBERT sentiment, parallel
agents, Monte Carlo, hybrid RAG, explainability, live frontend,
portfolio

Body: see pull request description (phase summary, verification,
known limits). Per-phase reports in `docs/phase*-report-2026-12-14.md`.
