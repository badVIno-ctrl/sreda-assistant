"""
Векторная память Среды — эпизодическая память + RAG.

Каждое сообщение пользователя и ответ Среды эмбеддится и
сохраняется в локальную векторную базу. Перед каждым ответом
Среда поднимает топ-K похожих эпизодов из прошлого, и работает
с ними в контексте.

Полностью локально и бесплатно:
- ChromaDB (легкий локальный векторный сторадж)
- Эмбеддинги либо через Ollama (nomic-embed-text), либо через
  sentence-transformers (multilingual-e5-small) — что доступно.

Если ничего не установлено — модуль молча выключается, базовая
память (SQLite facts) продолжает работать.
"""
import os
import json
import time
import hashlib
import logging
from typing import Optional
from config import VECTOR_DB_PATH, OLLAMA_URL, MODEL_LOCAL_EMBED

logger = logging.getLogger("VectorMemory")

# ============================================================
# Embeddings — две стратегии fallback
# ============================================================
_embed_backend = None  # 'ollama' | 'sbert' | None
_sbert_model = None


def _try_init_embedder():
    """Определяет, какой бэкенд эмбеддингов доступен."""
    global _embed_backend, _sbert_model
    if _embed_backend is not None:
        return _embed_backend

    # 1. Ollama
    try:
        import httpx
        r = httpx.post(
            f"{OLLAMA_URL.replace('/v1', '')}/api/embeddings",
            json={"model": MODEL_LOCAL_EMBED, "prompt": "test"},
            timeout=5,
        )
        if r.status_code == 200 and "embedding" in r.json():
            _embed_backend = "ollama"
            logger.info(f"Vector memory: using Ollama embeddings ({MODEL_LOCAL_EMBED})")
            return _embed_backend
    except Exception as e:
        logger.debug(f"Ollama embeddings unavailable: {e}")

    # 2. sentence-transformers
    try:
        from sentence_transformers import SentenceTransformer
        # multilingual-e5-small — 118 MB, отлично работает с русским
        _sbert_model = SentenceTransformer("intfloat/multilingual-e5-small")
        _embed_backend = "sbert"
        logger.info("Vector memory: using sentence-transformers (multilingual-e5-small)")
        return _embed_backend
    except Exception as e:
        logger.debug(f"sentence-transformers unavailable: {e}")

    _embed_backend = "none"
    logger.warning("Vector memory: no embedding backend available. Install Ollama+nomic-embed-text OR `pip install sentence-transformers`.")
    return _embed_backend


def _embed(texts: list[str]) -> list[list[float]]:
    backend = _try_init_embedder()
    if backend == "none":
        return []
    if backend == "ollama":
        import httpx
        url = f"{OLLAMA_URL.replace('/v1', '')}/api/embeddings"
        embeddings = []
        for t in texts:
            try:
                r = httpx.post(url, json={"model": MODEL_LOCAL_EMBED, "prompt": t}, timeout=20)
                if r.status_code == 200:
                    embeddings.append(r.json().get("embedding", []))
                else:
                    embeddings.append([])
            except Exception as e:
                logger.error(f"embed fail: {e}")
                embeddings.append([])
        return embeddings
    if backend == "sbert":
        # для e5 — префикс "passage: " на сторадж, "query: " на поиск
        prefixed = ["passage: " + t for t in texts]
        return _sbert_model.encode(prefixed, normalize_embeddings=True).tolist()
    return []


def _embed_query(text: str) -> list[float]:
    backend = _try_init_embedder()
    if backend == "none":
        return []
    if backend == "ollama":
        return _embed([text])[0] if _embed([text]) else []
    if backend == "sbert":
        return _sbert_model.encode(["query: " + text], normalize_embeddings=True).tolist()[0]
    return []


# ============================================================
# ChromaDB collection
# ============================================================
_chroma_client = None
_collection = None


