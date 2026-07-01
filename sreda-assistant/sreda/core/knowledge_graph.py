"""
Knowledge Graph — граф всей жизни Влада.

Каждый раз когда Среда общается с Владом, она извлекает:
- сущности (Person, Project, Place, Tool, Event, Topic)
- связи (works_on, knows, located_at, mentioned_with)
- атрибуты (даты, теги, sentiment)

Граф персистится в SQLite + NetworkX. Запросы возможны как
текстовые ("кто такая Аня?"), так и графовые (BFS, shortest path,
PageRank по важности).

Это даёт суперспособность: на «когда я последний раз обсуждал
криптокошельки с Лёшей?» Среда отвечает за миллисекунды.
"""
import os
import json
import time
import sqlite3
import logging
from typing import Optional
from config import DATA_DIR
from core.llm_router import query_llm

logger = logging.getLogger("KG")

KG_DB = os.path.join(DATA_DIR, "knowledge_graph.db")


def _init_db():
    conn = sqlite3.connect(KG_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS entities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        attrs TEXT,
        first_seen INTEGER,
        last_seen INTEGER,
        mentions INTEGER DEFAULT 1,
        UNIQUE(name, type)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS relations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        src_id INTEGER,
        dst_id INTEGER,
        rel_type TEXT,
        weight REAL DEFAULT 1.0,
        context TEXT,
        ts INTEGER
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ent_name ON entities(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rel_src ON relations(src_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rel_dst ON relations(dst_id)")
    conn.commit()
    conn.close()


_init_db()


EXTRACT_PROMPT = """Извлеки из текста сущности и связи. Возвращай СТРОГО JSON.

Типы сущностей: Person, Project, Place, Tool, Event, Topic, Company, File.
Типы связей: works_on, knows, located_at, uses, attends, mentions, about, owns, prefers.

Формат:
{{
  "entities": [
    {{"name": "Аня", "type": "Person", "attrs": {{"role": "сестра"}}}},
    {{"name": "среда", "type": "Project", "attrs": {{}}}}
  ],
  "relations": [
    {{"src": "Влад", "rel": "works_on", "dst": "среда"}},
    {{"src": "Влад", "rel": "knows", "dst": "Аня"}}
  ]
}}

Если ничего значимого нет — верни {{"entities": [], "relations": []}}. Только JSON.

Текст:
\"\"\"
{text}
\"\"\""""


def extract_and_save(text: str, source: str = "chat") -> dict:
    """Запускает LLM-извлечение и сохраняет в граф."""
    if len(text.strip()) < 10:
        return {"entities": 0, "relations": 0}

    raw = query_llm(EXTRACT_PROMPT.format(text=text[:2000]), max_tokens=600)
    try:
        s = raw.strip()
        if s.startswith("```"):
            s = s.split("```")[1]
            if s.startswith("json"):
                s = s[4:]
        data = json.loads(s.strip())
    except Exception as e:
        logger.warning(f"KG extract bad json: {e}")
        return {"entities": 0, "relations": 0, "error": str(e)}

    conn = sqlite3.connect(KG_DB)
    now = int(time.time())
    name_to_id = {}

    for ent in data.get("entities", []):
        name = ent.get("name", "").strip()
        etype = ent.get("type", "Topic")
        if not name:
            continue
        attrs = json.dumps(ent.get("attrs", {}), ensure_ascii=False)
        try:
            conn.execute("""INSERT INTO entities (name, type, attrs, first_seen, last_seen)
                            VALUES (?, ?, ?, ?, ?)""", (name, etype, attrs, now, now))
        except sqlite3.IntegrityError:
            conn.execute("""UPDATE entities SET last_seen=?, mentions=mentions+1 
                            WHERE name=? AND type=?""", (now, name, etype))
        cur = conn.execute("SELECT id FROM entities WHERE name=? AND type=?", (name, etype))
        name_to_id[name] = cur.fetchone()[0]

    rel_count = 0
    for rel in data.get("relations", []):
        src = name_to_id.get(rel.get("src"))
        dst = name_to_id.get(rel.get("dst"))
        rtype = rel.get("rel", "mentions")
        if src and dst:
            conn.execute("""INSERT INTO relations (src_id, dst_id, rel_type, context, ts)
                            VALUES (?, ?, ?, ?, ?)""",
                         (src, dst, rtype, source, now))
            rel_count += 1

    conn.commit()
    conn.close()
    return {"entities": len(name_to_id), "relations": rel_count}


def find_entity(name: str) -> list[dict]:
    """Ищет сущность по подстроке имени."""
    conn = sqlite3.connect(KG_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""SELECT * FROM entities WHERE name LIKE ? 
                           ORDER BY mentions DESC LIMIT 10""",
                        (f"%{name}%",)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def neighbors(name: str, depth: int = 1) -> dict:
    """Возвращает соседей сущности в графе."""
    matches = find_entity(name)
    if not matches:
        return {"error": f"не нашёл сущность '{name}'"}
    root = matches[0]

    conn = sqlite3.connect(KG_DB)
    conn.row_factory = sqlite3.Row

    visited = {root["id"]}
    frontier = [root["id"]]
    edges = []
    nodes_by_id = {root["id"]: dict(root)}

    for _ in range(depth):
        new_frontier = []
        for nid in frontier:
            rels = conn.execute("""
                SELECT r.*, e.name as dst_name, e.type as dst_type 
                FROM relations r JOIN entities e ON e.id = r.dst_id
                WHERE r.src_id = ?
                UNION
                SELECT r.*, e.name as dst_name, e.type as dst_type
                FROM relations r JOIN entities e ON e.id = r.src_id
                WHERE r.dst_id = ?
            """, (nid, nid)).fetchall()
            for r in rels:
                other_id = r["dst_id"] if r["src_id"] == nid else r["src_id"]
                edges.append({
                    "src": nid, "dst": other_id,
                    "rel": r["rel_type"], "weight": r["weight"]
                })
                if other_id not in visited:
                    visited.add(other_id)
                    new_frontier.append(other_id)
                    ent = conn.execute("SELECT * FROM entities WHERE id=?", (other_id,)).fetchone()
                    if ent:
                        nodes_by_id[other_id] = dict(ent)
        frontier = new_frontier

    conn.close()
    return {"root": dict(root), "nodes": list(nodes_by_id.values()), "edges": edges}


def graph_query(question: str) -> str:
    """
    LLM преобразует вопрос → SQL запрос к графу, выполняет, форматирует ответ.
    Пример: «кто работает над Средой?»
    """
    schema = """
    Таблицы:
      entities(id, name, type, attrs, first_seen, last_seen, mentions)
        type IN ('Person', 'Project', 'Place', 'Tool', 'Event', 'Topic', 'Company', 'File')
      relations(id, src_id, dst_id, rel_type, weight, context, ts)
        rel_type IN ('works_on', 'knows', 'located_at', 'uses', 'attends', 'mentions', 'about', 'owns', 'prefers')
    Соединение: relations.src_id → entities.id (источник), relations.dst_id → entities.id (цель).
    """
    prompt = f"""Ты SQL-эксперт. Превратите вопрос в SELECT-запрос (без INSERT/UPDATE/DELETE!).

{schema}

Вопрос: «{question}»

Верни ТОЛЬКО SQL без объяснений."""
    sql = query_llm(prompt, max_tokens=300).strip()
    if sql.startswith("```"):
        sql = sql.split("```")[1].lstrip("sql\n")
    sql = sql.split(";")[0].strip()

    if not sql.upper().startswith("SELECT"):
        return f"Небезопасный SQL отказан: {sql[:100]}"

    try:
        conn = sqlite3.connect(KG_DB)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql).fetchall()
        conn.close()
        return json.dumps([dict(r) for r in rows[:20]], ensure_ascii=False, indent=2)
    except Exception as e:
        return f"SQL error: {e}\nSQL был: {sql}"


def kg_stats() -> dict:
    conn = sqlite3.connect(KG_DB)
    ents = conn.execute("SELECT type, COUNT(*) FROM entities GROUP BY type").fetchall()
    rels = conn.execute("SELECT rel_type, COUNT(*) FROM relations GROUP BY rel_type").fetchall()
    total_e = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    total_r = conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
    conn.close()
    return {
        "total_entities": total_e,
        "total_relations": total_r,
        "by_entity_type": dict(ents),
        "by_relation_type": dict(rels),
    }


# ============================================================
# Context Resolver — вызывается brain'ом перед LLM-запросом
# ============================================================
import re

_NAME_RE = None
_LAST_BUILD = 0
_CACHE_TTL = 60.0  # секунд


def _build_name_re():
    """Кэшированный regex со всеми именами сущностей,
    у которых mentions >= 2.
    """
    global _NAME_RE, _LAST_BUILD
    if _LAST_BUILD + _CACHE_TTL > time.time():
        return _NAME_RE
    conn = sqlite3.connect(KG_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""SELECT name FROM entities WHERE mentions >= 2""").fetchall()
    conn.close()
    names = [r["name"] for r in rows]
    _NAME_RE = re.compile("|".join(names))
    _LAST_BUILD = time.time()
    return _NAME_RE


def invalidate_cache():
    """Сбрасывает кэш regex."""
    global _NAME_RE, _LAST_BUILD
    _NAME_RE = None
    _LAST_BUILD = 0


def context_for(message: str, mentions: list[str]) -> str:
    """Вставляет упоминания сущностей в сообщение.
    Использует кэшированный regex.
    """
    if not mentions:
        return message
    regex = _build_name_re()
    for m in mentions:
        if regex.search(m):
            message = message.replace(m, f"[{m}]", 1)
    return message
