# FinIntel Phase 6 — RAG Retrieval Improvement (2026-12-14)

## What changed

Search was vector-only cosine similarity with a small keyword bonus.
Now hybrid retrieval (default on, `hybrid=False` keeps the old path):

- **BM25 keyword ranking** over candidate chunks (k1=1.5, b=0.75).
- **Reciprocal-rank fusion** of vector and BM25 rankings (k=60), with a
  5% boost for VERIFIED sources.
- **MMR selection** (lambda 0.85) for diversity on top of the existing
  near-duplicate suppression.
- Evidence now exposes `bm25_score`, `vector_rank`, `bm25_rank` so
  ranking is inspectable. Ticker isolation and quarantine/sample
  exclusion unchanged.

## Evaluation (ml/phase6_rag_eval.py)

12 labelled queries against the production AAPL 10-K index (609 chunks);
a chunk is relevant when it contains all expected terms. Small set —
directional evidence, not a benchmark claim.

| Metric | Vector-only | Hybrid |
|---|---|---|
| Hit@5 | 1.000 | 1.000 |
| Precision@5 | 0.683 | 0.683 |
| MRR | 0.840 | **0.903** |

MMR lambda 0.7 was tried first: MRR 0.917 but precision fell to 0.583;
lambda 0.85 keeps precision and most of the MRR gain.

Live check: "deferred revenue obligations" returns the revenue-allocation
chunk first (BM25 rank 1, vector rank 3); TSLA isolation still returns 0.

## Limits

- One indexed document; multi-document ranking quality is untested until
  more filings are ingested.
- Relevance labels are term-based proxies, not human judgements.
- No cross-encoder reranker yet (would need another model download);
  RRF+MMR is the current ceiling.
- 16 regression tests pass; frontend build passes.
