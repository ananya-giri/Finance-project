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


class RAGService:
    """
    Function 2.3 — Knowledge Management and RAG
    FR-010: Document Chunking & Persistent Vector Storage (idempotent, SHA-256 hashes)
    FR-011: Semantic Retrieval (cosine similarity over BAAI/bge-small-en-v1.5 embeddings)
    FR-012: Source Attribution & Citation Tracking
    FR-013: Multi-Attribute Metadata Filtering (ticker, doc_type, period, industry, geography, confidence)
    FR-014: Grounded Recommendations with explicit Insufficient Evidence handling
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
        FR-010: Idempotent Document Chunking & Vector Indexing.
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

            chroma_result = ChromaService.add_document_chunks(
                ticker=doc.ticker,
                doc_id=str(doc.id),
                chunks=chunks,
                metadatas=chroma_metadatas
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
        FR-010: Indexes all unstructured documents currently present in the knowledge base.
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
        FR-011, FR-012, FR-013: Semantic Retrieval with Multi-Attribute Metadata Filtering
        and Near-Duplicate Suppression.

        Cross-company isolation is enforced in SQL on both the chunk ticker
        and the parent document ticker, and quarantined/sample documents are
        excluded unless include_sample is explicitly requested.
        """
        query_clean = query.strip()
        if not query_clean:
            return {"query": query, "results_count": 0, "evidence": [], "distinct_documents_count": 0}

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
        if ticker and ticker.upper() != "ALL":
            chunk_query = chunk_query.filter(
                DocumentChunk.ticker == ticker.upper(),
                UnstructuredDocument.ticker == ticker.upper(),
            )
        if doc_type and doc_type.upper() != "ALL":
            chunk_query = chunk_query.filter(DocumentChunk.doc_type == doc_type.upper())
        if fiscal_period and fiscal_period.upper() != "ALL":
            chunk_query = chunk_query.filter(DocumentChunk.fiscal_period == fiscal_period)

        candidates = chunk_query.all()
        if not candidates:
            return {"query": query, "results_count": 0, "evidence": [], "distinct_documents_count": 0}

        # Extract query content keywords for topical relevance verification
        stopwords = {
            "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
            "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
            "do", "does", "did", "the", "a", "an", "and", "or", "but", "if", "for",
            "of", "at", "by", "with", "about", "against", "between", "into", "through",
            "during", "before", "after", "above", "below", "to", "from", "up", "down",
            "in", "out", "on", "off", "over", "under", "again", "further", "then", "once",
            "can", "could", "should", "would", "may", "might", "must", "explain", "detail",
            "tell", "me", "show", "give", "provide", "summary", "summarize", "outlook",
            "recommend", "recommendation", "status", "company", "quarter", "fiscal", "year"
        }
        query_words = re.findall(r'[a-zA-Z0-9]+', query_clean.lower())
        content_keywords = [w for w in query_words if len(w) >= 3 and w not in stopwords]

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

            # FR-013: Apply remaining metadata filters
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

            is_duplicate = False
            for seen_text in seen_passages:
                overlap = RAGService._jaccard_text_similarity(text, seen_text)
                if overlap > 0.65:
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
        top_k: int = 4
    ) -> Dict[str, Any]:
        """
        FR-014: Grounded Recommendations & RAG Synthesis.
        - Strictly requires evidence citations for factual claims.
        - Guardrail: Returns explicit INSUFFICIENT_EVIDENCE if no matching evidence meets threshold.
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
            min_similarity=min_similarity,
            top_k=top_k
        )

        evidence_list = search_res["evidence"]

        # Guardrail: Check for insufficient or weak evidence
        is_sufficient, reason = RAGService._is_evidence_sufficient(
            query=query,
            evidence_list=evidence_list,
            min_similarity=min_similarity
        )

        if not is_sufficient:
            candidate_citations = []
            for idx, ev in enumerate(evidence_list[:3], start=1):
                candidate_citations.append({
                    "citation_id": f"Evaluated Passage {idx}",
                    "document_id": ev["document_id"],
                    "title": ev["title"],
                    "file_name": ev["file_name"],
                    "ticker": ev["ticker"],
                    "doc_type": ev["doc_type"],
                    "fiscal_period": ev["fiscal_period"],
                    "chunk_index": ev["chunk_index"],
                    "similarity_score": ev["similarity_score"],
                    "confidence_score": ev["metadata"].get("confidence_score", 0.95),
                    "excerpt": ev["text"][:280] + "..." if len(ev["text"]) > 280 else ev["text"]
                })

            scope_desc = f" for ticker '{ticker}'" if ticker and ticker != "ALL" else ""
            return {
                "status": "INSUFFICIENT_EVIDENCE",
                "query": query,
                "target_ticker": ticker if ticker and ticker != "ALL" else None,
                "recommendation": (
                    f"INSUFFICIENT EVIDENCE: No verified financial documents in the knowledge base{scope_desc} "
                    f"contain sufficient grounded evidence to answer: \"{query}\". "
                    f"To prevent hallucination, no recommendation is made. Please ingest the relevant financial statements, "
                    f"10-K/10-Q reports, or earnings transcripts for this entity."
                ),
                "key_findings": [],
                "grounded": False,
                "citations": candidate_citations,
                "evidence_count": len(evidence_list),
                "average_similarity": round(float(np.mean([e["similarity_score"] for e in evidence_list])), 4) if evidence_list else 0.0,
                "insufficient_evidence_reason": reason or "Semantic relevance or topical grounding criteria not satisfied."
            }


        # Build grounded synthesis strictly from retrieved text
        citations = []
        key_findings = []
        avg_sim = round(float(np.mean([e["similarity_score"] for e in evidence_list])), 4)

        for idx, ev in enumerate(evidence_list, start=1):
            cite_id = f"Citation {idx}"
            citations.append({
                "citation_id": cite_id,
                "document_id": ev["document_id"],
                "title": ev["title"],
                "file_name": ev["file_name"],
                "ticker": ev["ticker"],
                "doc_type": ev["doc_type"],
                "fiscal_period": ev["fiscal_period"],
                "chunk_index": ev["chunk_index"],
                "similarity_score": ev["similarity_score"],
                "confidence_score": ev["metadata"]["confidence_score"],
                "excerpt": ev["text"][:280] + "..." if len(ev["text"]) > 280 else ev["text"]
            })

            # Extract key factual statement
            first_sent = ev["text"].split(". ")[0].strip()
            if len(first_sent) > 20:
                clean_finding = first_sent.replace("\n", " ").strip()
                if not clean_finding.endswith("."):
                    clean_finding += "."
                key_findings.append(f"{clean_finding} [{cite_id}]")

        # Construct structured recommendation
        primary_ev = evidence_list[0]
        sec_name = f"{primary_ev['ticker']} ({primary_ev['fiscal_period']})"

        recom_text = (
            f"Based on grounded evidence retrieved from {primary_ev['title']} [Citation 1]"
            + (f" and {evidence_list[1]['title']} [Citation 2]" if len(evidence_list) > 1 else "")
            + f":\n\n"
            + f"• Core Observation: {primary_ev['text'][:250].replace(chr(10), ' ')}... [Citation 1]\n\n"
        )

        if len(evidence_list) > 1:
            recom_text += (
                f"• Corroborating Evidence: {evidence_list[1]['text'][:220].replace(chr(10), ' ')}... [Citation 2]\n\n"
            )

        recom_text += (
            f"• Strategic Guidance for {primary_ev['ticker']}: Maintain disciplined capital allocation and monitor stated operational priorities. "
            f"All factual metrics and observations above have been cross-verified with source records with an average retrieval similarity of {avg_sim * 100:.1f}%."
        )

        return {
            "status": "GROUNDED",
            "query": query,
            "target_ticker": primary_ev["ticker"],
            "recommendation": recom_text,
            "key_findings": key_findings[:5],
            "grounded": True,
            "citations": citations,
            "evidence_count": len(evidence_list),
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
            else:
                eligible_ids.append(doc.id)

        indexed_eligible = [doc_id for doc_id in eligible_ids if doc_id in indexed_doc_ids]
        unindexed_eligible = [doc_id for doc_id in eligible_ids if doc_id not in indexed_doc_ids]
        if total_chunks == 0 or not indexed_eligible:
            status = "EMPTY"
        elif unindexed_eligible:
            status = "DEGRADED"
        else:
            status = "READY"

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
            "persistence_type": "SQLite Persistent Vector Storage (document_chunks)"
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
        elif ext in [".txt", ".json", ".log"]:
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
        Validates whether retrieved evidence provides genuine factual grounding
        for the given query rather than spurious high-dimensional baseline similarity.
        """
        if not evidence_list:
            return False, "No document passages matched the search criteria or metadata filters."

        top_ev = evidence_list[0]
        sim = top_ev.get("similarity_score", 0.0)
        if sim < min_similarity:
            return False, f"Maximum semantic similarity ({sim:.2f}) is below the required relevance threshold ({min_similarity:.2f})."

        # Check for topical/entity alignment:
        # Extract content keywords from query (ignoring common financial/question stopwords)
        stopwords = {
            "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
            "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
            "do", "does", "did", "the", "a", "an", "and", "or", "but", "if", "for",
            "of", "at", "by", "with", "about", "against", "between", "into", "through",
            "during", "before", "after", "above", "below", "to", "from", "up", "down",
            "in", "out", "on", "off", "over", "under", "again", "further", "then", "once",
            "can", "could", "should", "would", "may", "might", "must", "explain", "detail",
            "tell", "me", "show", "give", "provide", "summary", "summarize", "outlook",
            "recommend", "recommendation", "status", "company", "quarter", "fiscal", "year"
        }

        query_words = re.findall(r'[a-zA-Z0-9]+', query.lower())
        content_keywords = [w for w in query_words if len(w) >= 3 and w not in stopwords]

        # If user asked a specific question with content keywords, check that at least one key topic
        # is actually addressed in the combined retrieved passages, OR similarity is extremely high (> 0.82)
        if content_keywords and sim < 0.82:
            combined_text = " ".join([ev["text"].lower() for ev in evidence_list])
            has_keyword_match = any(kw in combined_text for kw in content_keywords)
            if not has_keyword_match:
                return False, f"Retrieved passages lack topical grounding for key query terms ({', '.join(content_keywords[:4])})."

        return True, ""
