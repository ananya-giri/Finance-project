"""RAG citation-quality / fail-closed regression tests (item 1, phase 2).

Covers the 2026-12-16 measured fixes: centred citation excerpts,
citation span (topical-support) verification, the strengthened
sufficiency gate, refusal without candidate citations, removal of
boilerplate overclaim, fail-closed eligibility for missing
verification_status, and the Chroma relevance floor / blank-ticker
behaviour (fake collection; chromadb is not installed and
data/chroma_db is never written).

Isolated in-memory SQLite + deterministic FakeEmbedder; the
production DB is never touched, no network, no LLM keys.

Run from repo root:
    python -m unittest backend.tests.test_rag_citation_quality -v
"""

import hashlib
import inspect
import json
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models import (  # noqa: F401  (register tables)
    company,
    document_chunk,
    explainability,
    financial_statement,
    impact_assessment,
    market_intelligence,
    multi_agent,
    predictions,
    recommendations,
    scenario,
    structured_metrics,
    unstructured_doc,
    update_log,
)
from backend.app.models.company import Company
from backend.app.models.document_chunk import DocumentChunk
from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.services import chroma_service, rag_service
from backend.app.services.chroma_service import ChromaService
from backend.app.services.document_quality import is_evidence_eligible
from backend.app.services.rag_service import (
    RAGService,
    centred_excerpt,
    citation_support,
)
from backend.tests.test_core_reliability import FakeEmbedder

QUERY = "revenue growth margin expansion guidance"
SUPPORTING_TEXT = (
    "Company: Apple Inc. (AAPL) revenue growth margin expansion "
    "guidance remained strong as services revenue grew and operating "
    "margin expanded on disciplined costs."
)
# Shares exactly one content term ("revenue") with QUERY: retrieved by
# search (keyword gate) but must fail citation support verification.
WEAK_TEXT = (
    "Company: Apple Inc. (AAPL) revenue zebra quantum banana "
    "telescope volcano glacier notebook umbrella cactus harbor "
    "lantern mosaic pebble willow."
)


def make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


