"""Idempotent production-data repair for FinIntel Core Reliability.

Repairs, without deleting user data:
- documents filed under the wrong ticker  -> QUARANTINED_MISMATCH
- exact duplicate documents              -> QUARANTINED_DUPLICATE
- sample/demo documents                  -> SAMPLE
- seeded demo market events              -> labelled SAMPLE_SEED, low confidence
- chunks belonging to ineligible docs    -> removed from the vector index

Optionally indexes every eligible document and ingests the latest SEC
EDGAR 10-K/10-Q for a ticker so RAG has real primary-source evidence.
Safe to run repeatedly.
"""

from __future__ import annotations

import html
import json
import logging
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import requests
from sqlalchemy.orm import Session

from backend.app.config import SEC_EDGAR_USER_AGENT
from backend.app.models.document_chunk import DocumentChunk
from backend.app.models.market_intelligence import MarketIntelligenceEvent
from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.services.document_quality import assess_document, content_hash, parse_metadata

logger = logging.getLogger(__name__)

# Titles created by MarketIntelligenceService.seed_sample_events().
SEEDED_EVENT_TITLES = {
    "US Section 301 EV and Semiconductor Tariff Restructuring",
    "Multilateral Export Controls Imposed on Advanced Gate-All-Around (GAA) Tech",
    "OFAC Secondary Financial Sanctions Target Cross-Border Payment Gateways",
    "Export Quotas Tightened on Critical Battery Minerals and Rare Earth Elements",
    "OECD Pillar Two 15% Global Minimum Corporate Tax Enactment",
    "European Union Corporate Sustainability Due Diligence Directive (CSDDD)",
    "Global Semiconductor Supply Resilience & Capacity Report 2025-2027",
    "Federal Reserve Monetary Policy Committee Signal & Neutral Rate Assessment",
    "EPA Clean Power Plan Greenhouse Gas Emission Standards Finalized",
    "Breakthrough Generative Enterprise AI Models Intensify Cloud Hyperscaler Rivalry",
}


def _document_text(doc: UnstructuredDocument) -> str:
    """Best available text: uploaded file if present, else stored snippet."""
    from pathlib import Path

    if doc.file_path:
        path = Path(doc.file_path)
        if path.exists() and path.suffix.lower() in {".txt", ".csv", ".json", ".log", ".md"}:
            try:
                return path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                pass
    return doc.content_snippet or ""


def repair_documents(db: Session, apply: bool = True) -> Dict[str, Any]:
    docs = db.query(UnstructuredDocument).order_by(UnstructuredDocument.id).all()
    seen_hashes: Dict[str, int] = {}
    report: List[Dict[str, Any]] = []

    for doc in docs:
        meta = parse_metadata(doc.metadata_json)
        text = _document_text(doc)
        assessment = assess_document(
            ticker=doc.ticker,
            file_name=doc.file_name or "",
            title=doc.title or "",
            text=text,
            source=str(meta.get("source", "")),
            custom_metadata=meta,
        )
        doc_hash = assessment["content_hash"]
        if doc_hash in seen_hashes and assessment["verification_status"] not in {
            "QUARANTINED_MISMATCH",
        }:
            assessment["verification_status"] = "QUARANTINED_DUPLICATE"
            assessment["verification_reason"] = (
                f"Exact duplicate of document #{seen_hashes[doc_hash]}."
            )
            assessment["confidence_score"] = 0.0
        else:
            seen_hashes.setdefault(doc_hash, doc.id)

        eligible = (
            not assessment["verification_status"].startswith("QUARANTINED")
            and assessment["verification_status"] != "SAMPLE"
        )
        chunks_removed = 0
        if apply:
            doc.metadata_json = json.dumps({**meta, **assessment})
            if not eligible:
                chunks_removed = (
                    db.query(DocumentChunk)
                    .filter(DocumentChunk.document_id == doc.id)
                    .delete(synchronize_session=False)
                )
                try:
                    from backend.app.services.chroma_service import ChromaService
                    ChromaService.delete_document_chunks(str(doc.id))
                except Exception:
                    pass
        report.append(
            {
                "document_id": doc.id,
                "ticker": doc.ticker,
                "title": doc.title,
                "verification_status": assessment["verification_status"],
                "declared_ticker": assessment["declared_ticker"],
                "reason": assessment["verification_reason"],
                "chunks_removed": chunks_removed,
            }
        )

    if apply:
        db.commit()
    return {"documents": report, "applied": apply}


