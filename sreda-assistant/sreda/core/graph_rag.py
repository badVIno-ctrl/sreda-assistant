"""
core/graph_rag.py — knowledge graph над всем что делал Влад.

Сущности: message, file, ioc, incident, cve, decision, person.
Связи: mentioned_in, analyzed, related_to, follows, references.

Хранение: SQLite (nodes + edges).
Извлечение сущностей: regex-based (для IOC/CVE) + LLM-tagged для concepts.

Эндпоинт /api/graph/data возвращает {nodes, edges} в формате для 3D-визуализации
на /dashboard или /graph.

Использует уже существующий core.knowledge_graph если есть — здесь надстройка
с автонаполнением + visualization-friendly формат.
"""
from __future__ import annotations
import json, logging, os, re, sqlite3, time
from typing import Optional

logger = logging.getLogger("graph_rag")

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

DB_PATH = os.path.join(DATA_DIR, "graph_rag.db")
os.makedirs(DATA_DIR, exist_ok=True)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            name TEXT NOT NULL,
            data TEXT,
            created_at INTEGER NOT NULL,
            last_seen INTEGER NOT NULL,
            mentions INTEGER DEFAULT 1,
            UNIQUE(type, name)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            src_id INTEGER NOT NULL,
            dst_id INTEGER NOT NULL,
            relation TEXT NOT NULL,
            weight REAL DEFAULT 1.0,
            created_at INTEGER NOT NULL,
            UNIQUE(src_id, dst_id, relation)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_id)")
    return conn


# ────────────────────────────────────────────────────────────
# Entity extraction
# ────────────────────────────────────────────────────────────

IOC_PATTERNS = {
    "md5":    r"\b[a-fA-F0-9]{32}\b",
    "sha1":   r"\b[a-fA-F0-9]{40}\b",
    "sha256": r"\b[a-fA-F0-9]{64}\b",
    "ipv4":   r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
    "cve":    r"\bCVE-\d{4}-\d{4,7}\b",
    "url":    r"\bhttps?://[^\s]+",
    "domain": r"\b(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}\b",
    "mitre":  r"\bT\d{4}(?:\.\d{3})?\b",
}


def extract_entities(text: str) -> list[dict]:
    """Извлекает сущности из текста."""
    if not text:
        return []
    found = []
    seen = set()
    for ent_type, pattern in IOC_PATTERNS.items():
        for m in re.finditer(pattern, text):
            value = m.group(0)
            key = (ent_type, value.lower())
            if key in seen:
                continue
            seen.add(key)
            found.append({"type": ent_type, "value": value})
    return found


# ────────────────────────────────────────────────────────────
# Graph API
# ────────────────────────────────────────────────────────────

def upsert_node(type_: str, name: str, data: Optional[dict] = None) -> int:
    """Создаёт или обновляет ноду, возвращает её id."""
    now = int(time.time())
    payload = json.dumps(data or {}, ensure_ascii=False)
    try:
        with _conn() as conn:
            cur = conn.execute(
                "SELECT id, mentions FROM nodes WHERE type=? AND name=?", (type_, name)
            )
            row = cur.fetchone()
            if row:
                node_id, mentions = row
                conn.execute(
                    "UPDATE nodes SET last_seen=?, mentions=? WHERE id=?",
                    (now, mentions + 1, node_id),
                )
                return node_id
            else:
                cur = conn.execute(
                    "INSERT INTO nodes(type, name, data, created_at, last_seen) VALUES (?,?,?,?,?)",
                    (type_, name, payload, now, now),
                )
                return cur.lastrowid
    except Exception as e:
        logger.error(f"upsert_node fail: {e}")
        return -1


def add_edge(src_id: int, dst_id: int, relation: str, weight: float = 1.0) -> None:
    if src_id < 0 or dst_id < 0 or src_id == dst_id:
        return
    now = int(time.time())
    try:
        with _conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO edges(src_id, dst_id, relation, weight, created_at) VALUES (?,?,?,?,?)",
                (src_id, dst_id, relation, weight, now),
            )
    except Exception as e:
        logger.debug(f"add_edge fail: {e}")