class CitationQualityTests(unittest.TestCase):
    def setUp(self):
        self.db = make_session()
        self._orig_embedder = rag_service.get_embedding_model
        rag_service.get_embedding_model = lambda: FakeEmbedder()
        comp = Company(ticker="AAPL", name="Apple Inc.",
                       sector="Technology", industry="Consumer Electronics")
        self.db.add(comp)
        self.db.commit()
        self.company_id = comp.id

    def tearDown(self):
        rag_service.get_embedding_model = self._orig_embedder
        self.db.close()

    def add_chunk(self, text, verification_status="UNVERIFIED_UPLOAD",
                  title="Apple filing"):
        meta = {"confidence_score": 0.75, "source": "aapl_filing.txt",
                "industry": "Technology", "geography": "Global",
                "date": "2025-01-01", "doc_category": "ANNUAL_REPORT"}
        if verification_status is not None:
            meta["verification_status"] = verification_status
        doc = UnstructuredDocument(
            company_id=self.company_id, ticker="AAPL",
            doc_type="ANNUAL_REPORT", title=title,
            fiscal_period="2025-FY", file_name="aapl_filing.txt",
            file_path="/nonexistent/aapl_filing.txt",
            file_size_bytes=len(text), content_snippet=text[:200],
            text_length=len(text), metadata_json=json.dumps(meta),
        )
        self.db.add(doc)
        self.db.flush()
        embedding = list(FakeEmbedder().embed([text]))[0]
        chunk = DocumentChunk(
            document_id=doc.id, chunk_index=0, ticker="AAPL",
            doc_type="ANNUAL_REPORT", fiscal_period="2025-FY",
            chunk_text=text,
            chunk_hash=hashlib.sha256(text.encode()).hexdigest(),
            embedding_json=json.dumps([float(v) for v in embedding]),
            metadata_json=json.dumps(meta),
        )
        self.db.add(chunk)
        self.db.commit()
        return doc.id, chunk.id

    # -- excerpt centring --------------------------------------------------

    def test_excerpt_centred_on_matching_span_not_chunk_start(self):
        filler = " ".join(["boilerplate"] * 80)
        text = f"{filler} revenue growth reached 42 percent this year {filler}"
        excerpt = centred_excerpt("revenue growth", text)
        self.assertIn("revenue growth reached 42 percent", excerpt)
        self.assertTrue(excerpt.startswith("..."))
        self.assertLessEqual(len(excerpt), 286)

    def test_excerpt_short_text_unchanged_and_no_match_falls_back(self):
        self.assertEqual(centred_excerpt("revenue", "short text"), "short text")
        long_text = "z" * 500
        self.assertEqual(centred_excerpt("revenue growth", long_text),
                         "z" * 280 + "...")

    # -- support verification ----------------------------------------------

    def test_citation_support_accepts_topical_chunk_with_stemming(self):
        result = citation_support(
            "What were total revenues and customers?",
            "Total revenue grew as customer counts rose.")
        self.assertTrue(result["supported"])
        self.assertEqual(result["coverage"], 1.0)

    def test_citation_support_rejects_single_term_overlap(self):
        result = citation_support(QUERY, WEAK_TEXT)
        self.assertFalse(result["supported"])
        self.assertEqual(result["matched_terms"], ["revenue"])

    def test_citation_support_rejects_unrelated_chunk(self):
        result = citation_support(QUERY, "zebra quantum banana telescope")
        self.assertFalse(result["supported"])
        self.assertEqual(result["matched_terms"], [])

    # -- sufficiency gate ----------------------------------------------------

    def test_sufficiency_requires_support_not_similarity_alone(self):
        # Similarity 0.90 (above the old 0.82 bypass) but no shared
        # content terms: must refuse.
        evidence = [{"text": "zebra quantum banana telescope volcano",
                     "similarity_score": 0.90}]
        sufficient, reason = RAGService._is_evidence_sufficient(
            QUERY, evidence, min_similarity=0.68)
        self.assertFalse(sufficient)
        self.assertIn("similarity alone is not grounding", reason)

    def test_sufficiency_accepts_verified_above_threshold(self):
        evidence = [{"text": SUPPORTING_TEXT, "similarity_score": 0.75}]
        sufficient, _ = RAGService._is_evidence_sufficient(
            QUERY, evidence, min_similarity=0.68)
        self.assertTrue(sufficient)

    def test_sufficiency_rejects_verified_below_threshold(self):
        evidence = [{"text": SUPPORTING_TEXT, "similarity_score": 0.50}]
        sufficient, reason = RAGService._is_evidence_sufficient(
            QUERY, evidence, min_similarity=0.68)
        self.assertFalse(sufficient)
        self.assertIn("below the required relevance threshold", reason)

    # -- grounded recommendation behaviour -----------------------------------

    def test_recommendation_default_top_k_matches_search_depth(self):
        default = inspect.signature(
            RAGService.generate_grounded_recommendation).parameters["top_k"].default
        self.assertEqual(default, 5)

    def test_unverified_citations_dropped_and_chunk_id_present(self):
        _, good_chunk_id = self.add_chunk(SUPPORTING_TEXT, title="Good filing")
        self.add_chunk(WEAK_TEXT, title="Weak filing")
        result = RAGService.generate_grounded_recommendation(
            self.db, query=QUERY, ticker="AAPL", min_similarity=0.0)
        self.assertEqual(result["status"], "GROUNDED")
        self.assertEqual([c["chunk_id"] for c in result["citations"]],
                         [good_chunk_id])
        self.assertTrue(all(c["support_verified"] for c in result["citations"]))
        self.assertGreaterEqual(result["unverified_citation_count"], 1)
        self.assertNotIn("Weak filing",
                         " ".join(c["title"] for c in result["citations"]))

    def test_refusal_attaches_no_candidate_citations(self):
        self.add_chunk(WEAK_TEXT)
        result = RAGService.generate_grounded_recommendation(
            self.db, query=QUERY, ticker="AAPL", min_similarity=0.0)
        self.assertEqual(result["status"], "INSUFFICIENT_EVIDENCE")
        self.assertFalse(result["grounded"])
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["key_findings"], [])

    def test_no_boilerplate_overclaim_in_grounded_text(self):
        self.add_chunk(SUPPORTING_TEXT)
        result = RAGService.generate_grounded_recommendation(
            self.db, query=QUERY, ticker="AAPL", min_similarity=0.0)
        self.assertEqual(result["status"], "GROUNDED")
        self.assertNotIn("cross-verified", result["recommendation"])
        self.assertNotIn("Strategic Guidance", result["recommendation"])
        self.assertNotIn("Maintain disciplined capital allocation",
                         result["recommendation"])
        self.assertIn("not independent verification", result["recommendation"])

    def test_recommendation_retrieves_search_pool_then_thresholds(self):
        # Regression: filtering the candidate pool at 0.68 before
        # hybrid ranking changed the top-5 vs /rag/search and dropped
        # search-ranked evidence with similarity above 0.68. Retrieval
        # must use the 0.35 search floor; 0.68 then filters citations.
        captured = {}

        def fake_search(db, **kwargs):
            captured.update(kwargs)
            def ev(chunk_id, sim):
                return {"chunk_id": chunk_id, "document_id": 1,
                        "title": "Apple filing", "file_name": "a.txt",
                        "ticker": "AAPL", "doc_type": "ANNUAL_REPORT",
                        "fiscal_period": "2025-FY", "chunk_index": chunk_id,
                        "text": SUPPORTING_TEXT, "similarity_score": sim,
                        "metadata": {"confidence_score": 0.98}}
            return {"query": kwargs["query"], "results_count": 2,
                    "distinct_documents_count": 1,
                    "evidence": [ev(1, 0.90), ev(2, 0.50)]}

        orig = RAGService.search_evidence
        RAGService.search_evidence = staticmethod(fake_search)
        try:
            result = RAGService.generate_grounded_recommendation(
                self.db, query=QUERY, ticker="AAPL", min_similarity=0.68)
        finally:
            RAGService.search_evidence = orig
        self.assertEqual(captured["min_similarity"], 0.35)
        self.assertEqual(captured["top_k"], 5)
        self.assertEqual(result["status"], "GROUNDED")
        self.assertEqual([c["chunk_id"] for c in result["citations"]], [1])
        self.assertEqual(result["dropped_citation_count"], 1)
        self.assertEqual(result["unverified_citation_count"], 0)

    def test_blank_ticker_recommendation_fails_closed(self):
        self.add_chunk(SUPPORTING_TEXT)
        result = RAGService.generate_grounded_recommendation(
            self.db, query=QUERY, ticker="   ", min_similarity=0.0)
        self.assertEqual(result["status"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(result["citations"], [])

    # -- fail-closed eligibility ----------------------------------------------

    def test_missing_or_unknown_status_not_evidence_eligible(self):
        self.assertFalse(is_evidence_eligible({}))
        self.assertFalse(is_evidence_eligible({"verification_status": None}))
        self.assertFalse(is_evidence_eligible({"verification_status": ""}))
        self.assertFalse(is_evidence_eligible({"verification_status": "WHATEVER"}))
        self.assertFalse(is_evidence_eligible(
            {"verification_status": "QUARANTINED_MISMATCH"}))
        self.assertFalse(is_evidence_eligible({"verification_status": "SAMPLE"}))
        self.assertTrue(is_evidence_eligible(
            {"verification_status": "SAMPLE"}, include_sample=True))
        self.assertTrue(is_evidence_eligible({"verification_status": "VERIFIED"}))
        self.assertTrue(is_evidence_eligible(
            {"verification_status": "UNVERIFIED_UPLOAD"}))

    def test_missing_status_chunk_not_searchable(self):
        self.add_chunk(SUPPORTING_TEXT, verification_status=None)
        search = RAGService.search_evidence(
            self.db, query=QUERY, ticker="AAPL", min_similarity=0.0)
        self.assertEqual(search["evidence"], [])
        status = RAGService.get_rag_status(self.db)
        self.assertEqual(status["eligible_documents_count"], 0)
        self.assertEqual(status["status"], "EMPTY")


class FakeChromaCollection:
    def __init__(self, docs, metas, distances):
        self._docs, self._metas, self._distances = docs, metas, distances
        self.queried = False

    def count(self):
        return len(self._docs)

    def query(self, **kwargs):
        self.queried = True
        return {
            "documents": [self._docs],
            "metadatas": [self._metas],
            "distances": [self._distances],
            "ids": [[f"id{i}" for i in range(len(self._docs))]],
        }


class ChromaFloorTests(unittest.TestCase):
    def setUp(self):
        self._orig = chroma_service._get_financial_docs_collection

    def tearDown(self):
        chroma_service._get_financial_docs_collection = self._orig

    def install(self, fake):
        chroma_service._get_financial_docs_collection = lambda: fake

    def test_relevance_floor_and_fail_closed_status(self):
        fake = FakeChromaCollection(
            docs=["relevant verified", "irrelevant verified",
                  "relevant missing status", "relevant sample",
                  "relevant other ticker"],
            metas=[
                {"ticker": "AAPL", "verification_status": "VERIFIED"},
                {"ticker": "AAPL", "verification_status": "VERIFIED"},
                {"ticker": "AAPL"},
                {"ticker": "AAPL", "verification_status": "SAMPLE"},
                {"ticker": "TSLA", "verification_status": "VERIFIED"},
            ],
            # cosine distances: similarity = 1 - distance
            distances=[0.10, 0.80, 0.05, 0.05, 0.05],
        )
        self.install(fake)
        result = ChromaService.search_similar("revenue", ticker="AAPL")
        self.assertEqual([r["text"] for r in result["results"]],
                         ["relevant verified"])
        self.assertEqual(result["results"][0]["similarity_score"], 0.9)

    def test_blank_ticker_fails_closed_without_querying(self):
        fake = FakeChromaCollection(["x"], [{"ticker": "AAPL"}], [0.1])
        self.install(fake)
        for blank in ("", "   "):
            result = ChromaService.search_similar("revenue", ticker=blank)
            self.assertEqual(result["results"], [])
            self.assertEqual(result["total_found"], 0)
        self.assertFalse(fake.queried)

    def test_none_and_all_fail_closed_without_querying(self):
        # Decision 2 (2026-12-16): unscoped cross-company Chroma
        # search was removed; None/"ALL" fail closed like blank.
        fake = FakeChromaCollection(
            docs=["aapl doc", "tsla doc"],
            metas=[{"ticker": "AAPL", "verification_status": "VERIFIED"},
                   {"ticker": "TSLA", "verification_status": "VERIFIED"}],
            distances=[0.1, 0.2],
        )
        self.install(fake)
        for variant in (None, "ALL", " all "):
            result = ChromaService.search_similar("revenue", ticker=variant)
            self.assertEqual(result["results"], [], variant)
            self.assertEqual(result["total_found"], 0, variant)
            self.assertIn("cross-company", result.get("reason", ""))
        self.assertFalse(fake.queried)


if __name__ == "__main__":
    unittest.main()
