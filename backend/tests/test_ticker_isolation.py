"""Ticker-isolation tests (Subham workstream item 3, 2026-12-16).

Extends the two pre-existing isolation tests in
backend/tests/test_core_reliability.py (2 tickers, sequential,
retrieval-level only, plus ingestion quarantine) with:

- multi-company retrieval (4 tickers, marker content per ticker),
- concurrent queries from multiple threads, each with its own DB
  session (mirrors the sync FastAPI endpoints running in a threadpool
  with a per-request session from get_db),
- metadata-filter bypass attempts (query text naming another company,
  ticker case/whitespace/unknown/empty/None/ALL variations),
- citation/answer-level isolation via generate_grounded_recommendation,
- quarantined and chunk/document ticker-mismatched rows staying
  unsearchable, including under concurrency,
- shared module-level tool context (langchain_tools) thread isolation.

Fixtures are seeded directly as model rows in an isolated temporary
SQLite file (a file, not :memory:, so each thread gets its own
connection/session like production). The production DB
(data/fintech.db) is never touched, no network, no LLM keys, and the
deterministic FakeEmbedder from test_core_reliability is reused.

Run from repo root:
    python -m unittest backend.tests.test_ticker_isolation -v
"""

import hashlib
import json
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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
from backend.app.services import rag_service
from backend.app.services.rag_service import RAGService
from backend.tests.test_core_reliability import FakeEmbedder

# ticker -> (company name, unmistakable marker token seeded only in
# that ticker's documents)
COMPANIES = {
    "AAPL": ("Apple Inc.", "zqxappleseed"),
    "TSLA": ("Tesla Inc.", "zqxteslacoil"),
    "NVDA": ("NVIDIA Corporation", "zqxnvidiacore"),
    "MSFT": ("Microsoft Corporation", "zqxmicrocloud"),
}

# Markers that must never appear in any search result: a quarantined
# document's chunk row (simulating a stale/pre-repair chunk) and a
# chunk whose denormalized ticker disagrees with its parent document.
QUARANTINED_MARKER = "zqxquarantineddoc"
MISMATCHED_MARKER = "zqxmismatchedchunk"

SHARED_QUERY = "revenue margin outlook growth performance"


class TickerIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self._tmpdir.name) / "isolation_test.db"
        self.engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self._orig_embedder = rag_service.get_embedding_model
        rag_service.get_embedding_model = lambda: FakeEmbedder()
        self.doc_ids = {ticker: set() for ticker in COMPANIES}
        self._seed()

    def tearDown(self):
        rag_service.get_embedding_model = self._orig_embedder
        self.engine.dispose()
        self._tmpdir.cleanup()

    # -- fixture seeding -------------------------------------------------

    def _add_document(self, db, company_row, ticker, title, text,
                      verification_status="UNVERIFIED_UPLOAD",
                      chunk_ticker=None):
        meta = {
            "verification_status": verification_status,
            "confidence_score": 0.75,
            "source": f"{ticker.lower()}_filing.txt",
            "industry": "Technology",
            "geography": "Global",
            "date": "2025-01-01",
            "doc_category": "ANNUAL_REPORT",
        }
        doc = UnstructuredDocument(
            company_id=company_row.id,
            ticker=ticker,
            doc_type="ANNUAL_REPORT",
            title=title,
            fiscal_period="2025-FY",
            file_name=f"{ticker.lower()}_filing.txt",
            file_path=f"/nonexistent/{ticker.lower()}_filing.txt",
            file_size_bytes=len(text),
            content_snippet=text[:200],
            text_length=len(text),
            metadata_json=json.dumps(meta),
        )
        db.add(doc)
        db.flush()
        embedding = list(FakeEmbedder().embed([text]))[0]
        chunk = DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            ticker=chunk_ticker or ticker,
            doc_type="ANNUAL_REPORT",
            fiscal_period="2025-FY",
            chunk_text=text,
            chunk_hash=hashlib.sha256(text.encode()).hexdigest(),
            embedding_json=json.dumps([float(v) for v in embedding]),
            metadata_json=json.dumps(meta),
        )
        db.add(chunk)
        db.flush()
        return doc.id

    def _seed(self):
        db = self.Session()
        try:
            companies = {}
            for ticker, (name, _marker) in COMPANIES.items():
                row = Company(ticker=ticker, name=name,
                              sector="Technology", industry="Software")
                db.add(row)
                db.flush()
                companies[ticker] = row

            # Two documents per ticker. Shared vocabulary (revenue,
            # margin, outlook, growth, performance) makes every
            # document a topical match for SHARED_QUERY, so only the
            # ticker filter can keep other companies out.
            # Distinct per-ticker vocabulary keeps near-duplicate
            # suppression (Jaccard > 0.65) from masking cross-ticker
            # returns in an unscoped search.
            vocab = {
                "AAPL": "iphone ipad macbook wearables services subscriptions "
                        "appstore silicon handset retail stores",
                "TSLA": "vehicle deliveries gigafactory battery charging "
                        "autopilot energy storage solar powertrain",
                "NVDA": "gpu datacenter cuda accelerator networking inference "
                        "training clusters graphics workstation",
                "MSFT": "azure windows office linkedin gaming cloud "
                        "enterprise licensing copilot servers",
            }
            for ticker, (name, marker) in COMPANIES.items():
                for idx, flavour in enumerate(
                        ("segment results and capital allocation",
                         "guidance risks and operating leverage")):
                    text = (
                        f"Company: {name} ({ticker})\n"
                        f"{marker} revenue margin outlook growth performance "
                        f"{flavour} {vocab[ticker]} {marker} disclosure "
                        f"number {idx} for {name} shareholders."
                    )
                    doc_id = self._add_document(
                        db, companies[ticker], ticker,
                        title=f"{name} filing {marker} {idx}", text=text)
                    self.doc_ids[ticker].add(doc_id)

            # Quarantined document filed under AAPL whose chunk row
            # still exists (stale/pre-repair state): retrieval must
            # exclude it even though the row is present.
            self._add_document(
                db, companies["AAPL"], "AAPL",
                title=f"Quarantined filing {QUARANTINED_MARKER}",
                text=(f"{QUARANTINED_MARKER} revenue margin outlook growth "
                      f"performance quarantined disclosure."),
                verification_status="QUARANTINED_MISMATCH")

            # Contaminated chunk: parent document is TSLA, denormalized
            # chunk ticker says AAPL. Neither ticker may retrieve it.
            self._add_document(
                db, companies["TSLA"], "TSLA",
                title=f"Mismatched filing {MISMATCHED_MARKER}",
                text=(f"{MISMATCHED_MARKER} revenue margin outlook growth "
                      f"performance mismatched disclosure."),
                chunk_ticker="AAPL")

            db.commit()
        finally:
            db.close()

    # -- helpers ----------------------------------------------------------

    def search(self, ticker, query=SHARED_QUERY, session=None):
        own_session = session is None
        db = session or self.Session()
        try:
            return RAGService.search_evidence(
                db, query=query, ticker=ticker,
                min_similarity=0.0, top_k=10)
        finally:
            if own_session:
                db.close()

    def assert_evidence_isolated(self, evidence, ticker):
        """Every chunk belongs to `ticker`; no foreign marker anywhere."""
        for ev in evidence:
            self.assertEqual(ev["ticker"], ticker,
                             f"chunk from {ev['ticker']} leaked into {ticker}")
            self.assertIn(ev["document_id"], self.doc_ids[ticker],
                          f"document {ev['document_id']} is not a {ticker} document")
            haystack = f"{ev['title']} {ev['text']}".lower()
            for other, (_name, marker) in COMPANIES.items():
                if other != ticker:
                    self.assertNotIn(marker, haystack,
                                     f"{other} marker leaked into {ticker} result")
            self.assertNotIn(QUARANTINED_MARKER, haystack)
            self.assertNotIn(MISMATCHED_MARKER, haystack)

    # -- 1. multi-company retrieval ---------------------------------------

    def test_multi_company_retrieval_isolated_per_ticker(self):
        for ticker, (_name, marker) in COMPANIES.items():
            with self.subTest(ticker=ticker):
                result = self.search(ticker)
                self.assertTrue(result["evidence"],
                                f"no evidence returned for {ticker} (vacuous pass)")
                self.assert_evidence_isolated(result["evidence"], ticker)
                self.assertTrue(
                    any(marker in ev["text"] for ev in result["evidence"]),
                    f"{ticker} marker missing from its own results")

    def test_alternating_queries_return_stable_isolated_results(self):
        # No shared cache/state may carry one ticker's results into the
        # next query: A, B, A must give identical, isolated A results.
        first = self.search("AAPL")
        other = self.search("NVDA")
        second = self.search("AAPL")
        self.assert_evidence_isolated(other["evidence"], "NVDA")
        self.assertEqual(
            [ev["document_id"] for ev in first["evidence"]],
            [ev["document_id"] for ev in second["evidence"]])

    # -- 2. concurrent queries ---------------------------------------------

    def test_concurrent_queries_no_cross_contamination(self):
        tickers = sorted(COMPANIES)
        rounds = 25  # 25 x 4 tickers = 100 simultaneous-ish searches
        barrier = threading.Barrier(len(tickers))

        def one_query(ticker):
            # Own session per thread, as get_db does per request.
            db = self.Session()
            try:
                barrier.wait(timeout=30)
                return ticker, RAGService.search_evidence(
                    db, query=SHARED_QUERY, ticker=ticker,
                    min_similarity=0.0, top_k=10)
            finally:
                db.close()

        for _ in range(rounds):
            with ThreadPoolExecutor(max_workers=len(tickers)) as pool:
                results = list(pool.map(one_query, tickers))
            for ticker, result in results:
                self.assertTrue(result["evidence"],
                                f"empty concurrent result for {ticker}")
                self.assert_evidence_isolated(result["evidence"], ticker)

    def test_concurrent_recommendations_citations_isolated(self):
        tickers = sorted(COMPANIES)
        barrier = threading.Barrier(len(tickers))

        def one_recommendation(ticker):
            db = self.Session()
            try:
                barrier.wait(timeout=30)
                return ticker, RAGService.generate_grounded_recommendation(
                    db, query=SHARED_QUERY, ticker=ticker,
                    min_similarity=0.0, top_k=4)
            finally:
                db.close()

        for _ in range(10):  # 10 x 4 = 40 concurrent recommendations
            with ThreadPoolExecutor(max_workers=len(tickers)) as pool:
                results = list(pool.map(one_recommendation, tickers))
            for ticker, result in results:
                self.assertTrue(result["citations"],
                                f"no citations for {ticker} (vacuous pass)")
                for citation in result["citations"]:
                    self.assertEqual(citation["ticker"], ticker)
                    self.assertIn(citation["document_id"], self.doc_ids[ticker])
                self._assert_no_foreign_marker(result["recommendation"], ticker)

    # -- 3. metadata-filter bypass attempts --------------------------------

    def test_query_naming_other_company_stays_scoped(self):
        # Query text itself asks for another company; the ticker scope
        # must still win over topical similarity.
        attempts = [
            ("AAPL", "Tesla TSLA zqxteslacoil vehicle revenue margin outlook"),
            ("TSLA", "Apple AAPL zqxappleseed iphone revenue margin outlook"),
            ("NVDA", "Microsoft MSFT zqxmicrocloud azure revenue margin outlook"),
            ("MSFT", "NVIDIA NVDA zqxnvidiacore gpu revenue margin outlook"),
        ]
        for ticker, query in attempts:
            with self.subTest(ticker=ticker, query=query):
                result = self.search(ticker, query=query)
                self.assert_evidence_isolated(result["evidence"], ticker)

    def test_ticker_case_variants_stay_scoped(self):
        for variant in ("aapl", "AaPl", "tsla", "NvDa"):
            with self.subTest(ticker=variant):
                result = self.search(variant)
                self.assertTrue(result["evidence"],
                                f"case variant {variant!r} returned nothing")
                self.assert_evidence_isolated(
                    result["evidence"], variant.upper())

    def test_ticker_whitespace_fails_closed(self):
        # Surrounding whitespace may either be normalised (own docs
        # only) or rejected (empty); it must never widen the scope.
        for variant, ticker in ((" AAPL ", "AAPL"), ("AAPL\n", "AAPL"),
                                ("\tTSLA", "TSLA"), (" NVDA", "NVDA")):
            with self.subTest(ticker=repr(variant)):
                result = self.search(variant)
                self.assert_evidence_isolated(result["evidence"], ticker)

    def test_unknown_ticker_returns_empty_never_everything(self):
        for variant in ("ZZZZ", "AAPL2", "AAP", "AAPL,TSLA",
                        "AAPL OR TSLA", "%", "_", "AAPL' OR '1'='1"):
            with self.subTest(ticker=variant):
                result = self.search(variant)
                self.assertEqual(result["evidence"], [],
                                 f"unknown ticker {variant!r} returned evidence")
                self.assertEqual(result["results_count"], 0)

    def test_empty_ticker_fails_closed(self):
        # An empty/blank ticker is a missing scope, not a request for
        # every company: it must return nothing.
        for variant in ("", "   "):
            with self.subTest(ticker=repr(variant)):
                result = self.search(variant)
                self.assertEqual(
                    result["evidence"], [],
                    f"empty ticker {variant!r} returned "
                    f"{[ev['ticker'] for ev in result['evidence']]} "
                    f"instead of failing closed")

    def test_none_and_all_ticker_fail_closed(self):
        """Decision 2 (2026-12-16): unscoped cross-company search was
        removed. None/"ALL" (any case/whitespace) must return no
        evidence and an explicit reason, never every company. This
        replaces the earlier characterization test that pinned
        None/"ALL" as the deliberate cross-company mode (measured
        37.5% contamination on the 32-question QA set)."""
        for variant in (None, "ALL", "all", " ALL "):
            with self.subTest(ticker=variant):
                result = self.search(variant)
                self.assertEqual(result["evidence"], [],
                                 f"ticker={variant!r} returned evidence")
                self.assertEqual(result["results_count"], 0)
                self.assertIn("cross-company", result.get("reason", ""))

    def test_unscoped_recommendation_fails_closed(self):
        """generate_grounded_recommendation with missing/blank/None/
        "ALL" ticker: INSUFFICIENT_EVIDENCE, no citations, explicit
        ticker-scope reason; no company marker in the answer text."""
        db = self.Session()
        try:
            for variant in (None, "", "   ", "ALL", " all "):
                with self.subTest(ticker=repr(variant)):
                    result = RAGService.generate_grounded_recommendation(
                        db, query=SHARED_QUERY, ticker=variant,
                        min_similarity=0.0, top_k=4)
                    self.assertEqual(result["status"],
                                     "INSUFFICIENT_EVIDENCE")
                    self.assertFalse(result["grounded"])
                    self.assertEqual(result["citations"], [])
                    self.assertIsNone(result["target_ticker"])
                    self.assertIn(
                        "cross-company",
                        result.get("insufficient_evidence_reason") or "")
                    for _name, marker in COMPANIES.values():
                        self.assertNotIn(
                            marker, result["recommendation"].lower())
        finally:
            db.close()

    def test_rag_request_schemas_require_ticker_scope(self):
        """API schemas: ticker is required for /rag/search and
        /rag/recommend; missing/None/blank/"ALL" are rejected (422
        at the API), a real ticker is normalised. schemas.py is
        loaded directly so this test does not need FastAPI (the
        package __init__ imports the router); pydantic is a declared
        requirement."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "finintel_schemas_under_test",
            Path(__file__).resolve().parents[1] / "app" / "api" / "schemas.py")
        schemas = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(schemas)
        for cls in (schemas.RAGSearchRequest, schemas.RAGRecommendRequest):
            with self.subTest(schema=cls.__name__):
                self.assertEqual(
                    cls(query="q", ticker=" aapl ").ticker, "AAPL")
                for bad in ({}, {"ticker": None}, {"ticker": ""},
                            {"ticker": "   "}, {"ticker": "ALL"},
                            {"ticker": " all "}):
                    with self.assertRaises(Exception):
                        cls(query="q", **bad)

    def test_langchain_tool_refuses_unscoped_search(self):
        """search_knowledge_base with no requested ticker and no
        crew context, or an explicit/context "ALL", must refuse
        instead of searching across companies."""
        stubbed = "langchain_core" not in sys.modules
        if stubbed:
            core = types.ModuleType("langchain_core")
            tools = types.ModuleType("langchain_core.tools")
            tools.tool = lambda fn: fn
            core.tools = tools
            sys.modules["langchain_core"] = core
            sys.modules["langchain_core.tools"] = tools
        try:
            import backend.app.services.langchain_tools as tools_module
            # With real langchain_core installed the @tool decorator
            # wraps the function; unwrap to the plain callable.
            search_tool = tools_module.search_knowledge_base
            search_fn = getattr(search_tool, "func", search_tool)
            try:
                tools_module.clear_tool_context()
                for kwargs in ({}, {"ticker": ""}, {"ticker": "ALL"},
                               {"ticker": " all "}):
                    with self.subTest(kwargs=kwargs):
                        out = search_fn(
                            SHARED_QUERY, **kwargs)
                        self.assertIn("Refused", out)
                        self.assertIn("cross-company", out)
                tools_module.set_tool_context(db=object(), ticker="ALL")
                out = search_fn(SHARED_QUERY)
                self.assertIn("Refused", out)
            finally:
                tools_module.clear_tool_context()
        finally:
            if stubbed:
                sys.modules.pop("backend.app.services.langchain_tools", None)
                sys.modules.pop("langchain_core.tools", None)
                sys.modules.pop("langchain_core", None)

    # -- 4. citation / answer-level isolation ------------------------------

    def _assert_no_foreign_marker(self, text, ticker):
        lowered = text.lower()
        for other, (_name, marker) in COMPANIES.items():
            if other != ticker:
                self.assertNotIn(marker, lowered,
                                 f"{other} marker in {ticker} answer text")
        self.assertNotIn(QUARANTINED_MARKER, lowered)
        self.assertNotIn(MISMATCHED_MARKER, lowered)

    def test_citation_isolation_grounded_recommendation(self):
        db = self.Session()
        try:
            for ticker in COMPANIES:
                with self.subTest(ticker=ticker):
                    result = RAGService.generate_grounded_recommendation(
                        db, query=SHARED_QUERY, ticker=ticker,
                        min_similarity=0.0, top_k=4)
                    self.assertTrue(result["citations"],
                                    f"no citations for {ticker} (vacuous pass)")
                    for citation in result["citations"]:
                        self.assertEqual(citation["ticker"], ticker)
                        self.assertIn(citation["document_id"],
                                      self.doc_ids[ticker])
                        self._assert_no_foreign_marker(citation["excerpt"], ticker)
                    self._assert_no_foreign_marker(
                        result["recommendation"], ticker)
                    for finding in result["key_findings"]:
                        self._assert_no_foreign_marker(finding, ticker)
        finally:
            db.close()

    def test_recommendation_naming_other_company_stays_scoped(self):
        db = self.Session()
        try:
            result = RAGService.generate_grounded_recommendation(
                db,
                query="Tesla TSLA zqxteslacoil revenue margin outlook growth",
                ticker="AAPL", min_similarity=0.0, top_k=4)
            for citation in result["citations"]:
                self.assertEqual(citation["ticker"], "AAPL")
                self.assertIn(citation["document_id"], self.doc_ids["AAPL"])
            self._assert_no_foreign_marker(result["recommendation"], "AAPL")
        finally:
            db.close()

    # -- 5. quarantined / mismatched rows ----------------------------------

    def test_quarantined_and_mismatched_chunks_never_searchable(self):
        # Sequential counterpart; the concurrent tests above assert the
        # same markers stay absent under parallel load.
        for ticker in COMPANIES:
            with self.subTest(ticker=ticker):
                result = self.search(
                    ticker,
                    query=(f"{QUARANTINED_MARKER} {MISMATCHED_MARKER} "
                           f"revenue margin outlook growth"))
                self.assert_evidence_isolated(result["evidence"], ticker)

    # -- shared tool context ------------------------------------------------

    def test_langchain_tool_context_is_thread_isolated(self):
        # langchain_tools' docstring promises "Thread-local DB context",
        # and crewai_orchestrator sets _current_db/_current_ticker per
        # run. Two concurrent crew runs (sync endpoint, threadpool)
        # must not see each other's scope. langchain_core is not in
        # the test venv, so stub its @tool decorator (identity) just
        # for this import; the module under test is the real file.
        stubbed = "langchain_core" not in sys.modules
        if stubbed:
            core = types.ModuleType("langchain_core")
            tools = types.ModuleType("langchain_core.tools")
            tools.tool = lambda fn: fn
            core.tools = tools
            sys.modules["langchain_core"] = core
            sys.modules["langchain_core.tools"] = tools
        try:
            import backend.app.services.langchain_tools as tools_module

            sentinel_db = object()
            tools_module._current_ticker = "AAPL"
            tools_module._current_db = sentinel_db
            try:
                def other_crew():
                    tools_module._current_ticker = "TSLA"
                    tools_module._current_db = object()

                worker = threading.Thread(target=other_crew)
                worker.start()
                worker.join(timeout=30)
                self.assertEqual(
                    tools_module._current_ticker, "AAPL",
                    "another thread's crew run overwrote this run's "
                    "ticker scope (module-global, not thread-local)")
                self.assertIs(tools_module._current_db, sentinel_db)
            finally:
                tools_module._current_ticker = None
                tools_module._current_db = None
        finally:
            if stubbed:
                sys.modules.pop("backend.app.services.langchain_tools", None)
                sys.modules.pop("langchain_core.tools", None)
                sys.modules.pop("langchain_core", None)


if __name__ == "__main__":
    unittest.main()
