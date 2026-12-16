"""DEPRECATED (2026-12-16): RAG pipeline verification script.

This script asserted pre-repair behaviour that is no longer true and
must not be run as evidence:

- It ingested sample_data/sample_earnings_transcript.txt under APEX
  and asserted chunks were indexed and searchable. Sample documents
  are now classified SAMPLE by document_quality.assess_document,
  excluded from production evidence, and not indexed.
- It asserted a caller-supplied confidence_score (0.96) was preserved
  in chunk metadata. Confidence now comes from verification
  (VERIFIED/UNVERIFIED_UPLOAD/SAMPLE/QUARANTINED_*), not the uploader.
- It predates citation support verification, centred excerpts,
  top_k=5 recommendation retrieval, refusal without candidate
  citations, fail-closed blank ticker / missing verification_status,
  and the Chroma relevance floor.

Use instead:
- Unit/isolation tests:  python -m unittest discover -s backend/tests -t .
  (backend/tests/test_ticker_isolation.py,
   backend/tests/test_rag_citation_quality.py,
   backend/tests/test_core_reliability.py)
- Measured retrieval/citation evaluation on a labelled QA set:
  python ml/evaluate_rag.py --phase after --qa <QA.csv> --db <corpus.db> \
      --out <metrics.csv> --detail-out <per-question.csv>
  (the source DB is copied, never written; do not point --build-corpus
  at data/fintech.db without the user's corpus-population decision)
"""

import sys


def run_rag_verification(db=None, simulate_repair: bool = True):
    """Deprecated: prints the replacement commands, asserts nothing."""
    print(__doc__)
    return {"status": "DEPRECATED",
            "replacements": [
                "python -m unittest discover -s backend/tests -t .",
                "python ml/evaluate_rag.py --phase after --qa <QA.csv> "
                "--db <corpus.db> --out <metrics.csv>",
            ]}


if __name__ == "__main__":
    run_rag_verification()
    sys.exit(0)
