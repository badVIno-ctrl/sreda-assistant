"""
core/decisions_rag.py — RAG-слой над прошлыми решениями Среды.

Источник: world_model.entities[type='decision'] + world_model.events.
Идея: при каждом запросе пользователя подмешиваем в system prompt
top-k семантически близких решений из прошлого — чтобы Среда не
повторяла ошибки и опиралась на собственный опыт.

Использует существующий memory_vector (Ollama embeddings или sentence-transformers).
Если эмбеддинги недоступны — fallback на BM25-like keyword search (re).

API:
  recall_decisions(query, k=3) -> list[dict]
  format_for_prompt(decisions) -> str   # готовый блок для system prompt
  reindex() -> dict                     # перенакатить эмбеддинги
"""

from __future__ import annotations

import logging
import re
import sqlite3
import os
from typing import Optional

logger = logging.getLogger("DecisionsRAG")

_WORLD_DB = os.path.join(os.path.dirname(__file__), "..", "data", "world.db")


def _load_decisions(limit: int = 500) -> list[dict]:
    if not os.path.exists(_WORLD_DB):
        return []
    out: list[dict] = []
    try:
        c = sqlite3.connect(_WORLD_DB)
        cur = c.cursor()
        # decisions
        for row in cur.execute(
            "SELECT id, name, payload, created_at FROM entities "
            "WHERE type='decision' ORDER BY id DESC LIMIT ?",
            (limit,)
        ):
            try:
                import json
                payload = json.loads(row[2] or "{}")
            except Exception:
                payload = {}
            out.append({
                "id": row[0],
                "text": row[1] or "",
                "rationale": payload.get("rationale", ""),
                "created_at": row[3],
            })
        c.close()
    except Exception as e:
        logger.debug(f"load_decisions: {e}")
    return out


def _bm25ish(query: str, items: list[dict], k: int = 3) -> list[dict]:
    """Дешёвая ranker'ка — пересечение токенов с лёгкой нормализацией."""
    q_tokens = set(re.findall(r"[\w\d]{3,}", (query or "").lower()))
    if not q_tokens:
        return items[:k]
    scored = []
    for it in items:
        text = (it["text"] + " " + it["rationale"]).lower()
        toks = set(re.findall(r"[\w\d]{3,}", text))
        if not toks:
            continue
        inter = len(q_tokens & toks)
        if inter == 0:
            continue
        score = inter / (len(toks) ** 0.5 + 1)
        scored.append((score, it))
    scored.sort(key=lambda x: -x[0])
    return [it for _, it in scored[:k]]


def _vector_search(query: str, items: list[dict], k: int = 3) -> Optional[list[dict]]:
    try:
        from core import memory_vector
        if not memory_vector.is_available():
            return None
        # Используем embedding query + считаем cosine руками (без chroma — слишком тяжело)
        q = memory_vector._embed_query(query)  # type: ignore
        if not q:
            return None
        import math
        texts = [(i, it["text"] + ". " + it["rationale"]) for i, it in enumerate(items) if (it["text"] or it["rationale"])]
        if not texts:
            return None
        embs = memory_vector._embed([t for _, t in texts])  # type: ignore
        scored = []
        for (i, _), e in zip(texts, embs):
            if not e:
                continue
            dot = sum(a * b for a, b in zip(q, e))
            qa = math.sqrt(sum(a * a for a in q)) or 1
            qb = math.sqrt(sum(b * b for b in e)) or 1
            scored.append((dot / (qa * qb), items[i]))
        scored.sort(key=lambda x: -x[0])
        return [it for _, it in scored[:k]]
    except Exception as e:
        logger.debug(f"vector search fail: {e}")
        return None


def recall_decisions(query: str, k: int = 3) -> list[dict]:
    items = _load_decisions(limit=300)
    if not items:
        return []
    vec = _vector_search(query, items, k=k)
    if vec is not None:
        return vec
    return _bm25ish(query, items, k=k)


def format_for_prompt(decisions: list[dict]) -> str:
    if not decisions:
        return ""
    lines = ["## 🧭 Похожие решения из прошлого (используй как ориентир, не повторяй ошибок):"]
    for d in decisions:
        lines.append(f"- **{d['text']}** — {d['rationale'] or '(без обоснования)'}")
    return "\n".join(lines)


def context_for(user_message: str, k: int = 3) -> str:
    """Готовая ручка для brain.py — короткий блок в system prompt."""
    try:
        decs = recall_decisions(user_message, k=k)
        return format_for_prompt(decs)
    except Exception as e:
        logger.debug(f"context_for fail: {e}")
        return ""