def repair_seeded_events(db: Session, apply: bool = True) -> Dict[str, Any]:
    events = db.query(MarketIntelligenceEvent).all()
    relabelled = []
    for event in events:
        if event.title in SEEDED_EVENT_TITLES and event.source != "SAMPLE_SEED":
            relabelled.append(event.id)
            if apply:
                event.source = "SAMPLE_SEED"
                event.confidence_score = min(float(event.confidence_score or 0.5), 0.5)
    if apply and relabelled:
        db.commit()
    return {"relabelled_event_ids": relabelled, "applied": apply}


def reclassify_news_events(db: Session, apply: bool = True) -> Dict[str, Any]:
    """Re-run classification on stored non-sample news events."""
    from backend.app.services.market_intelligence import MarketIntelligenceService

    changed = []
    events = (
        db.query(MarketIntelligenceEvent)
        .filter(MarketIntelligenceEvent.source != "SAMPLE_SEED")
        .all()
    )
    for event in events:
        classified = MarketIntelligenceService.classify_external_event(
            f"{event.title}. {event.summary}"
        )
        if (
            classified["sentiment"] != event.sentiment
            or classified["impact_category"] != event.impact_category
            or classified["severity"] != event.severity
        ):
            changed.append(event.id)
            if apply:
                event.sentiment = classified["sentiment"]
                event.impact_category = classified["impact_category"]
                event.severity = classified["severity"]
                event.confidence_score = classified["confidence_score"]
    if apply and changed:
        db.commit()
    return {"reclassified_event_ids": changed, "applied": apply}


def index_eligible_documents(db: Session) -> Dict[str, Any]:
    from backend.app.services.rag_service import RAGService

    return RAGService.index_all_unindexed(db)


# ---------------------------------------------------------------------------
# SEC EDGAR primary-source ingestion
# ---------------------------------------------------------------------------

def _strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _relevant_excerpt(text: str, limit: int = 300_000) -> str:
    """Keep the filing head plus Risk Factors / MD&A when present."""
    if len(text) <= limit:
        return text
    parts = [text[:60_000]]
    for marker in ("ITEM 1A", "ITEM 7.", "ITEM 7 ", "MANAGEMENT'S DISCUSSION"):
        idx = text.upper().find(marker, 60_000)
        if idx != -1:
            parts.append(text[idx : idx + 110_000])
    excerpt = "\n\n".join(parts)
    return excerpt[:limit]