def _get_collection():
    global _chroma_client, _collection
    if _collection is not None:
        return _collection
    try:
        import chromadb
        from chromadb.config import Settings
        _chroma_client = chromadb.PersistentClient(
            path=VECTOR_DB_PATH,
            settings=Settings(anonymized_telemetry=False),
        )
        _collection = _chroma_client.get_or_create_collection(
            name="episodes",
            metadata={"hnsw:space": "cosine"},
        )
        return _collection
    except Exception as e:
        logger.warning(f"ChromaDB unavailable: {e}. `pip install chromadb`.")
        return None


def is_available() -> bool:
    return _get_collection() is not None and _try_init_embedder() != "none"


# ============================================================
# Публичный API
# ============================================================
def remember(role: str, content: str, meta: Optional[dict] = None) -> Optional[str]:
    """Сохраняет одно сообщение в эпизодическую память."""
    if not is_available():
        return None
    if not content or len(content.strip()) < 5:
        return None

    coll = _get_collection()
    embedding = _embed_query(content)  # query-prefix чтобы было консистентно
    if not embedding:
        return None

    ts = int(time.time())
    item_id = hashlib.sha256(f"{ts}-{role}-{content[:50]}".encode()).hexdigest()[:16]
    metadata = {
        "role": role,
        "ts": ts,
        "date": time.strftime("%Y-%m-%d", time.localtime(ts)),
    }
    if meta:
        # Chroma не любит вложенные dict — flatten
        for k, v in meta.items():
            if isinstance(v, (str, int, float, bool)):
                metadata[k] = v

    try:
        coll.add(
            ids=[item_id],
            documents=[content[:8000]],
            embeddings=[embedding],
            metadatas=[metadata],
        )
        try:
            from core import forgetting as _fg
            _fg.track_create(item_id, kind="chat")
        except Exception:
            pass
        return item_id
    except Exception as e:
        logger.error(f"remember fail: {e}")
        return None


def recall(query: str, top_k: int = 5, days_back: Optional[int] = None) -> list[dict]:
    """Поиск релевантных воспоминаний."""
    if not is_available():
        return []
    coll = _get_collection()
    embedding = _embed_query(query)
    if not embedding:
        return []

    where = None
    if days_back:
        cutoff = int(time.time()) - days_back * 86400
        where = {"ts": {"$gte": cutoff}}

    try:
        res = coll.query(
            query_embeddings=[embedding],
            n_results=top_k,
            where=where,
        )
        out = []
        if res and res.get("ids") and res["ids"][0]:
            for i, doc_id in enumerate(res["ids"][0]):
                out.append({
                    "id": doc_id,
                    "content": res["documents"][0][i],
                    "metadata": res["metadatas"][0][i] if res.get("metadatas") else {},
                    "distance": res["distances"][0][i] if res.get("distances") else None,
                })
        item_ids = [o["id"] for o in out]
        try:
            from core import forgetting as _fg
            _fg.track_recall(item_ids)
        except Exception:
            pass
        return out
    except Exception as e:
        logger.error(f"recall fail: {e}")
        return []


def recall_for_context(user_message: str, top_k: int = 4) -> str:
    """
    Возвращает форматированную строку с релевантным контекстом
    из прошлых эпизодов — готово к вставке в system prompt.
    """
    hits = recall(user_message, top_k=top_k)
    if not hits:
        return ""
    out = ["📚 Релевантные эпизоды из прошлого:"]
    for h in hits:
        meta = h.get("metadata", {})
        role = meta.get("role", "?")
        date = meta.get("date", "?")
        content = h["content"][:400]
        out.append(f"• [{date}] {role}: {content}")
    return "\n".join(out)


def count() -> int:
    if not is_available():
        return 0
    try:
        return _get_collection().count()
    except Exception:
        return 0


def stats() -> dict:
    return {
        "available": is_available(),
        "backend": _embed_backend or "?",
        "count": count(),
    }
