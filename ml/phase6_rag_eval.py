"""Phase 6: RAG retrieval evaluation, vector-only vs hybrid (2026-12-14).

Labelled queries against the production index (AAPL 10-K). A chunk is
relevant when it contains all expected terms. Metrics: hit@5 (any
relevant in top 5), precision@5, MRR. Small labelled set — directional
evidence, not a benchmark claim.
"""

import json

from backend.app.database import SessionLocal
from backend.app.services.rag_service import RAGService

QUERIES = [
    ("What are the main risk factors for the business?", ["risk"]),
    ("How much revenue did services generate?", ["services", "net sales"]),
    ("What is the company's gross margin?", ["gross margin"]),
    ("Describe share repurchase program", ["repurchase"]),
    ("What are total net sales by product category?", ["net sales", "iphone"]),
    ("How does the company manage foreign currency risk?", ["foreign currency"]),
    ("What litigation or legal proceedings exist?", ["legal", "proceedings"]),
    ("Describe research and development expenses", ["research and development"]),
    ("What is cash and cash equivalents position?", ["cash and cash equivalents"]),
    ("How are segment operating results reported?", ["segment"]),
    ("What supply chain concentration risks exist?", ["manufacturing", "supplier"]),
    ("Describe deferred revenue and customer obligations", ["deferred revenue"]),
]


def evaluate(db, hybrid: bool):
    hits, precisions, reciprocal_ranks = [], [], []
    for query, terms in QUERIES:
        result = RAGService.search_evidence(
            db, query, ticker="AAPL", top_k=5, hybrid=hybrid
        )
        relevance = [
            all(term in ev["text"].lower() for term in terms)
            for ev in result["evidence"]
        ]
        hits.append(1.0 if any(relevance) else 0.0)
        precisions.append(sum(relevance) / 5.0)
        rr = 0.0
        for rank, rel in enumerate(relevance, start=1):
            if rel:
                rr = 1.0 / rank
                break
        reciprocal_ranks.append(rr)
        print(f"  {'hybrid' if hybrid else 'vector'} | {query[:55]:55s} "
              f"rel={''.join('1' if r else '0' for r in relevance)}")
    n = len(QUERIES)
    return {
        "hit_at_5": sum(hits) / n,
        "precision_at_5": sum(precisions) / n,
        "mrr": sum(reciprocal_ranks) / n,
        "queries": n,
    }


def main():
    db = SessionLocal()
    try:
        print("vector-only:")
        old = evaluate(db, hybrid=False)
        print("hybrid BM25+vector RRF + MMR:")
        new = evaluate(db, hybrid=True)
        print(json.dumps({"vector_only": old, "hybrid": new}, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
