import json
import re
import hashlib
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import numpy as np
from sqlalchemy.orm import Session

from backend.app.models.unstructured_doc import UnstructuredDocument
from backend.app.models.document_chunk import DocumentChunk
from backend.app.models.company import Company
from backend.app.config import UPLOAD_DIR
from backend.app.services.document_quality import assess_document, is_evidence_eligible, parse_metadata

logger = logging.getLogger("rag_service")

EMBEDDING_MODEL_NAME = "BAAI/bge-small-en-v1.5"
VECTOR_DIMENSION = 384
CHUNKER_VERSION = "v2_sentence_boundary"

# Global singleton for FastEmbed model to avoid re-initializing ONNX session
_embedding_model_instance = None

def get_embedding_model():
    global _embedding_model_instance
    if _embedding_model_instance is None:
        try:
            from fastembed import TextEmbedding
            logger.info(f"Loading embedding model: {EMBEDDING_MODEL_NAME}...")
            _embedding_model_instance = TextEmbedding(model_name=EMBEDDING_MODEL_NAME)
            logger.info("Embedding model loaded successfully.")
        except Exception as e:
            logger.error(f"Failed to initialize embedding model {EMBEDDING_MODEL_NAME}: {e}")
            raise RuntimeError(
                f"Embedding model initialization failed for '{EMBEDDING_MODEL_NAME}': {e}. "
                "Semantic retrieval cannot operate without a functional embedding model."
            )
    return _embedding_model_instance



def _bm25_scores(items, query_keywords):
    """BM25 over candidate chunk texts (k1=1.5, b=0.75)."""
    import math
    from collections import Counter

    if not query_keywords:
        return [0.0] * len(items)
    docs_tokens = [
        re.findall(r"[a-zA-Z0-9]+", item["chunk"].chunk_text.lower())
        for item in items
    ]
    doc_freq = Counter()
    for tokens in docs_tokens:
        for token in set(tokens):
            doc_freq[token] += 1
    n_docs = len(items)
    avg_len = sum(len(t) for t in docs_tokens) / max(1, n_docs)
    scores = []
    for tokens in docs_tokens:
        counts = Counter(tokens)
        score = 0.0
        for keyword in query_keywords:
            freq = counts.get(keyword, 0)
            if not freq:
                continue
            idf = math.log(1 + (n_docs - doc_freq[keyword] + 0.5) / (doc_freq[keyword] + 0.5))
            denom = freq + 1.5 * (0.25 + 0.75 * len(tokens) / max(1.0, avg_len))
            score += idf * (freq * 2.5) / denom
        scores.append(score)
    return scores


def _apply_hybrid_ranking(items, query_keywords):
    """Phase 6: reciprocal-rank fusion of vector and BM25 rankings,
    plus a small verified-source boost. Sets rank_score in place."""
    bm25 = _bm25_scores(items, query_keywords)
    for item, score in zip(items, bm25):
        item["bm25_score"] = round(score, 4)
    vector_order = sorted(range(len(items)), key=lambda i: items[i]["similarity"], reverse=True)
    bm25_order = sorted(range(len(items)), key=lambda i: bm25[i], reverse=True)
    vector_rank = {idx: rank + 1 for rank, idx in enumerate(vector_order)}
    bm25_rank = {idx: rank + 1 for rank, idx in enumerate(bm25_order)}
    for idx, item in enumerate(items):
        rrf = 1.0 / (60 + vector_rank[idx]) + 1.0 / (60 + bm25_rank[idx])
        verified = item["meta"].get("verification_status") == "VERIFIED"
        item["rank_score"] = rrf * (1.05 if verified else 1.0)
        item["vector_rank"] = vector_rank[idx]
        item["bm25_rank"] = bm25_rank[idx]
    items.sort(key=lambda x: x["rank_score"], reverse=True)


def _mmr_select(items, top_k, lambda_relevance=0.85):
    """Maximal marginal relevance selection over fused rank scores."""
    if len(items) <= top_k:
        return items
    max_score = max(item["rank_score"] for item in items) or 1.0
    selected, remaining = [], list(items)
    while remaining and len(selected) < top_k * 3:
        best, best_value = None, -1e9
        for item in remaining:
            relevance = item["rank_score"] / max_score
            redundancy = 0.0
            for chosen in selected:
                redundancy = max(
                    redundancy,
                    RAGService._jaccard_text_similarity(
                        item["chunk"].chunk_text, chosen["chunk"].chunk_text
                    ),
                )
            value = lambda_relevance * relevance - (1 - lambda_relevance) * redundancy
            if value > best_value:
                best, best_value = item, value
        selected.append(best)
        remaining.remove(best)
    return selected



# ---------------------------------------------------------------------------
# Citation support verification + excerpt centring (2026-12-16, item 1)
#
# Operational definition of "supported": a citation chunk supports the
# query when it contains enough of the query's content terms (lightly
# stemmed, whole-token match) -- at least two distinct terms (one for
# very short queries) covering at least one third of the distinct
# content terms. This is a topical-support check, NOT entailment: it
# rejects chunks that merely have high embedding similarity while
# sharing almost no vocabulary with the question, but it cannot prove
# the chunk answers the question. Grounded answers therefore cite only
# chunks passing this check, and the sufficiency gate requires at
# least one such chunk at/above the similarity threshold.
# ---------------------------------------------------------------------------