def ingest_latest_sec_filing(
    db: Session, ticker: str, form_types: tuple = ("10-K", "10-Q")
) -> Dict[str, Any]:
    """Fetch the latest 10-K/10-Q from SEC EDGAR and ingest it as evidence."""
    from backend.app.services.document_ingestion import DocumentIngestionService

    ticker = ticker.upper().strip()
    headers = {"User-Agent": SEC_EDGAR_USER_AGENT, "Accept-Encoding": "gzip, deflate"}

    # Known CIKs avoid depending on company_tickers.json (SEC sometimes
    # 403s it); fall back to the full ticker list for other symbols.
    known_ciks = {
        "AAPL": (320193, "Apple Inc."),
        "TSLA": (1318605, "Tesla, Inc."),
        "MSFT": (789019, "Microsoft Corporation"),
        "NVDA": (1045810, "NVIDIA Corporation"),
        "AMZN": (1018724, "Amazon.com, Inc."),
        "GOOGL": (1652044, "Alphabet Inc."),
        "META": (1326801, "Meta Platforms, Inc."),
    }
    cik = None
    company_name = ticker
    if ticker in known_ciks:
        cik, company_name = known_ciks[ticker]
    else:
        tickers_resp = requests.get(
            "https://www.sec.gov/files/company_tickers.json", headers=headers, timeout=30
        )
        tickers_resp.raise_for_status()
        for entry in tickers_resp.json().values():
            if entry.get("ticker", "").upper() == ticker:
                cik = int(entry["cik_str"])
                company_name = entry.get("title", ticker)
                break
    if cik is None:
        return {"status": "NOT_FOUND", "ticker": ticker, "message": "Ticker not found in SEC EDGAR."}

    submissions = requests.get(
        f"https://data.sec.gov/submissions/CIK{cik:010d}.json", headers=headers, timeout=30
    )
    submissions.raise_for_status()
    recent = submissions.json().get("filings", {}).get("recent", {})
    chosen = None
    for i, form in enumerate(recent.get("form", [])):
        if form in form_types:
            chosen = {
                "form": form,
                "accession": recent["accessionNumber"][i],
                "filing_date": recent["filingDate"][i],
                "report_date": recent["reportDate"][i],
                "primary_document": recent["primaryDocument"][i],
            }
            break
    if not chosen:
        return {"status": "NOT_FOUND", "ticker": ticker, "message": "No 10-K/10-Q filing found."}

    accession_nodash = chosen["accession"].replace("-", "")
    url = (
        f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/"
        f"{chosen['primary_document']}"
    )
    filing_resp = requests.get(url, headers=headers, timeout=60)
    filing_resp.raise_for_status()
    text = _relevant_excerpt(_strip_html(filing_resp.text))
    header = (
        f"Company: {company_name} ({ticker})\n"
        f"Form: {chosen['form']}\nFiling date: {chosen['filing_date']}\n"
        f"Report date: {chosen['report_date']}\nAccession: {chosen['accession']}\n"
        f"Source: SEC EDGAR {url}\n\n"
    )
    full_text = header + text
    doc_type = "ANNUAL_REPORT" if chosen["form"] == "10-K" else "QUARTERLY_REPORT"
    try:
        report_date = datetime.strptime(chosen["report_date"], "%Y-%m-%d").date()
    except Exception:
        # Never substitute today's date for a filing's report date.
        return {"status": "FAILED", "ticker": ticker,
                "message": f"SEC filing {chosen['accession']} has an "
                           f"unparseable report date: {chosen['report_date']!r}"}
    fiscal_period = f"{report_date.year}-FY" if chosen["form"] == "10-K" else f"{report_date.year}-Q{((report_date.month - 1) // 3) + 1}"

    result = DocumentIngestionService.ingest_document(
        db=db,
        ticker=ticker,
        doc_type=doc_type,
        title=f"{company_name} {chosen['form']} filed {chosen['filing_date']} (SEC EDGAR)",
        file_bytes=full_text.encode("utf-8"),
        original_filename=f"{ticker}_{chosen['form']}_{chosen['accession']}.txt",
        fiscal_period=fiscal_period,
        period_type="ANNUAL" if chosen["form"] == "10-K" else "QUARTERLY",
        period_date=report_date,
        custom_metadata={
            "source": "SEC_EDGAR",
            "source_url": url,
            "accession_number": chosen["accession"],
            "form_type": chosen["form"],
            "filing_date": chosen["filing_date"],
        },
    )
    result["sec"] = {**chosen, "url": url, "cik": cik}
    return result


def run_repair(
    db: Session,
    apply: bool = True,
    index: bool = False,
    sec_tickers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "documents": repair_documents(db, apply=apply),
        "seeded_events": repair_seeded_events(db, apply=apply),
        "reclassified_events": reclassify_news_events(db, apply=apply),
    }
    if apply and sec_tickers:
        result["sec_ingestion"] = []
        for ticker in sec_tickers:
            try:
                result["sec_ingestion"].append(ingest_latest_sec_filing(db, ticker))
            except Exception as exc:  # keep repairing other tickers
                logger.exception("SEC ingestion failed for %s", ticker)
                result["sec_ingestion"].append(
                    {"status": "FAILED", "ticker": ticker, "message": str(exc)}
                )
    if apply and index:
        result["indexing"] = index_eligible_documents(db)
    from backend.app.services.rag_service import RAGService

    result["rag_status"] = RAGService.get_rag_status(db)
    return result
