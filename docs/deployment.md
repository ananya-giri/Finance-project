# FinIntel Deployment and Reproducibility — Roadmap Phase 6

## Health and readiness
- Liveness: `GET /api/health`
- Readiness: `GET /api/ready`
  - database connectivity
  - Phase 3 candidate artifact availability
  - data-connector configuration
  - frontend build presence
  - scheduler state

Readiness reports degraded components honestly; it does not claim ML, GDELT, FRED vintage data or licensed market data are available when they are not.

## Local run
```bash
pip install -r requirements.txt
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
cd frontend-react && npm ci && npm run build
```

## ML reproduction
```bash
pip install -r requirements-ml.txt
FININTEL_DATASET_XLSX=/path/Financial_Performance_Final_ML_Ready.xlsx \
FININTEL_MODIFIED_XLSX=/path/Financial_Performance_Modified_Colour_Rules.xlsx \
python ml/reconstruct_dataset.py --version v1_2026-12-15
python ml/validate_features.py
python ml/train_models.py
```

Generated datasets and joblib artifacts are gitignored. Manifests, feature registry, metrics, SHAP CSV and artifact metadata are versioned.

## Environment variables
- `DATABASE_URL`
- `FININTEL_SCHEDULER_ENABLED`
- `FININTEL_CORS_ORIGINS`
- `SEC_EDGAR_USER_AGENT` with a real contact
- `FRED_API_KEY` for vintage metadata
- `GOOGLE_API_KEY` only for optional Gemini narration

Never commit secrets.

## Production blockers
- Authentication/authorization and user-scoped portfolio/watchlist
- Database migrations instead of create-all
- Licensed market/news provider for backtesting
- Persistent connector freshness/dedupe storage
- Model artifact registry/storage; net-income RandomForest artifact is about 360 MB
- Visual frontend QA and deployment smoke test on the target host

## CI
GitHub Actions runs backend/ML unit tests, frontend build and frontend lint on pushes to main and pull requests.