def ingest_message(role: str, text: str) -> dict:
    """Главная функция: разбирает текст и кладёт ноды/связи в граф."""
    if not text:
        return {"entities": 0}

    # Создаём ноду message
    msg_id = upsert_node("message", f"{role}_{int(time.time()*1000)}",
                         data={"role": role, "text_preview": text[:200]})

    # Извлекаем сущности
    entities = extract_entities(text)
    for ent in entities:
        ent_id = upsert_node(ent["type"], ent["value"])
        if ent_id > 0 and msg_id > 0:
            add_edge(msg_id, ent_id, "mentions")

    # Между сущностями одного сообщения — связь "co_occurs"
    for i in range(len(entities)):
        for j in range(i + 1, len(entities)):
            e1 = upsert_node(entities[i]["type"], entities[i]["value"])
            e2 = upsert_node(entities[j]["type"], entities[j]["value"])
            add_edge(e1, e2, "co_occurs", weight=0.5)

    return {"entities": len(entities), "message_id": msg_id}


def graph_for_visualization(limit_nodes: int = 200) -> dict:
    """Возвращает {nodes:[...], edges:[...]} в формате Three.js force-graph."""
    try:
        with _conn() as conn:
            # топ по mentions
            cur = conn.execute(
                "SELECT id, type, name, mentions, last_seen FROM nodes "
                "ORDER BY mentions DESC LIMIT ?", (limit_nodes,)
            )
            nodes_raw = cur.fetchall()
            node_ids = {r[0] for r in nodes_raw}

            cur = conn.execute("SELECT src_id, dst_id, relation, weight FROM edges")
            edges_raw = [
                {"source": r[0], "target": r[1], "relation": r[2], "weight": r[3]}
                for r in cur.fetchall()
                if r[0] in node_ids and r[1] in node_ids
            ]

        type_colors = {
            "message": "#7d6e83",
            "md5": "#eb6f92", "sha1": "#eb6f92", "sha256": "#eb6f92",
            "ipv4": "#f6c177",
            "domain": "#9ccfd8",
            "url": "#9ccfd8",
            "cve": "#ff5d6c",
            "mitre": "#c4a7e7",
        }
        nodes_out = [{
            "id": r[0],
            "type": r[1],
            "label": r[2][:60],
            "mentions": r[3],
            "last_seen": r[4],
            "color": type_colors.get(r[1], "#cccccc"),
            "size": min(20, 4 + r[3]),
        } for r in nodes_raw]

        return {"nodes": nodes_out, "edges": edges_raw}
    except Exception as e:
        logger.error(f"graph viz fail: {e}")
        return {"nodes": [], "edges": []}


def stats() -> dict:
    try:
        with _conn() as conn:
            n_nodes = conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
            n_edges = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
            cur = conn.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type ORDER BY 2 DESC")
            by_type = dict(cur.fetchall())
        return {"nodes": n_nodes, "edges": n_edges, "by_type": by_type}
    except Exception as e:
        return {"error": str(e)}


def search_node(query: str, limit: int = 20) -> list[dict]:
    """Поиск по подстроке в name."""
    try:
        with _conn() as conn:
            cur = conn.execute(
                "SELECT id, type, name, mentions FROM nodes WHERE name LIKE ? "
                "ORDER BY mentions DESC LIMIT ?",
                (f"%{query}%", limit),
            )
            return [{"id": r[0], "type": r[1], "name": r[2], "mentions": r[3]}
                    for r in cur.fetchall()]
    except Exception:
        return []


def neighbors(node_id: int, depth: int = 1) -> dict:
    """Соседи ноды с глубиной 1 или 2. Для drill-down в UI."""
    try:
        with _conn() as conn:
            visited = {node_id}
            current = {node_id}
            all_edges = []
            for d in range(depth):
                if not current:
                    break
                placeholder = ",".join("?" * len(current))
                cur = conn.execute(
                    f"SELECT src_id, dst_id, relation FROM edges "
                    f"WHERE src_id IN ({placeholder}) OR dst_id IN ({placeholder})",
                    list(current) + list(current),
                )
                new_neighbors = set()
                for r in cur.fetchall():
                    all_edges.append({"source": r[0], "target": r[1], "relation": r[2]})
                    if r[0] not in visited: new_neighbors.add(r[0])
                    if r[1] not in visited: new_neighbors.add(r[1])
                visited |= new_neighbors
                current = new_neighbors

            placeholder = ",".join("?" * len(visited))
            cur = conn.execute(
                f"SELECT id, type, name, mentions FROM nodes WHERE id IN ({placeholder})",
                list(visited),
            )
            nodes = [{"id": r[0], "type": r[1], "label": r[2], "mentions": r[3]}
                     for r in cur.fetchall()]

            return {"center": node_id, "nodes": nodes, "edges": all_edges}
    except Exception as e:
        return {"error": str(e), "nodes": [], "edges": []}
