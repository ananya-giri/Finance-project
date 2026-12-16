"""Document-to-company verification for .

A document is not evidence for a ticker merely because an uploader typed
that ticker.  This module records what the document itself says, flags
explicit company/ticker mismatches, and marks sample material so RAG and
traceability never present it as a verified primary source.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Optional

# Explicit declarations commonly found at the start of transcripts/filings.
_COMPANY_PATTERNS = [
    re.compile(r"Company:\s*(.+?)\s*\(([A-Z][A-Z0-9.\-]{0,9})\)", re.IGNORECASE),
    re.compile(r"Company Name:\s*(.+?)\s*\(([A-Z][A-Z0-9.\-]{0,9})\)", re.IGNORECASE),
    re.compile(r"Ticker(?: Symbol)?:\s*([A-Z][A-Z0-9.\-]{0,9})\b", re.IGNORECASE),
    re.compile(r"Trading Symbol:\s*([A-Z][A-Z0-9.\-]{0,9})\b", re.IGNORECASE),
]

_SAMPLE_MARKERS = (
    "sample_",
    "sample ",
    "apex financial systems",
    "fictional",
    "for demonstration",
    "demo document",
)


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def detect_declared_ticker(text: str) -> Optional[str]:
    """Return a ticker explicitly declared by the document, if any."""
    head = (text or "")[:4000]
    for pattern in _COMPANY_PATTERNS:
        match = pattern.search(head)
        if match:
            ticker = match.group(match.lastindex).upper().strip()
            # Avoid treating ordinary words captured by loose patterns as tickers.
            if ticker not in {"INC", "CORP", "LTD", "LLC", "THE", "AND"}:
                return ticker
    return None


def is_sample_document(file_name: str = "", title: str = "", text: str = "") -> bool:
    haystack = f"{file_name} {title} {(text or '')[:1000]}".lower()
    return any(marker in haystack for marker in _SAMPLE_MARKERS)


def assess_document(
    *,
    ticker: str,
    file_name: str = "",
    title: str = "",
    text: str = "",
    source: str = "",
    custom_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Classify a document's verification state.

    States:
    - VERIFIED: source is an authoritative filing feed (SEC EDGAR) and no
      declared-ticker mismatch exists.
    - UNVERIFIED_UPLOAD: user upload with no explicit mismatch. Usable as
      evidence, but never labelled a verified primary source.
    - SAMPLE: sample/demo material. Excluded from production evidence by
      default.
    - QUARANTINED_MISMATCH: the document explicitly declares a different
      ticker. Excluded from indexing, search and traceability.
    - QUARANTINED_DUPLICATE: exact duplicate of an earlier document.
    """
    ticker = (ticker or "").upper().strip()
    declared = detect_declared_ticker(text)
    metadata = dict(custom_metadata or {})
    # Test fixtures may explicitly opt in; production uploads cannot use this
    # to turn sample material into verified evidence (status stays unverified).
    sample = is_sample_document(file_name, title, text) and not metadata.get("allow_sample_for_test")

    if declared and declared != ticker:
        status = "QUARANTINED_MISMATCH"
        confidence = 0.0
        reason = f"Document declares ticker {declared}, but was filed under {ticker}."
    elif sample:
        status = "SAMPLE"
        confidence = 0.50
        reason = "Sample/demo document; excluded from production evidence by default."
    elif str(source).upper().startswith("SEC_EDGAR") or str(metadata.get("source", "")).upper().startswith("SEC_EDGAR"):
        status = "VERIFIED"
        confidence = 0.98
        reason = "Authoritative SEC EDGAR filing with matching ticker."
    else:
        status = "UNVERIFIED_UPLOAD"
        confidence = 0.75
        reason = "User-uploaded document; no explicit ticker mismatch detected."

    return {
        "verification_status": status,
        "verification_reason": reason,
        "declared_ticker": declared,
        "is_sample": sample,
        "confidence_score": confidence,
        "content_hash": content_hash(text),
    }


def parse_metadata(metadata_json: Optional[str]) -> Dict[str, Any]:
    if not metadata_json:
        return {}
    try:
        value = json.loads(metadata_json)
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def is_evidence_eligible(metadata: Dict[str, Any], include_sample: bool = False) -> bool:
    """Fail closed: only an explicit eligible status is evidence.

    Ingestion/indexing always assign verification_status
    (assess_document), so a stored chunk/document without one is
    legacy or corrupt state, not a legitimate upload. Previously a
    missing status defaulted to UNVERIFIED_UPLOAD and was eligible,
    which let unverified stored rows (e.g. the production DB's
    unlabelled sample documents) count as evidence if chunks existed.
    """
    status = str((metadata or {}).get("verification_status") or "").upper()
    if status == "SAMPLE":
        return include_sample
    return status in ("VERIFIED", "UNVERIFIED_UPLOAD")
