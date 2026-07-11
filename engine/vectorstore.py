"""Optional semantic retrieval layer for character context.

Requires: pip install chromadb sentence-transformers

If dependencies are absent the module silently no-ops and the engine
falls back to the existing name-stem matching strategy.
"""
from __future__ import annotations
import hashlib

from paths import get_root

try:
    import chromadb
    from chromadb.utils import embedding_functions as _ef
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

_COLLECTION = "char_headers"
_TOP_K = 6  # max absent chars injected into narrator per turn


class _Store:
    def __init__(self) -> None:
        # .chroma_db lives inside the active project's own directory — each
        # project gets its own vector index, so two projects can never
        # collide on the same relative character path (e.g. both having a
        # characters/luffy.md) hashing to the same doc id in a shared collection.
        client = chromadb.PersistentClient(path=str(get_root() / ".chroma_db"))
        embed_fn = _ef.SentenceTransformerEmbeddingFunction(
            model_name="BAAI/bge-small-en-v1.5"
        )
        self._col = client.get_or_create_collection(
            name=_COLLECTION,
            embedding_function=embed_fn,
            metadata={"hnsw:space": "cosine"},
        )

    def upsert(self, path: str, text: str) -> None:
        doc_id = hashlib.md5(path.encode()).hexdigest()
        self._col.upsert(ids=[doc_id], documents=[text], metadatas=[{"path": path}])

    def remove(self, path: str) -> None:
        doc_id = hashlib.md5(path.encode()).hexdigest()
        try:
            self._col.delete(ids=[doc_id])
        except Exception:
            pass

    def query(self, text: str, n: int, exclude: set[str]) -> list[str]:
        total = self._col.count()
        if total == 0:
            return []
        fetch = min(n + len(exclude), total)
        results = self._col.query(query_texts=[text], n_results=fetch)
        paths = [m["path"] for m in results["metadatas"][0]]
        return [p for p in paths if p not in exclude][:n]


_store: _Store | None = None
_init_attempted = False


def _get() -> _Store | None:
    global _store, _init_attempted
    if not _AVAILABLE:
        return None
    if _init_attempted:
        return _store
    _init_attempted = True
    try:
        _store = _Store()
        print("  [vectorstore: ChromaDB ready]", flush=True)
    except Exception as e:
        print(f"  [vectorstore: init failed — {e}]", flush=True)
    return _store


def reset() -> None:
    """Tear down the lazy chromadb singleton so the next _get() call rebuilds
    it against whatever project is active at that point. Call this whenever
    paths.set_project() switches the active project — the old client is
    still pointed at the previous project's .chroma_db directory otherwise.
    """
    global _store, _init_attempted
    _store = None
    _init_attempted = False


def index_character(path: str, header_text: str) -> None:
    """Upsert a character's header text. Called on startup and after file writes."""
    s = _get()
    if s is None:
        return
    try:
        s.upsert(path, header_text)
    except Exception as e:
        print(f"  [vectorstore: upsert {path}: {e}]", flush=True)


def remove_character(path: str) -> None:
    s = _get()
    if s:
        s.remove(path)


_standalone_embed_fn = None


def get_embed_fn():
    """Return a standalone embedding function (same model as the character-
    header index: BAAI/bge-small-en-v1.5) for ad hoc similarity scoring
    outside the chromadb collection — e.g. retrieval.py's recency+importance+
    relevance formula, which scores individual Event Log entries rather than
    character headers. Returns None if chromadb/sentence-transformers aren't
    installed, so callers can degrade gracefully (see retrieval.py).
    """
    global _standalone_embed_fn
    if not _AVAILABLE:
        return None
    if _standalone_embed_fn is None:
        try:
            _standalone_embed_fn = _ef.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-small-en-v1.5"
            )
        except Exception:
            return None
    return _standalone_embed_fn


def find_relevant_absent(
    query: str,
    absent_headers: dict[str, str],
    exclude_paths: set[str] | None = None,
    n: int = _TOP_K,
) -> dict[str, str]:
    """Return the top-N most semantically relevant absent character headers.

    Falls back to the full absent_headers dict if the vector store is unavailable.
    """
    if not absent_headers:
        return absent_headers
    s = _get()
    if s is None:
        return absent_headers
    try:
        relevant_paths = s.query(query, n=n, exclude=exclude_paths or set())
        result = {p: absent_headers[p] for p in relevant_paths if p in absent_headers}
        return result
    except Exception as e:
        print(f"  [vectorstore: query: {e}]", flush=True)
        return absent_headers
