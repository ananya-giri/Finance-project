"""
ChromaDB Persistent Vector Store Service
to Vector database for financial documents and market intelligence.
Uses chromadb.PersistentClient with sentence-transformers/all-MiniLM-L6-v2 embeddings.
"""

import logging
import os
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger("chroma_service")

# ChromaDB persistent data directory (relative to project root).
DEFAULT_CHROMA_DB_PATH = str(Path(__file__).resolve().parents[3] / "data" / "chroma_db")
CHROMA_DB_PATH = os.getenv("FININTEL_CHROMA_PATH", DEFAULT_CHROMA_DB_PATH)

_chroma_client = None
_chroma_client_path = None
_financial_docs_collection = None
_market_intel_collection = None


def _chroma_disabled() -> bool:
    return os.getenv("FININTEL_CHROMA_DISABLE", "").strip().lower() in {"1", "true", "yes"}


def _get_client():
    global _chroma_client, _chroma_client_path, _financial_docs_collection, _market_intel_collection
    target_path = os.getenv("FININTEL_CHROMA_PATH", CHROMA_DB_PATH)
    if _chroma_client is None or _chroma_client_path != target_path:
        try:
            import chromadb
            Path(target_path).mkdir(parents=True, exist_ok=True)
            _chroma_client = chromadb.PersistentClient(path=target_path)
            _chroma_client_path = target_path
            _financial_docs_collection = None
            _market_intel_collection = None
            logger.info(f"ChromaDB PersistentClient initialized at: {target_path}")
        except Exception as e:
            logger.error(f"Failed to initialize ChromaDB client: {e}")
            raise
    return _chroma_client


def _get_financial_docs_collection(require_ef: bool = False):
    global _financial_docs_collection
    client = _get_client()
    if _financial_docs_collection is None:
        try:
            kwargs: Dict[str, Any] = {
                "name": "financial_documents",
                "metadata": {"hnsw:space": "cosine"},
            }
            if require_ef:
                from chromadb.utils import embedding_functions
                kwargs["embedding_function"] = embedding_functions.SentenceTransformerEmbeddingFunction(
                    model_name="sentence-transformers/all-MiniLM-L6-v2"
                )
            _financial_docs_collection = client.get_or_create_collection(**kwargs)
            logger.info("ChromaDB collection 'financial_documents' ready.")
        except Exception as e:
            logger.error(f"Failed to get/create 'financial_documents' collection: {e}")
            raise
    return _financial_docs_collection


def _get_market_intel_collection(require_ef: bool = False):
    global _market_intel_collection
    client = _get_client()
    if _market_intel_collection is None:
        try:
            kwargs: Dict[str, Any] = {
                "name": "market_intelligence",
                "metadata": {"hnsw:space": "cosine"},
            }
            if require_ef:
                from chromadb.utils import embedding_functions
                kwargs["embedding_function"] = embedding_functions.SentenceTransformerEmbeddingFunction(
                    model_name="sentence-transformers/all-MiniLM-L6-v2"
                )
            _market_intel_collection = client.get_or_create_collection(**kwargs)
            logger.info("ChromaDB collection 'market_intelligence' ready.")
        except Exception as e:
            logger.error(f"Failed to get/create 'market_intelligence' collection: {e}")
            raise
    return _market_intel_collection


