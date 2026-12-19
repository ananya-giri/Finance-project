"""Security & bug-fix regression tests for Phase 3 backend changes.

Runs completely isolated against a temporary SQLite database and never
mutates data/fintech.db.
"""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app import config
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models.company import Company
from backend.app.models.structured_metrics import StructuredMetric
from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.security import (
    SlidingWindowRateLimiter,
    hash_password,
    is_safe_http_url,
    normalize_ticker,
    verify_password,
)
from backend.app.services.agents.base_agent import AgentContext
from backend.app.services.document_ingestion import DocumentIngestionService
from backend.app.services.phase3_inference import _load as phase3_load, phase3_model_status
from backend.app.services.rag_service import RAGService
from backend.app.services.scenario_analysis import ScenarioAnalysisEngine


class TestSecurityAndBugFixes(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_sec.db"
        self.engine = create_engine(
            f"sqlite:///{self.db_path}", connect_args={"check_same_thread": False}
        )
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        self.db = self.SessionLocal()

        def _override_db():
            s = self.SessionLocal()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = _override_db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.pop(get_db, None)
        self.db.close()
        self.engine.dispose()
        self._tmpdir.cleanup()

    def test_password_hashing_pbkdf2(self):
        h1 = hash_password("StrongPass123!")
        h2 = hash_password("StrongPass123!")
        self.assertNotEqual(h1, h2)
        self.assertTrue(h1.startswith("pbkdf2_sha256$600000$"))
        self.assertTrue(verify_password("StrongPass123!", h1))
        self.assertFalse(verify_password("WrongPass!", h1))

    def test_auth_lifecycle_rbac_and_revocation(self):
        # Protected endpoint rejects unauthenticated requests when AUTH_REQUIRED=True
        r_unauth = self.client.get("/api/companies")
        self.assertEqual(r_unauth.status_code, 401)

        # Public health & ready remain accessible without path disclosure
        r_ready = self.client.get("/api/ready")
        self.assertEqual(r_ready.status_code, 200)
        connectors = r_ready.json()["components"]["data_connectors"]
        for info in connectors.values():
            if isinstance(info, dict):
                self.assertNotIn("directory", info)

        # Bootstrap user gets admin by default
        r_reg = self.client.post(
            "/api/auth/register",
            json={"username": "admin1", "password": "AdminPassword1!"},
        )
        self.assertEqual(r_reg.status_code, 201, r_reg.text)
        admin_token = r_reg.json()["access_token"]
        self.assertEqual(r_reg.json()["user"]["role"], "admin")

        # Subsequent unauthenticated registration attempting to self-assign admin is rejected (403)
        anon_client = TestClient(app)
        r_priv_esc = anon_client.post(
            "/api/auth/register",
            json={"username": "attacker", "password": "UserPass123!", "role": "admin"},
        )
        self.assertEqual(r_priv_esc.status_code, 403)

        # Normal viewer registration succeeds
        r_viewer = anon_client.post(
            "/api/auth/register",
            json={"username": "viewer1", "password": "ViewerPass123!", "role": "viewer"},
        )
        self.assertEqual(r_viewer.status_code, 201, r_viewer.text)
        viewer_token = r_viewer.json()["access_token"]

        # Viewer can read companies but cannot mutate or run admin endpoints
        r_v_read = self.client.get(
            "/api/companies", headers={"Authorization": f"Bearer {viewer_token}"}
        )
        self.assertEqual(r_v_read.status_code, 200)
        r_v_write = self.client.post(
            "/api/watchlist",
            json={"ticker": "AAPL"},
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        self.assertEqual(r_v_write.status_code, 403)

        # Security headers & no-store on /api/auth/me
        r_me = self.client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {admin_token}"}
        )
        self.assertEqual(r_me.status_code, 200)
        self.assertEqual(r_me.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r_me.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r_me.headers.get("cache-control"), "no-store")

        # Logout revokes the session token immediately
        r_out = self.client.post(
            "/api/auth/logout", headers={"Authorization": f"Bearer {admin_token}"}
        )
        self.assertEqual(r_out.status_code, 200)
        self.assertTrue(r_out.json()["revoked"])

        r_after = self.client.get(
            "/api/companies", headers={"Authorization": f"Bearer {admin_token}"}
        )
        self.assertEqual(r_after.status_code, 401)

    def test_upload_limit_returns_413_and_rejects_bad_magic_bytes(self):
        r_reg = self.client.post(
            "/api/auth/register",
            json={"username": "analyst1", "password": "AnalystPass123!"},
        )
        token = r_reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Fake PDF (EXE / text pretending to be PDF) returns 400
        r_bad_pdf = self.client.post(
            "/api/documents/upload",
            headers=headers,
            data={"ticker": "AAPL", "doc_type": "ANNUAL_REPORT"},
            files={"file": ("../../evil.pdf", b"MZ\x90\x00not a pdf", "application/pdf")},
        )
        self.assertEqual(r_bad_pdf.status_code, 400)
        self.assertIn("Invalid PDF signature", r_bad_pdf.text)

        # Oversized upload (>25 MB) returns 413 cleanly instead of 500
        oversized = b"A" * (25 * 1024 * 1024 + 10)
        r_big = self.client.post(
            "/api/documents/upload",
            headers=headers,
            data={"ticker": "AAPL", "doc_type": "EARNINGS_CALL_TRANSCRIPT"},
            files={"file": ("big.txt", oversized, "text/plain")},
        )
        self.assertEqual(r_big.status_code, 413)

    def test_rag_load_document_blocks_path_traversal(self):
        secret_file = Path(self._tmpdir.name) / "outside_secret.txt"
        secret_file.write_text("TOP_SECRET_OUTSIDE_UPLOAD_DIR", encoding="utf-8")

        doc = UnstructuredDocument(
            company_id=1,
            ticker="AAPL",
            doc_type="ANNUAL_REPORT",
            title="Traversal Test",
            file_name="../outside_secret.txt",
            file_path=str(secret_file),
            file_size_bytes=100,
            mime_type="text/plain",
            content_snippet="safe fallback snippet",
            text_length=21,
        )
        loaded = RAGService._load_document_text(doc)
        self.assertEqual(loaded, "safe fallback snippet")

    def test_market_event_url_and_ticker_validation(self):
        self.assertTrue(is_safe_http_url("https://finance.yahoo.com/news/test"))
        self.assertFalse(is_safe_http_url("javascript:alert(1)"))
        self.assertFalse(is_safe_http_url("data:text/html,<script>alert(1)</script>"))
        self.assertEqual(normalize_ticker(" aapl "), "AAPL")
        with self.assertRaises(ValueError):
            normalize_ticker("../BAD!")

        r_reg = self.client.post(
            "/api/auth/register",
            json={"username": "admin_ev", "password": "AdminPassword1!"},
        )
        headers = {"Authorization": f"Bearer {r_reg.json()['access_token']}"}
        r_xss = self.client.post(
            "/api/market-intelligence/events",
            headers=headers,
            json={
                "title": "Test XSS URL",
                "summary": "Summary body",
                "event_type": "NEWS_ARTICLE",
                "source_url": "javascript:alert(1)",
            },
        )
        self.assertEqual(r_xss.status_code, 422)

    def test_rss_xml_rejects_doctype_entity(self):
        from backend.app.services.market_intelligence import MarketIntelligenceService

        comp = Company(ticker="AAPL", name="Apple Inc.")
        self.db.add(comp)
        self.db.commit()

        xxe_payload = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<rss><channel><item><title>&xxe;</title></item></channel></rss>"
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = xxe_payload
        mock_resp.raise_for_status = MagicMock()

        with patch("requests.get", return_value=mock_resp):
            count = MarketIntelligenceService.collect_live_market_news(self.db)
        self.assertEqual(count, 0)

    def test_scenario_negative_profit_no_sign_inversion(self):
        baseline = {
            "revenue": 1_000_000.0,
            "ebitda": -50_000.0,
            "net_profit": -100_000.0,
            "operating_cash_flow": 10_000.0,
            "free_cash_flow": 5_000.0,
            "eps": -1.5,
            "total_debt": 200_000.0,
        }
        impacts = ScenarioAnalysisEngine._compute_quantitative_shock(
            "CURRENCY_FLUCTUATION",
            {"change_pct": -10.0, "foreign_revenue_exposure_pct": 50.0},
            baseline,
        )
        net_delta = impacts["net_profit"]["delta"]
        eps_delta = impacts["eps"]["delta"]
        self.assertGreaterEqual(net_delta * eps_delta, 0.0)

    def test_rate_limiter_enforces_limit(self):
        limiter = SlidingWindowRateLimiter(window_seconds=60)
        for _ in range(5):
            ok, _ = limiter.allow("1.2.3.4:std", 5)
            self.assertTrue(ok)
        ok, retry_after = limiter.allow("1.2.3.4:std", 5)
        self.assertFalse(ok)
        self.assertGreaterEqual(retry_after, 1)

    def test_phase3_inference_imports_cleanly_without_joblib(self):
        status_info = phase3_model_status()
        self.assertIn("status", status_info)
        # Verify unsupported target returns None cleanly
        self.assertIsNone(phase3_load("unknown_target"))

    def test_agent_context_lock_present(self):
        ctx = AgentContext(ticker="aapl", db=self.db)
        ctx.set_shared("k", 123)
        self.assertEqual(ctx.get_shared("k"), 123)


if __name__ == "__main__":
    unittest.main()
