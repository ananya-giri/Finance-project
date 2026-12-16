"""RAG retrieval / citation / answer evaluation (Subham items 1-2, 2026-12-16).

Runs the CURRENT production retrieval path against a labelled QA set whose
gold citation (document id, chunk id, gold span) was derived from an
actually indexed document. No production code is modified and the source
database is never written: evaluation always runs on a throwaway copy.

Paths measured, at their live API defaults:
- Retrieval:  RAGService.search_evidence(top_k=5, min_similarity=0.35,
  ticker-scoped) -- the POST /rag/search defaults.
- Answer:     RAGService.generate_grounded_recommendation() defaults
  (min_similarity=0.68, top_k=5 since the 2026-12-16 phase-2 fixes;
  the BEFORE run used top_k=4) -- the POST /rag/recommend defaults.
  This path is extractive/template-based; it needs no LLM key. The
  optional Gemini narration in chat_service is NOT measured here
  (no GOOGLE_API_KEY in this environment), so "answer correctness"
  below is extractive answer-value containment, not semantic judging.

Definitions (single gold chunk per question):
- Recall@5: gold chunk in top 5. A retrieved chunk counts as the gold
  chunk when its id matches gold_chunk_id OR its text contains the
  gold span (whitespace-normalised), so the metric survives re-chunking.
  With one gold chunk this equals Hit@5.
- MRR@5: reciprocal rank of the first gold-matching chunk in top 5.
- Citation correctness: at least one citation attached to the grounded
  answer points at a chunk containing the gold span / gold chunk id.
  Since phase 2 the service attaches only topical-support-verified
  citations (rag_service.citation_support) with excerpts centred on
  the best-matching span; this metric remains the external check
  against the gold span. A stricter variant checks whether the gold
  span appears inside the 280-char citation excerpt itself.
  AFTER metrics are IN-SAMPLE: the phase-2 fixes were selected from
  failure modes observed on this same 32-question QA set, so they
  measure improvement on the diagnostic set, not generalisation.
- Answer correctness (extractive): the gold answer value (commas/$/%
  stripped) appears in the recommendation text or key findings.

Corpus: the production DB in this repo has 0 chunks (see report), so the
QA set was built against an evaluation corpus created with the existing
production code -- repair_service.repair_documents() plus
ingest_latest_sec_filing() for AAPL/TSLA/MSFT/NVDA -- in a DB copy.
--build-corpus reproduces that; --save-db persists the built copy so
gold document/chunk ids stay valid for the phase-2 "after" run. If the
corpus is rebuilt later, SEC may serve newer filings: gold spans are
the durable reference, ids are checked and reported, not assumed.

Examples:
  # BEFORE run against the saved evaluation corpus
  python ml/evaluate_rag.py --phase before \
      --qa <QA.csv> --db <eval-corpus.db> \
      --out <metrics.csv> --detail-out <per-question.csv>

  # Rebuild the evaluation corpus from SEC EDGAR into a copy, then run
  python ml/evaluate_rag.py --phase before --qa <QA.csv> \
      --db data/fintech.db --build-corpus AAPL,TSLA,MSFT,NVDA \
      --save-db <eval-corpus.db> --out <metrics.csv>
"""

import argparse
import csv
import os
import re
import shutil
import sys
import tempfile
import types
from pathlib import Path

# This VM's NO_PROXY contains bracketed IPv6 entries that crash the
# HuggingFace/fastembed download path ("Invalid port: ':1]'") on first
# model fetch. Strip bracketed entries for this process only.
for _k in ("NO_PROXY", "no_proxy"):
    if _k in os.environ:
        os.environ[_k] = ",".join(p for p in os.environ[_k].split(",") if "[" not in p)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def _block_chroma_dual_write():
    """Prevent index_document's Chroma dual-write from creating
    data/chroma_db inside the repo during evaluation corpus builds.
    index_document catches the resulting ImportError and keeps the
    SQLite index, which is the path measured here."""
    sys.modules.setdefault(
        "backend.app.services.chroma_service",
        types.ModuleType("backend.app.services.chroma_service"),
    )