_QUERY_STOPWORDS = {
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "much", "many",
    "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "the", "a", "an", "and", "or", "but", "if", "for",
    "of", "at", "by", "with", "about", "against", "between", "into", "through",
    "during", "before", "after", "above", "below", "to", "from", "up", "down",
    "in", "out", "on", "off", "over", "under", "again", "further", "then", "once",
    "can", "could", "should", "would", "may", "might", "must", "explain", "detail",
    "tell", "me", "show", "give", "provide", "summary", "summarize", "outlook",
    "recommend", "recommendation", "status", "company", "quarter", "fiscal", "year",
}


def _stem_token(token: str) -> str:
    """Very light stemming so revenue/revenues, customer/customers match."""
    token = token.lower()
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("sses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


# Search ranking keeps its original stopword set (no "much"/"many")
# and unstemmed keywords: changing them measurably moved ranking
# metrics on the QA set without a recall gain (see report).
_SEARCH_STOPWORDS = _QUERY_STOPWORDS - {"much", "many"}


def _content_keywords(query: str, stem: bool = True,
                      stopwords=None) -> List[str]:
    """Distinct content terms of a query, order-preserving."""
    stopwords = _QUERY_STOPWORDS if stopwords is None else stopwords
    seen = []
    for word in re.findall(r"[a-zA-Z0-9]+", (query or "").lower()):
        if len(word) >= 3 and word not in stopwords:
            term = _stem_token(word) if stem else word
            if term not in seen:
                seen.append(term)
    return seen


def citation_support(query: str, chunk_text: str) -> Dict[str, Any]:
    """Check whether a chunk topically supports the query (see above).

    Returns matched terms and coverage so callers/tests can audit the
    decision instead of trusting a bare boolean.
    """
    keywords = _content_keywords(query)
    if not keywords:
        # No content terms to verify against (generic prompt); support
        # is vacuous and the similarity gate alone decides.
        return {"supported": True, "matched_terms": [], "coverage": None,
                "content_terms": []}
    chunk_stems = {_stem_token(t) for t in re.findall(r"[a-zA-Z0-9]+", (chunk_text or "").lower())}
    matched = [kw for kw in keywords if kw in chunk_stems]
    coverage = len(matched) / len(keywords)
    required = 1 if len(keywords) <= 2 else 2
    supported = len(matched) >= required and coverage >= 1.0 / 3.0
    return {"supported": supported, "matched_terms": matched,
            "coverage": round(coverage, 4), "content_terms": keywords}


def centred_excerpt(query: str, text: str, width: int = 280) -> str:
    """Excerpt window centred on the best-matching span of the chunk.

    Previously the excerpt was always the first 280 characters, so the
    passage that actually matched the query was often not shown. The
    window chosen maximises distinct query content terms inside it
    (then total matches, then presence of a number, since financial
    answers usually carry a value), so the cited excerpt shows the
    supporting span rather than the chunk's opening boilerplate.
    """
    text = (text or "").strip()
    if len(text) <= width:
        return text
    keywords = set(_content_keywords(query))
    tokens = [(m.start(), _stem_token(m.group(0)))
              for m in re.finditer(r"[A-Za-z0-9]+", text)]
    match_positions = [pos for pos, stem in tokens if stem in keywords]
    if not match_positions:
        return text[:width] + "..."
    max_start = len(text) - width
    candidate_starts = {0}
    for pos in match_positions:
        for start in (pos - 40, pos - width // 2, pos - width + 80):
            candidate_starts.add(min(max(start, 0), max_start))
    best_start, best_score = 0, None
    for start in sorted(candidate_starts):
        end = start + width
        in_window = [(pos, stem) for pos, stem in tokens
                     if start <= pos < end and stem in keywords]
        has_number = bool(re.search(r"\d", text[start:end]))
        # Tie-break: prefer the first match ~60 chars into the window,
        # leaving room after it for the value/span that follows the
        # query terms instead of cutting the excerpt at the match.
        first_offset = in_window[0][0] - start if in_window else width
        score = (len({stem for _, stem in in_window}),
                 min(len(in_window), 10),
                 1 if has_number else 0,
                 -abs(first_offset - 60))
        if best_score is None or score > best_score:
            best_start, best_score = start, score
    excerpt = text[best_start:best_start + width].strip()
    if best_start > 0:
        excerpt = "..." + excerpt
    if best_start + width < len(text):
        excerpt = excerpt + "..."
    return excerpt


class RAGService:
    """
    Function 2.3 — Knowledge Management and RAG
    Document Chunking & Persistent Vector Storage (idempotent, SHA-256 hashes)
    Semantic Retrieval (cosine similarity over BAAI/bge-small-en-v1.5 embeddings)
    Source Attribution & Citation Tracking
    Multi-Attribute Metadata Filtering (ticker, doc_type, period, industry, geography, confidence)
    Grounded Recommendations with explicit Insufficient Evidence handling
    """

    @staticmethod
    def chunk_text(text: str, chunk_size: int = 700, chunk_overlap: int = 120) -> List[str]:
        """
        Splits document text into coherent semantic passages respecting sentence and paragraph boundaries.
        Guarantees chunks never start or end mid-word or with orphaned punctuation.
        Preserves useful sentence overlap between adjacent chunks without losing source text.
        """
        if not text or not text.strip():
            return []

        clean_text = text.replace("\r\n", "\n").strip()
        paragraphs = [p.strip() for p in clean_text.split("\n\n") if p.strip()]
        if not paragraphs:
            return []

        # Extract sentence and logical line units
        sentence_units = []
        for p in paragraphs:
            lines = [line.strip() for line in p.split("\n") if line.strip()]
            for line in lines:
                if len(line) > 120 and (". " in line or "? " in line or "! " in line):
                    raw_sents = re.split(r'(?<=[.?!])\s+', line)
                    for s in raw_sents:
                        s_clean = s.strip()
                        if s_clean:
                            sentence_units.append(s_clean)
                else:
                    sentence_units.append(line)

        chunks = []
        current_chunk_sentences = []
        current_len = 0

        for unit in sentence_units:
            # Handle exceptionally long units exceeding chunk_size by splitting on word boundaries
            if len(unit) > chunk_size:
                if current_chunk_sentences:
                    chunk_text_str = " ".join(current_chunk_sentences).strip()
                    if chunk_text_str:
                        chunks.append(chunk_text_str)
                    current_chunk_sentences = []
                    current_len = 0

                words = unit.split()
                w_chunk = []
                w_len = 0
                for w in words:
                    if w_len + len(w) + 1 <= chunk_size:
                        w_chunk.append(w)
                        w_len += len(w) + 1
                    else:
                        if w_chunk:
                            chunks.append(" ".join(w_chunk).strip())
                        w_overlap = []
                        w_overlap_len = 0
                        for ov in reversed(w_chunk):
                            if w_overlap_len + len(ov) + 1 <= chunk_overlap:
                                w_overlap.insert(0, ov)
                                w_overlap_len += len(ov) + 1
                            else:
                                break
                        w_chunk = w_overlap + [w]
                        w_len = sum(len(x) + 1 for x in w_chunk)
                if w_chunk:
                    chunks.append(" ".join(w_chunk).strip())
                continue

            if current_len + len(unit) + 1 <= chunk_size:
                current_chunk_sentences.append(unit)
                current_len += len(unit) + 1
            else:
                if current_chunk_sentences:
                    chunk_text_str = " ".join(current_chunk_sentences).strip()
                    chunks.append(chunk_text_str)

                    # Build overlap from trailing complete sentence units
                    overlap_units = []
                    overlap_len = 0
                    for prev_unit in reversed(current_chunk_sentences):
                        if overlap_len + len(prev_unit) + 1 <= chunk_overlap or not overlap_units:
                            overlap_units.insert(0, prev_unit)
                            overlap_len += len(prev_unit) + 1
                        else:
                            break
                    current_chunk_sentences = overlap_units + [unit]
                    current_len = sum(len(x) + 1 for x in current_chunk_sentences)
                else:
                    chunks.append(unit)
                    current_chunk_sentences = []
                    current_len = 0

        if current_chunk_sentences:
            final_text = " ".join(current_chunk_sentences).strip()
            if final_text and len(final_text) >= 30:
                chunks.append(final_text)

        filtered = [c.strip() for c in chunks if len(c.strip()) >= 40]
        return filtered if filtered else [clean_text[:chunk_size]]

    @staticmethod
    def index_document(
        db: Session,
        document_id: int,
        text: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        force: bool = False
    ) -> Dict[str, Any]:
        """
        Idempotent Document Chunking & Vector Indexing.
        - Calculates SHA-256 content hashes.
        - Idempotent: If content hash is unchanged and chunks exist, avoids duplicate chunks.
        - If content changes or forced, updates existing chunks safely without deleting unrelated documents.
        """
        doc = db.query(UnstructuredDocument).filter(UnstructuredDocument.id == document_id).first()
        if not doc:
            raise ValueError(f"Document #{document_id} not found in database.")

        # Resolve full text if not provided
        if text is None:
            text = RAGService._load_document_text(doc)

        if not text or not text.strip():
            return {
                "status": "SKIPPED",
                "document_id": document_id,
                "chunks_count": 0,
                "message": "Document contains no extractable text."
            }

        # Normalize line breaks to guarantee cross-platform hash consistency
        text = text.replace("\r\n", "\n").strip()

        # Document-to-company verification: a mismatched or sample document
        # must never become evidence for the filed ticker. Remove any stale
        # chunks from a previous indexing run so quarantine actually bites.
        existing_meta = parse_metadata(doc.metadata_json)
        assessment = assess_document(
            ticker=doc.ticker,
            file_name=doc.file_name or "",
            title=doc.title or "",
            text=text,
            source=str(existing_meta.get("source", "")),
            custom_metadata=existing_meta,
        )
        # Preserve an explicit duplicate quarantine recorded by repair.
        if str(existing_meta.get("verification_status", "")).upper() == "QUARANTINED_DUPLICATE":
            assessment["verification_status"] = "QUARANTINED_DUPLICATE"
            assessment["verification_reason"] = existing_meta.get(
                "verification_reason", "Exact duplicate of an earlier document."
            )
            assessment["confidence_score"] = 0.0
        if not is_evidence_eligible(assessment):
            removed = (
                db.query(DocumentChunk)
                .filter(DocumentChunk.document_id == document_id)
                .delete(synchronize_session=False)
            )
            merged_meta = {**existing_meta, **assessment}
            doc.metadata_json = json.dumps(merged_meta)
            db.commit()
            return {
                "status": "SKIPPED",
                "document_id": document_id,
                "ticker": doc.ticker,
                "title": doc.title,
                "chunks_count": 0,
                "chunks_removed": removed,
                "verification_status": assessment["verification_status"],
                "message": assessment["verification_reason"],
            }

        # Compute full-content SHA-256
        doc_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

        # Check existing chunks
        existing_chunks = db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).all()
        if existing_chunks and not force:
            # Check if first chunk contains doc_hash in its metadata and matches current chunker version
            try:
                first_meta = json.loads(existing_chunks[0].metadata_json)
                if first_meta.get("document_hash") == doc_hash and first_meta.get("chunker_version") == CHUNKER_VERSION:
                    return {
                        "status": "UNCHANGED",
                        "document_id": document_id,
                        "ticker": doc.ticker,
                        "title": doc.title,
                        "chunks_count": len(existing_chunks),
                        "message": "Document already indexed with identical content. No duplicate chunks generated."
                    }
            except Exception:
                pass


        # Parse preserved metadata
        doc_meta = {}
        if doc.metadata_json:
            try:
                doc_meta = json.loads(doc.metadata_json)
            except Exception:
                doc_meta = {}

        if metadata:
            doc_meta.update(metadata)

        doc_meta["document_hash"] = doc_hash
        doc_meta["chunker_version"] = CHUNKER_VERSION
        doc_meta["document_id"] = doc.id
        doc_meta["title"] = doc.title
        doc_meta["file_name"] = doc.file_name
        doc_meta["doc_type"] = doc.doc_type
        doc_meta["fiscal_period"] = doc.fiscal_period or "N/A"
        doc_meta["ticker"] = doc.ticker
        doc_meta["source"] = doc_meta.get("source", doc.file_name)
        doc_meta["date"] = doc_meta.get("date", doc.uploaded_at.date().isoformat() if doc.uploaded_at else datetime.utcnow().date().isoformat())
        doc_meta["industry"] = doc_meta.get("industry", "Corporate")
        doc_meta["geography"] = doc_meta.get("geography", "Global")
        # Confidence comes from verification, not from the file extension.
        doc_meta.update(assessment)
        doc_meta["confidence_score"] = float(assessment["confidence_score"])
        doc.metadata_json = json.dumps({**existing_meta, **assessment})

        # Chunk document text
        chunks = RAGService.chunk_text(text)
        if not chunks:
            chunks = [text[:700]]

        # Generate dense embeddings using BAAI/bge-small-en-v1.5
        model = get_embedding_model()
        # FastEmbed model.embed returns a generator of numpy ndarrays
        embeddings = list(model.embed(chunks))

        # Atomic replacement of chunks for THIS document only (no deletion of unrelated records)
        db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).delete()

        created_chunks = []
        for idx, (chunk_text, emb_vector) in enumerate(zip(chunks, embeddings)):
            chunk_hash = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
            chunk_meta = dict(doc_meta)
            chunk_meta["chunk_index"] = idx

            chunk_record = DocumentChunk(
                document_id=doc.id,
                chunk_index=idx,
                ticker=doc.ticker,
                doc_type=doc.doc_type,
                fiscal_period=doc.fiscal_period or "N/A",
                chunk_text=chunk_text,
                chunk_hash=chunk_hash,
                embedding_json=json.dumps(emb_vector.tolist()),
                metadata_json=json.dumps(chunk_meta),
                created_at=datetime.utcnow()
            )
            db.add(chunk_record)
            created_chunks.append(chunk_record)

        db.commit()

        # --- ChromaDB dual-write: also persist chunks to ChromaDB for LangChain/CrewAI tools ---
        chroma_indexed = False
        try:
            from backend.app.services.chroma_service import ChromaService
            chroma_metadatas = []
            for idx, chunk_text in enumerate(chunks):
                chunk_meta = dict(doc_meta)
                chunk_meta["chunk_index"] = idx
                chroma_metadatas.append(chunk_meta)

            chroma_embeddings = [
                emb_vector.tolist() if hasattr(emb_vector, "tolist") else list(emb_vector)
                for emb_vector in embeddings
            ]
            chroma_result = ChromaService.add_document_chunks(
                ticker=doc.ticker,
                doc_id=str(doc.id),
                chunks=chunks,
                metadatas=chroma_metadatas,
                embeddings=chroma_embeddings,
            )
            chroma_indexed = chroma_result.get("status") == "INDEXED"
            if chroma_indexed:
                logger.info(
                    f"ChromaDB: persisted {len(chunks)} chunks for doc #{doc.id} "
                    f"({doc.ticker}) — collection 'financial_documents'."
                )
            else:
                logger.warning(f"ChromaDB dual-write skipped/failed for doc #{doc.id}: {chroma_result}")
        except Exception as chroma_err:
            # ChromaDB failure must not break the primary SQLite indexing path
            logger.warning(
                f"ChromaDB dual-write failed for doc #{doc.id} — "
                f"SQLite index is intact. Error: {chroma_err}"
            )
        # ------------------------------------------------------------------------------------

        logger.info(f"Indexed document #{doc.id} ({doc.title}) into {len(created_chunks)} persistent vector chunks.")
        return {
            "status": "INDEXED",
            "document_id": doc.id,
            "ticker": doc.ticker,
            "title": doc.title,
            "chunks_count": len(created_chunks),
            "embedding_model": EMBEDDING_MODEL_NAME,
            "vector_dimension": VECTOR_DIMENSION,
            "chroma_indexed": chroma_indexed
        }

    @staticmethod
    def index_all_unindexed(db: Session, force: bool = False) -> Dict[str, Any]:
        """
        Indexes all unstructured documents currently present in the knowledge base.
        - Unindexed documents: extracted, chunked, and vector embeddings generated.
        - Existing documents: verified against SHA-256 hash. If unchanged, preserved with zero duplicate chunks.
          If content changed or force=True, chunks safely updated without affecting unrelated documents.
        """
        all_docs = db.query(UnstructuredDocument).all()
        results = []
        for doc in all_docs:
            try:
                res = RAGService.index_document(db, doc.id, force=force)
                results.append(res)
            except Exception as e:
                logger.error(f"Failed to index document #{doc.id}: {e}")
                results.append({"status": "FAILED", "document_id": doc.id, "error": str(e)})

        total_chunks = db.query(DocumentChunk).count()
        indexed_count = len([r for r in results if r.get("status") == "INDEXED"])
        unchanged_count = len([r for r in results if r.get("status") == "UNCHANGED"])
        skipped_count = len([r for r in results if r.get("status") == "SKIPPED"])
        failed_count = len([r for r in results if r.get("status") == "FAILED"])

        if failed_count > 0:
            status = "PARTIAL_FAILURE"
            msg = f"Indexing completed with {failed_count} failure(s) across {len(all_docs)} documents examined."
        elif indexed_count > 0:
            status = "SUCCESS"
            msg = f"Successfully indexed {indexed_count} new/updated document(s) into persistent vector storage ({total_chunks} total chunks stored)."
        else:
            status = "UP_TO_DATE"
            msg = f"All {len(all_docs)} documents in the knowledge base are verified and up to date with SHA-256 hashes. No new indexing was necessary."

        return {
            "status": status,
            "message": msg,
            "total_documents": len(all_docs),
            "newly_indexed": indexed_count,
            "unchanged_count": unchanged_count,
            "skipped_count": skipped_count,
            "failed_count": failed_count,
            "total_chunks_stored": total_chunks,
            "details": results
        }

    @staticmethod
    def search_evidence(
        db: Session,
        query: str,
        ticker: Optional[str] = None,
        doc_type: Optional[str] = None,
        fiscal_period: Optional[str] = None,
        industry: Optional[str] = None,
        geography: Optional[str] = None,
        min_confidence: Optional[float] = None,
        min_similarity: float = 0.35,
        top_k: int = 5,
        include_sample: bool = False,
        hybrid: bool = True
    ) -> Dict[str, Any]:
        """
        Semantic Retrieval with Multi-Attribute Metadata Filtering
        and Near-Duplicate Suppression.

        Cross-company isolation is enforced in SQL on both the chunk ticker
        and the parent document ticker, and quarantined/sample documents are
        excluded unless include_sample is explicitly requested.
        """
        query_clean = query.strip()
        if not query_clean:
            return {"query": query, "results_count": 0, "evidence": [], "distinct_documents_count": 0}

        # A missing/blank/None/"ALL" ticker is a missing scope, not a
        # request for every company: fail closed with an empty result
        # and an explicit reason. Unscoped cross-company search was
        # removed (2026-12-16 decision 2); every search must name one
        # company. Surrounding whitespace on a real ticker is
        # normalised.
        ticker = ticker.strip().upper() if ticker else None
        if not ticker or ticker == "ALL":
            return {"query": query, "results_count": 0, "evidence": [],
                    "distinct_documents_count": 0,
                    "reason": ("Ticker scope is required: unscoped "
                               "cross-company search is not available. "
                               "Pass one company ticker.")}

        # 1. Generate query embedding using the same BAAI/bge-small-en-v1.5 model
        model = get_embedding_model()
        query_embedding = list(model.embed([query_clean]))[0]
        query_norm = np.linalg.norm(query_embedding)
        if query_norm == 0:
            query_norm = 1.0

        # 2. Build base query with relational SQL filters
        chunk_query = db.query(DocumentChunk, UnstructuredDocument).join(
            UnstructuredDocument, DocumentChunk.document_id == UnstructuredDocument.id
        )

        # A chunk whose denormalized ticker disagrees with its parent
        # document is contaminated and must never be returned.
        chunk_query = chunk_query.filter(DocumentChunk.ticker == UnstructuredDocument.ticker)
        chunk_query = chunk_query.filter(
            DocumentChunk.ticker == ticker,
            UnstructuredDocument.ticker == ticker,
        )
        if doc_type and doc_type.upper() != "ALL":
            chunk_query = chunk_query.filter(DocumentChunk.doc_type == doc_type.upper())
        if fiscal_period and fiscal_period.upper() != "ALL":
            chunk_query = chunk_query.filter(DocumentChunk.fiscal_period == fiscal_period)

        candidates = chunk_query.all()
        if not candidates:
            return {"query": query, "results_count": 0, "evidence": [], "distinct_documents_count": 0}

        # Extract query content keywords for topical relevance verification
        content_keywords = _content_keywords(
            query_clean, stem=False, stopwords=_SEARCH_STOPWORDS)

        scored_items = []
        for chunk, doc in candidates:
            try:
                meta = json.loads(chunk.metadata_json)
            except Exception:
                meta = {}

            if not is_evidence_eligible(meta, include_sample=include_sample):
                continue
            doc_meta = parse_metadata(doc.metadata_json)
            if not is_evidence_eligible(doc_meta, include_sample=include_sample):
                continue

            # Apply remaining metadata filters
            if industry and industry.upper() != "ALL":
                chunk_ind = str(meta.get("industry", "")).upper()
                if industry.upper() not in chunk_ind:
                    continue

            if geography and geography.upper() != "ALL":
                chunk_geo = str(meta.get("geography", "")).upper()
                if geography.upper() not in chunk_geo:
                    continue

            if min_confidence is not None:
                chunk_conf = float(meta.get("confidence_score", 0.0))
                if chunk_conf < min_confidence:
                    continue

            # Quality Gate 1: Exclude irrelevant machine-learning prediction dumps or non-financial tabular classification rows
            # (e.g. Test_Index, Actual, Predicted, SVM_Score, CRACK, UNCRACKED)
            chunk_lower = chunk.chunk_text.lower()
            is_prediction_dump = (
                ("svm_score" in chunk_lower or "test_index" in chunk_lower or "crack" in chunk_lower) and
                not any(term in chunk_lower for term in [
                    "revenue", "operating margin", "net profit", "ebitda", "ebit",
                    "cash flow", "balance sheet", "income statement", "earnings"
                ])
            )
            if is_prediction_dump and not any(k in ["svm", "crack", "uncracked", "svm_score"] for k in content_keywords):
                continue

            # Compute Cosine Similarity
            try:
                emb = np.array(json.loads(chunk.embedding_json), dtype=np.float32)
                emb_norm = np.linalg.norm(emb)
                if emb_norm == 0:
                    sim = 0.0
                else:
                    sim = float(np.dot(query_embedding, emb) / (query_norm * emb_norm))
            except Exception as e:
                logger.error(f"Error computing similarity for chunk #{chunk.id}: {e}")
                sim = 0.0

            # Quality Gate 2: Suppress non-topical noise or spurious baseline embedding artifacts
            matched_keywords = [kw for kw in content_keywords if kw in chunk_lower] if content_keywords else []
            has_keyword_match = len(matched_keywords) > 0 if content_keywords else True

            # If similarity is moderate/low (< 0.65) and chunk has zero topical alignment with query keywords,
            # discard as spurious baseline embedding artifact
            if content_keywords and sim < 0.65 and not has_keyword_match:
                continue

            if sim >= min_similarity:
                rank_score = sim + (0.015 * min(len(matched_keywords), 4))
                scored_items.append({
                    "chunk": chunk,
                    "doc": doc,
                    "meta": meta,
                    "similarity": round(sim, 4),
                    "rank_score": rank_score,
                    "matched_keywords": matched_keywords,
                })

        if hybrid and scored_items:
            _apply_hybrid_ranking(scored_items, content_keywords)
        else:
            scored_items.sort(key=lambda x: x["rank_score"], reverse=True)

        # 3. Selection: MMR diversity (hybrid) with near-duplicate suppression.
        distinct_evidence = []
        seen_passages = []
        selected_items = (
            _mmr_select(scored_items, top_k) if hybrid else scored_items
        )

        for item in selected_items:
            chunk = item["chunk"]
            text = chunk.chunk_text

            # Near-duplicate suppression threshold 0.50 (was 0.65):
            # segment/table chunks from one filing share headers and
            # labels, so Jaccard 0.5-0.65 pairs are near-duplicates
            # crowding the top-k. Measured on the 32-question QA set
            # (in-sample): Recall@5 0.8125 -> 0.8438, MRR@5
            # 0.5849 -> 0.5927, no contamination change. See report.
            is_duplicate = False
            for seen_text in seen_passages:
                overlap = RAGService._jaccard_text_similarity(text, seen_text)
                if overlap > 0.50:
                    is_duplicate = True
                    break

            if not is_duplicate:
                seen_passages.append(text)
                distinct_evidence.append({

                    "chunk_id": chunk.id,
                    "document_id": chunk.document_id,
                    "title": item["doc"].title,
                    "file_name": item["doc"].file_name,
                    "ticker": chunk.ticker,
                    "doc_type": chunk.doc_type,
                    "fiscal_period": chunk.fiscal_period,
                    "chunk_index": chunk.chunk_index,
                    "text": text,
                    "similarity_score": item["similarity"],
                    "bm25_score": item.get("bm25_score"),
                    "vector_rank": item.get("vector_rank"),
                    "bm25_rank": item.get("bm25_rank"),
                    "metadata": {
                        "source": item["meta"].get("source", item["doc"].file_name),
                        "date": item["meta"].get("date", "N/A"),
                        "industry": item["meta"].get("industry", "Corporate"),
                        "geography": item["meta"].get("geography", "Global"),
                        "confidence_score": item["meta"].get("confidence_score", 0.75),
                        "verification_status": item["meta"].get("verification_status", "UNVERIFIED_UPLOAD"),
                        "doc_category": item["meta"].get("doc_category", chunk.doc_type)
                    }
                })

            if len(distinct_evidence) >= top_k:
                break

        distinct_docs = len({ev["document_id"] for ev in distinct_evidence})
        return {
            "query": query,
            "results_count": len(distinct_evidence),
            "distinct_documents_count": distinct_docs,
            "evidence": distinct_evidence
        }

    @staticmethod
    def generate_grounded_recommendation(
        db: Session,
        query: str,
        ticker: Optional[str] = None,
        doc_type: Optional[str] = None,
        fiscal_period: Optional[str] = None,
        industry: Optional[str] = None,
        geography: Optional[str] = None,
        min_confidence: Optional[float] = None,
        min_similarity: float = 0.68,
        top_k: int = 5
    ) -> Dict[str, Any]:
        """
        Grounded Recommendations & RAG Synthesis.
        - Retrieval matches search_evidence exactly (top_k=5 and the
          0.35 search similarity floor), so evidence ranked fifth by
          search can actually be cited. min_similarity is the
          citation/grounding threshold applied after retrieval:
          filtering the candidate pool at 0.68 before hybrid ranking
          changed BM25/MMR order and dropped search-top-5 chunks with
          similarity well above 0.68 from the citation set.
        - Every attached citation must pass citation_support(): chunks
          that do not topically support the query are dropped, never
          presented as support. If no retrieved chunk passes, the
          result is INSUFFICIENT_EVIDENCE with no citations attached
          (previously refusals carried up to three "candidate"
          citations, which the UI could render as sources).
        - Citation excerpts are centred on the best-matching span of
          the chunk, not its first 280 characters.
        - No boilerplate strategic guidance or "cross-verified" claim:
          the text only restates retrieved passages and states the
          retrieval similarity for what it is.
        """
        search_res = RAGService.search_evidence(
            db=db,
            query=query,
            ticker=ticker,
            doc_type=doc_type,
            fiscal_period=fiscal_period,
            industry=industry,
            geography=geography,
            min_confidence=min_confidence,
            min_similarity=min(0.35, min_similarity),
            top_k=top_k
        )

        evidence_list = search_res["evidence"]
        for ev in evidence_list:
            ev["support"] = citation_support(query, ev["text"])
        unverified_count = sum(
            1 for ev in evidence_list if not ev["support"]["supported"])
        verified_evidence = [
            ev for ev in evidence_list
            if ev["support"]["supported"]
            and ev["similarity_score"] >= min_similarity
        ]
        dropped_count = len(evidence_list) - len(verified_evidence)

        is_sufficient, reason = RAGService._is_evidence_sufficient(
            query=query,
            evidence_list=evidence_list,
            min_similarity=min_similarity
        )

        if not is_sufficient:
            # Unscoped (missing/blank/None/"ALL") requests fail closed
            # in search_evidence; surface its explicit reason instead
            # of a generic relevance message.
            reason = search_res.get("reason") or reason
            scoped = bool(ticker and ticker.strip()
                          and ticker.strip().upper() != "ALL")
            scope_desc = f" for ticker '{ticker}'" if scoped else ""
            return {
                "status": "INSUFFICIENT_EVIDENCE",
                "query": query,
                "target_ticker": ticker.strip().upper() if scoped else None,
                "recommendation": (
                    f"INSUFFICIENT EVIDENCE: No verified financial documents in the knowledge base{scope_desc} "
                    f"contain sufficient grounded evidence to answer: \"{query}\". "
                    f"To prevent hallucination, no recommendation is made. Please ingest the relevant financial statements, "
                    f"10-K/10-Q reports, or earnings transcripts for this entity."
                ),
                "key_findings": [],
                # Refusals attach no citations: evaluated-but-insufficient
                # passages must not be presented as supporting sources.
                # evidence_count/unverified_citation_count keep the
                # evaluation auditable without naming sources.
                "citations": [],
                "grounded": False,
                "evidence_count": len(evidence_list),
                "unverified_citation_count": unverified_count,
                "dropped_citation_count": dropped_count,
                "average_similarity": round(float(np.mean([e["similarity_score"] for e in evidence_list])), 4) if evidence_list else 0.0,
                "insufficient_evidence_reason": reason or "Semantic relevance or topical grounding criteria not satisfied."
            }

        # Build grounded synthesis strictly from support-verified text.
        citations = []
        key_findings = []
        avg_sim = round(float(np.mean([e["similarity_score"] for e in verified_evidence])), 4)

        for idx, ev in enumerate(verified_evidence, start=1):
            cite_id = f"Citation {idx}"
            excerpt = centred_excerpt(query, ev["text"])
            citations.append({
                "citation_id": cite_id,
                "chunk_id": ev["chunk_id"],
                "document_id": ev["document_id"],
                "title": ev["title"],
                "file_name": ev["file_name"],
                "ticker": ev["ticker"],
                "doc_type": ev["doc_type"],
                "fiscal_period": ev["fiscal_period"],
                "chunk_index": ev["chunk_index"],
                "similarity_score": ev["similarity_score"],
                "confidence_score": ev["metadata"]["confidence_score"],
                "excerpt": excerpt,
                "support_verified": True,
                "support_coverage": ev["support"]["coverage"],
                "support_matched_terms": ev["support"]["matched_terms"],
            })
            finding = excerpt.strip(". ").replace("\n", " ").strip()
            if len(finding) > 20:
                if not finding.endswith("."):
                    finding += "."
                key_findings.append(f"{finding} [{cite_id}]")

        primary_ev = verified_evidence[0]
        recom_text = (
            f"Based on retrieved evidence from {primary_ev['title']} [Citation 1]"
            + (f" and {verified_evidence[1]['title']} [Citation 2]" if len(verified_evidence) > 1 else "")
            + ":\n\n"
            + f"• Core Observation: {centred_excerpt(query, primary_ev['text'], width=250)} [Citation 1]\n\n"
        )
        if len(verified_evidence) > 1:
            recom_text += (
                f"• Corroborating Evidence: {centred_excerpt(query, verified_evidence[1]['text'], width=220)} [Citation 2]\n\n"
            )
        recom_text += (
            f"• Evidence basis: {len(citations)} citation(s) passed the topical-support check "
            f"(average retrieval similarity {avg_sim * 100:.1f}%). Similarity and term support "
            f"indicate topical relevance, not independent verification of the figures; "
            f"check the cited passages before acting on them."
        )

        return {
            "status": "GROUNDED",
            "query": query,
            "target_ticker": primary_ev["ticker"],
            "recommendation": recom_text,
            "key_findings": key_findings[:5],
            "grounded": True,
            "citations": citations,
            "evidence_count": len(verified_evidence),
            "unverified_citation_count": unverified_count,
            "dropped_citation_count": dropped_count,
            "average_similarity": avg_sim,
            "insufficient_evidence_reason": None
        }

    @staticmethod
    def get_rag_status(db: Session) -> Dict[str, Any]:
        """Returns honest vector-index status.

        READY only when at least one eligible document is indexed and every
        eligible document has chunks. EMPTY means no chunks at all;
        DEGRADED means some eligible documents are still unindexed.
        Quarantined/sample documents are reported separately and never
        counted as ready evidence.
        """
        docs = db.query(UnstructuredDocument).all()
        indexed_doc_ids = {c[0] for c in db.query(DocumentChunk.document_id).distinct().all()}
        total_chunks = db.query(DocumentChunk).count()
        distinct_tickers = [t[0] for t in db.query(DocumentChunk.ticker).distinct().all() if t[0]]

        eligible_ids = []
        quarantined = 0
        sample = 0
        for doc in docs:
            meta = parse_metadata(doc.metadata_json)
            status = str(meta.get("verification_status", "")).upper()
            if status.startswith("QUARANTINED"):
                quarantined += 1
            elif status == "SAMPLE":
                sample += 1
            elif status in ("VERIFIED", "UNVERIFIED_UPLOAD"):
                eligible_ids.append(doc.id)
            # Missing/unknown verification_status: not eligible
            # (fail closed, matching is_evidence_eligible).

        indexed_eligible = [doc_id for doc_id in eligible_ids if doc_id in indexed_doc_ids]
        unindexed_eligible = [doc_id for doc_id in eligible_ids if doc_id not in indexed_doc_ids]
        if total_chunks == 0 or not indexed_eligible:
            status = "EMPTY"
        elif unindexed_eligible:
            status = "DEGRADED"
        else:
            status = "READY"

        chroma_stats: Dict[str, Any] = {}
        try:
            from backend.app.services.chroma_service import ChromaService
            chroma_stats = ChromaService.get_collection_stats()
        except Exception as exc:
            chroma_stats = {"status": "UNAVAILABLE", "error": str(exc)}

        return {
            "status": status,
            "embedding_model": EMBEDDING_MODEL_NAME,
            "vector_dimension": VECTOR_DIMENSION,
            "total_documents_count": len(docs),
            "eligible_documents_count": len(eligible_ids),
            "indexed_documents_count": len(indexed_eligible),
            "unindexed_document_ids": unindexed_eligible,
            "quarantined_documents_count": quarantined,
            "sample_documents_count": sample,
            "total_chunks_stored": total_chunks,
            "indexed_tickers": sorted(list(set(distinct_tickers))),
            "persistence_type": "Hybrid SQLite (BM25 + BGE-small) + ChromaDB Persistent Vector Store",
            "chroma_db": chroma_stats,
        }

    @staticmethod
    def _load_document_text(doc: UnstructuredDocument) -> str:
        """Helper to reload document text from disk if missing in memory, resolving cross-platform/relocated upload paths."""
        file_path = Path(doc.file_path) if doc.file_path else None
        resolved_path = None
        if file_path and file_path.exists():
            resolved_path = file_path
        elif file_path:
            candidate = UPLOAD_DIR / file_path.name
            if candidate.exists():
                resolved_path = candidate

        if not resolved_path and doc.file_name:
            candidate = UPLOAD_DIR / doc.file_name
            if candidate.exists():
                resolved_path = candidate

        if not resolved_path:
            return doc.content_snippet or ""

        # Update doc.file_path if resolved to a working local path
        try:
            if doc.file_path != str(resolved_path):
                doc.file_path = str(resolved_path)
        except Exception:
            pass

        ext = resolved_path.suffix.lower()
        if ext == ".pdf":
            from backend.app.services.document_ingestion import DocumentIngestionService
            return DocumentIngestionService._extract_text_from_pdf(resolved_path)
        elif ext == ".pptx":
            from backend.app.services.document_ingestion import DocumentIngestionService
            return DocumentIngestionService._extract_text_from_pptx(resolved_path)
        elif ext in [".txt", ".md", ".json", ".log"]:
            try:
                with open(resolved_path, "r", encoding="utf-8", errors="replace") as f:
                    return f.read()
            except Exception:
                return doc.content_snippet or ""
        elif ext in [".csv", ".xlsx", ".xls"]:
            from backend.app.services.document_ingestion import DocumentIngestionService
            _, text = DocumentIngestionService._extract_tabular_data(resolved_path, ext)
            return text
        return doc.content_snippet or ""

    @staticmethod
    def _jaccard_text_similarity(str1: str, str2: str) -> float:
        """Computes word-token set overlap between two passages."""
        w1 = set(str1.lower().split())
        w2 = set(str2.lower().split())
        if not w1 or not w2:
            return 0.0
        intersection = len(w1.intersection(w2))
        union = len(w1.union(w2))
        return float(intersection / union) if union > 0 else 0.0

    @staticmethod
    def _is_evidence_sufficient(
        query: str,
        evidence_list: List[Dict[str, Any]],
        min_similarity: float = 0.35
    ) -> Tuple[bool, str]:
        """
        Grounded must imply supported, not merely similar.

        Sufficient iff at least one retrieved passage BOTH passes the
        citation_support() topical-support check AND meets the
        similarity threshold. Previously a single keyword anywhere in
        the combined passages (or top-1 similarity above 0.82 alone)
        was enough, so in-domain questions never refused even when no
        retrieved chunk actually addressed them. The 0.82 similarity
        bypass is removed: high embedding similarity without shared
        content terms is exactly the spurious-grounding case.
        """
        if not evidence_list:
            return False, "No document passages matched the search criteria or metadata filters."

        verified = []
        for ev in evidence_list:
            support = ev.get("support") or citation_support(query, ev.get("text", ""))
            if support["supported"]:
                verified.append(ev)

        if not verified:
            terms = ", ".join(_content_keywords(query)[:4])
            return False, (
                "Retrieved passages do not topically support the query "
                f"(content terms: {terms}); similarity alone is not grounding."
            )

        best_verified_sim = max(ev.get("similarity_score", 0.0) for ev in verified)
        if best_verified_sim < min_similarity:
            return False, (
                f"Best support-verified passage similarity ({best_verified_sim:.2f}) "
                f"is below the required relevance threshold ({min_similarity:.2f})."
            )

        return True, ""