class ChromaService:
    """
    Persistent ChromaDB vector store service.
    Collections:
      - financial_documents: Document chunks from uploaded financial docs
      - market_intelligence: External market events and economic indicators
    """

    @staticmethod
    def add_document_chunks(
        ticker: str,
        doc_id: str,
        chunks: List[str],
        metadatas: List[Dict[str, Any]],
        embeddings: Optional[List[List[float]]] = None,
    ) -> Dict[str, Any]:
        """
        Add or upsert document text chunks into the 'financial_documents' collection.
        Uses precomputed embeddings (e.g., BAAI/bge-small-en-v1.5) when provided so
        ChromaDB shares the exact vector space without downloading a second model.
        """
        if _chroma_disabled():
            return {"status": "DISABLED", "chunks_added": 0, "reason": "FININTEL_CHROMA_DISABLE=1"}
        if not chunks:
            return {"status": "SKIPPED", "chunks_added": 0, "reason": "No chunks provided"}

        try:
            collection = _get_financial_docs_collection(require_ef=(embeddings is None))

            # Build unique IDs: doc_id__chunk_<index>
            ids = [f"{doc_id}__chunk_{i}" for i in range(len(chunks))]

            # Ensure each metadata entry has at minimum ticker and doc_id
            safe_metadatas = []
            for i, meta in enumerate(metadatas):
                m = dict(meta)
                m["ticker"] = ticker.upper()
                m["doc_id"] = str(doc_id)
                sanitized = {}
                for k, v in m.items():
                    if isinstance(v, (str, int, float, bool)):
                        sanitized[k] = v
                    else:
                        sanitized[k] = str(v)
                safe_metadatas.append(sanitized)

            upsert_kwargs: Dict[str, Any] = {
                "ids": ids,
                "documents": chunks,
                "metadatas": safe_metadatas,
            }
            if embeddings is not None:
                upsert_kwargs["embeddings"] = embeddings

            collection.upsert(**upsert_kwargs)

            logger.info(f"Upserted {len(chunks)} chunks for doc '{doc_id}' (ticker={ticker}) into ChromaDB.")
            return {
                "status": "INDEXED",
                "ticker": ticker.upper(),
                "doc_id": str(doc_id),
                "chunks_added": len(chunks)
            }
        except Exception as e:
            logger.error(f"ChromaDB add_document_chunks failed for doc '{doc_id}': {e}")
            return {"status": "FAILED", "error": str(e), "chunks_added": 0}

    @staticmethod
    def search_similar(
        query: str,
        ticker: Optional[str] = None,
        n_results: int = 5,
        query_embedding: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """
        Cosine similarity search over the 'financial_documents' collection.
        Uses query_embedding directly when provided; falls back cleanly if unavailable.
        """
        if _chroma_disabled():
            return {"query": query, "results": [], "total_found": 0}
        try:
            collection = _get_financial_docs_collection(require_ef=(query_embedding is None))

            where_filter = None
            if ticker and ticker.upper() != "ALL":
                where_filter = {"ticker": ticker.upper()}

            total_count = collection.count()
            if total_count == 0:
                return {"query": query, "results": [], "total_found": 0}

            query_kwargs: Dict[str, Any] = {
                "n_results": min(n_results, max(1, total_count))
            }
            if query_embedding is not None:
                query_kwargs["query_embeddings"] = [query_embedding]
            else:
                query_kwargs["query_texts"] = [query]
            if where_filter:
                query_kwargs["where"] = where_filter

            response = collection.query(**query_kwargs)

            results = []
            docs = response.get("documents", [[]])[0]
            metas = response.get("metadatas", [[]])[0]
            distances = response.get("distances", [[]])[0]
            ids = response.get("ids", [[]])[0]

            for i, (doc_text, meta, dist, rid) in enumerate(zip(docs, metas, distances, ids)):
                meta = meta or {}
                # Cross-company isolation + quarantine, enforced again here
                # in case stale chunks predate the repair.
                status = str(meta.get("verification_status", "")).upper()
                if status.startswith("QUARANTINED") or status == "SAMPLE":
                    continue
                if ticker and ticker.upper() != "ALL" and str(meta.get("ticker", "")).upper() != ticker.upper():
                    continue
                # ChromaDB cosine distance: similarity = 1 - distance
                similarity = round(1.0 - float(dist), 4)
                results.append({
                    "id": rid,
                    "text": doc_text,
                    "metadata": meta,
                    "similarity_score": similarity,
                    "rank": i + 1
                })

            return {
                "query": query,
                "ticker_filter": ticker.upper() if ticker else None,
                "results": results,
                "total_found": len(results)
            }
        except Exception as e:
            logger.error(f"ChromaDB search_similar failed: {e}")
            return {"query": query, "results": [], "total_found": 0, "error": str(e)}

    @staticmethod
    def add_market_event(
        event_id: str,
        text: str,
        metadata: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Add or upsert a market intelligence event into the 'market_intelligence' collection.

        Args:
            event_id: Unique event identifier
            text: Event text content (title + summary)
            metadata: Event metadata dict

        Returns:
            Dict with status
        """
        try:
            collection = _get_market_intel_collection()

            safe_meta: Dict[str, Any] = {}
            for k, v in metadata.items():
                if isinstance(v, (str, int, float, bool)):
                    safe_meta[k] = v
                else:
                    safe_meta[k] = str(v)

            collection.upsert(
                ids=[str(event_id)],
                documents=[text],
                metadatas=[safe_meta]
            )

            logger.info(f"Upserted market event '{event_id}' into ChromaDB.")
            return {"status": "INDEXED", "event_id": str(event_id)}
        except Exception as e:
            logger.error(f"ChromaDB add_market_event failed for event '{event_id}': {e}")
            return {"status": "FAILED", "error": str(e)}

    @staticmethod
    def get_collection_stats() -> Dict[str, Any]:
        """
        Returns document counts for both ChromaDB collections.

        Returns:
            Dict with counts for 'financial_documents' and 'market_intelligence'
        """
        stats: Dict[str, Any] = {
            "chroma_db_path": os.getenv("FININTEL_CHROMA_PATH", CHROMA_DB_PATH),
            "financial_documents_count": 0,
            "market_intelligence_count": 0,
            "status": "DISABLED" if _chroma_disabled() else "READY",
        }
        if _chroma_disabled():
            return stats
        try:
            fin_col = _get_financial_docs_collection(require_ef=False)
            stats["financial_documents_count"] = fin_col.count()
        except Exception as e:
            stats["financial_documents_error"] = str(e)
            stats["status"] = "PARTIAL"

        try:
            mi_col = _get_market_intel_collection(require_ef=False)
            stats["market_intelligence_count"] = mi_col.count()
        except Exception as e:
            stats["market_intelligence_error"] = str(e)
            stats["status"] = "PARTIAL"

        return stats