def norm(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def norm_value(text):
    return re.sub(r"[$,%\s]", "", (text or "").lower())


def is_gold(evidence_item, qa_row):
    if str(evidence_item.get("chunk_id")) == str(qa_row["gold_chunk_id"]):
        return True
    span = norm(qa_row["gold_span"])
    return bool(span) and span in norm(evidence_item.get("text", ""))


def open_db_copy(db_path, build_corpus=None, save_db=None, allow_chroma=False):
    """Copy db_path to a temp file and open a session on the copy."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    shutil.copy2(db_path, tmp.name)

    if build_corpus and not allow_chroma:
        _block_chroma_dual_write()
    # Keep uploads from a corpus build out of the repo tree.
    upload_dir = Path(tempfile.mkdtemp(prefix="rag_eval_uploads_"))
    import backend.app.config as cfg
    import backend.app.services.document_ingestion as di
    import backend.app.services.rag_service as rs

    cfg.UPLOAD_DIR = upload_dir
    di.UPLOAD_DIR = upload_dir
    rs.UPLOAD_DIR = upload_dir

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{tmp.name}", connect_args={"check_same_thread": False})
    db = sessionmaker(bind=engine)()

    if build_corpus:
        from backend.app.services.repair_service import (
            ingest_latest_sec_filing,
            repair_documents,
        )

        print("repair:", repair_documents(db, apply=True))
        for ticker in build_corpus:
            res = ingest_latest_sec_filing(db, ticker)
            print(
                ticker,
                {k: res.get(k) for k in ("status", "document_id", "chunks_indexed",
                                          "verification_status", "title")},
            )
    if save_db:
        db.commit()
        shutil.copy2(tmp.name, save_db)
        print(f"saved evaluation corpus copy to {save_db}")
    return db, tmp.name


def evaluate(db, qa_rows):
    from backend.app.models.document_chunk import DocumentChunk
    from backend.app.services.rag_service import RAGService

    # (document_id, chunk_index) -> chunk, to resolve citations (the API
    # citation carries chunk_index, not chunk_id).
    chunk_by_doc_index = {
        (c.document_id, c.chunk_index): c for c in db.query(DocumentChunk).all()
    }
    chunk_by_id = {c.id: c for c in chunk_by_doc_index.values()}

    details = []
    for qa in qa_rows:
        ticker = qa["ticker"]
        search = RAGService.search_evidence(
            db, query=qa["question"], ticker=ticker, top_k=5, min_similarity=0.35
        )
        evidence = search.get("evidence", [])
        gold_rank = next(
            (i + 1 for i, ev in enumerate(evidence) if is_gold(ev, qa)), None
        )
        scoped_contamination = any(ev.get("ticker") != ticker for ev in evidence)

        # Unscoped search was removed (2026-12-16 decision 2): a
        # missing ticker must fail closed (empty + reason), never
        # return another company's chunks. (Before removal this
        # diagnostic measured 37.5% cross-company contamination.)
        unscoped = RAGService.search_evidence(
            db, query=qa["question"], ticker=None, top_k=5, min_similarity=0.35
        )
        unscoped_refused = (
            not unscoped.get("evidence") and bool(unscoped.get("reason"))
        )

        rec = RAGService.generate_grounded_recommendation(
            db, query=qa["question"], ticker=ticker
        )
        grounded = bool(rec.get("grounded"))
        citations = rec.get("citations", [])
        citation_chunk_correct = False
        citation_excerpt_correct = False
        for cite in citations:
            chunk = chunk_by_id.get(cite.get("chunk_id")) or chunk_by_doc_index.get(
                (cite.get("document_id"), cite.get("chunk_index")))
            if chunk is not None and (
                str(chunk.id) == str(qa["gold_chunk_id"])
                or norm(qa["gold_span"]) in norm(chunk.chunk_text)
            ):
                citation_chunk_correct = True
            excerpt = (cite.get("excerpt") or "").rstrip(".")
            if norm(qa["gold_span"]) and norm(qa["gold_span"]) in norm(excerpt):
                citation_excerpt_correct = True

        answer_text = (rec.get("recommendation") or "") + " " + " ".join(
            rec.get("key_findings") or []
        )
        gold_value = norm_value(qa.get("gold_answer_value", ""))
        answer_contains_value = (
            gold_value in norm_value(answer_text) if gold_value else None
        )

        # Dataset sanity: gold span must exist in the gold chunk of THIS db.
        gold_chunk = chunk_by_id.get(int(qa["gold_chunk_id"])) if str(
            qa["gold_chunk_id"]
        ).isdigit() else None
        gold_span_in_gold_chunk = bool(
            gold_chunk and norm(qa["gold_span"]) in norm(gold_chunk.chunk_text)
        )

        details.append(
            {
                "question_id": qa["question_id"],
                "ticker": ticker,
                "question": qa["question"],
                "gold_document_id": qa["gold_document_id"],
                "gold_chunk_id": qa["gold_chunk_id"],
                "gold_span_in_gold_chunk": gold_span_in_gold_chunk,
                "results_returned": len(evidence),
                "retrieved_chunk_ids": ";".join(str(ev["chunk_id"]) for ev in evidence),
                "retrieved_tickers": ";".join(str(ev.get("ticker")) for ev in evidence),
                "top1_similarity": evidence[0]["similarity_score"] if evidence else "",
                "gold_rank": gold_rank or "",
                "recall_at_5": 1 if gold_rank else 0,
                "reciprocal_rank": round(1.0 / gold_rank, 4) if gold_rank else 0.0,
                "scoped_cross_ticker_contamination": scoped_contamination,
                "unscoped_search_refused": unscoped_refused,
                "answer_status": rec.get("status"),
                "grounded": grounded,
                "citations_attached": len(citations),
                "unverified_citation_count": rec.get("unverified_citation_count", ""),
                "citation_chunk_correct": citation_chunk_correct,
                "citation_excerpt_contains_gold_span": citation_excerpt_correct,
                "answer_contains_gold_value": answer_contains_value,
                "insufficient_evidence_reason": rec.get("insufficient_evidence_reason") or "",
            }
        )
        print(
            f"{qa['question_id']} {ticker} rank={gold_rank} n={len(evidence)} "
            f"status={rec.get('status')} cite_ok={citation_chunk_correct} "
            f"ans_ok={answer_contains_value}"
        )
    return details


def summarise(details, phase):
    n = len(details)
    grounded = [d for d in details if d["grounded"]]
    insufficient = [d for d in details if not d["grounded"]]
    with_value = [d for d in details if d["answer_contains_gold_value"] is not None]
    grounded_with_value = [d for d in grounded if d["answer_contains_gold_value"] is not None]

    def rate(rows, key):
        return (sum(1 for r in rows if r[key]) / len(rows)) if rows else ""

    metrics = [
        ("recall_at_5", rate(details, "recall_at_5"), n,
         "Gold chunk (id match or gold-span containment) in ticker-scoped top 5, min_similarity=0.35. Single gold => equals Hit@5."),
        ("mrr_at_5", (sum(d["reciprocal_rank"] for d in details) / n) if n else "", n,
         "Mean reciprocal rank of first gold-matching chunk in top 5."),
        ("retrieval_empty_rate",
         (sum(1 for d in details if d["results_returned"] == 0) / n) if n else "", n,
         "Share of questions returning zero evidence at min_similarity=0.35."),
        ("mean_results_returned",
         (sum(d["results_returned"] for d in details) / n) if n else "", n,
         "Mean evidence count in top 5."),
        ("scoped_cross_ticker_contamination_rate",
         rate(details, "scoped_cross_ticker_contamination"), n,
         "Share of ticker-scoped searches returning another ticker's chunk. Must be 0."),
        ("unscoped_search_refused_rate",
         rate(details, "unscoped_search_refused"), n,
         "Share of searches WITHOUT a ticker that fail closed (empty + reason). Must be 1.0 since unscoped cross-company search was removed 2026-12-16; before removal the unscoped diagnostic showed 37.5% cross-company contamination."),
        ("grounded_rate", (len(grounded) / n) if n else "", n,
         "Share of questions where generate_grounded_recommendation (min_similarity=0.68, top_k=5 after phase 2; top_k=4 before) returns GROUNDED. AFTER is in-sample (fixes selected from failures on this QA set)."),
        ("insufficient_evidence_rate", (len(insufficient) / n) if n else "", n,
         "Share returning INSUFFICIENT_EVIDENCE."),
        ("citation_correct_rate", rate(details, "citation_chunk_correct"), n,
         "Share of all questions with >=1 attached citation whose chunk contains the gold span / is the gold chunk."),
        ("citation_correct_given_grounded", rate(grounded, "citation_chunk_correct"), len(grounded),
         "Citation correctness among GROUNDED answers only."),
        ("citation_excerpt_span_rate", rate(details, "citation_excerpt_contains_gold_span"), n,
         "Stricter: gold span appears inside the 280-char citation excerpt itself (centred on best-matching span after phase 2; first 280 chars before)."),
        ("candidate_citations_on_refusal_rate",
         (sum(1 for d in insufficient if d["citations_attached"] > 0) / len(insufficient))
         if insufficient else "", len(insufficient),
         "Share of INSUFFICIENT_EVIDENCE answers that still attach candidate citations (must be 0 after phase 2)."),
        ("answer_value_containment_rate", rate(with_value, "answer_contains_gold_value"),
         len(with_value),
         "Extractive answer correctness: gold answer value appears in recommendation/key findings. No LLM judging."),
        ("answer_value_containment_given_grounded",
         rate(grounded_with_value, "answer_contains_gold_value"), len(grounded_with_value),
         "Answer-value containment among GROUNDED answers only."),
        ("gold_span_validation_rate", rate(details, "gold_span_in_gold_chunk"), n,
         "Dataset check: gold span present in gold chunk of the evaluated DB. Must be 1.0 on the corpus the QA set was built from."),
    ]
    return [
        {"phase": phase, "metric": name, "value": (round(v, 4) if isinstance(v, float) else v),
         "n": count, "definition": definition}
        for name, v, count, definition in metrics
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--qa", required=True, help="QA evaluation dataset CSV")
    parser.add_argument("--db", required=True, help="Source DB (copied; never written)")
    parser.add_argument("--phase", default="before", help="Phase label for metrics rows")
    parser.add_argument("--out", required=True, help="Metrics CSV (appended if it exists)")
    parser.add_argument("--detail-out", help="Per-question detail CSV")
    parser.add_argument("--build-corpus", help="Comma-separated tickers: repair + SEC-ingest into the DB copy first")
    parser.add_argument("--save-db", help="Persist the (built) DB copy to this path")
    parser.add_argument("--allow-chroma-write", action="store_true",
                        help="Allow Chroma dual-write during corpus build (writes data/chroma_db)")
    args = parser.parse_args()

    with open(args.qa, newline="", encoding="utf-8") as f:
        qa_rows = list(csv.DictReader(f))
    print(f"QA questions: {len(qa_rows)}")

    build = [t.strip().upper() for t in args.build_corpus.split(",")] if args.build_corpus else None
    db, tmp_path = open_db_copy(args.db, build, args.save_db, args.allow_chroma_write)
    try:
        from backend.app.services.rag_service import RAGService

        print("RAG status on evaluated copy:", RAGService.get_rag_status(db))
        details = evaluate(db, qa_rows)
    finally:
        db.close()
        os.unlink(tmp_path)

    metrics = summarise(details, args.phase)
    out_path = Path(args.out)
    write_header = not out_path.exists()
    with open(out_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["phase", "metric", "value", "n", "definition"])
        if write_header:
            writer.writeheader()
        writer.writerows(metrics)
    print(f"\nmetrics ({args.phase}) -> {out_path}")
    for m in metrics:
        print(f"  {m['metric']}: {m['value']} (n={m['n']})")

    if args.detail_out:
        with open(args.detail_out, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(details[0].keys()))
            writer.writeheader()
            writer.writerows(details)
        print(f"per-question detail -> {args.detail_out}")


if __name__ == "__main__":
    main()
