"""
Document Index — индексирует ВСЕ файлы Влада в семантический поиск.

Сканирует выбранные папки (по умолчанию ~/Documents и SREDA_ROOT),
для каждого файла:
1. Извлекает текст (pdfminer для PDF, docx для DOCX, pptx для PPT,
   plain для md/txt/code, OCR для изображений через tesseract).
2. Чанкует на куски по ~800 символов с overlap 100.
3. Эмбеддит через memory_vector.embed().
4. Сохраняет в отдельную коллекцию docs в ChromaDB.

Слежение через watchdog — при изменении файла он переиндексируется.

Запрос:
    docs_search("где был договор про GDPR")
    → возвращает топ-5 чанков с указанием файла и страницы
"""
import os
import time
import json
import hashlib
import logging
import sqlite3
from typing import Optional
from pathlib import Path
from config import DATA_DIR, DOC_INDEX_PATHS, SREDA_ROOT

logger = logging.getLogger("DocIndex")

META_DB = os.path.join(DATA_DIR, "doc_index.db")
CHUNK_SIZE = 800
CHUNK_OVERLAP = 100

EXTRACTABLE = {".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".py",
               ".js", ".ts", ".html", ".csv", ".json", ".yaml", ".yml",
               ".rs", ".go", ".java", ".cpp", ".c", ".h"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _init():
    conn = sqlite3.connect(META_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS files (
        path TEXT PRIMARY KEY,
        hash TEXT,
        size INTEGER,
        mtime INTEGER,
        indexed_at INTEGER,
        chunks INTEGER
    )""")
    conn.commit()
    conn.close()


_init()


# ============================================================
# Extractors
# ============================================================
def _extract_pdf(fp: str) -> str:
    try:
        from pdfminer.high_level import extract_text
        return extract_text(fp) or ""
    except Exception as e:
        logger.debug(f"pdf fail {fp}: {e}")
        return ""


def _extract_docx(fp: str) -> str:
    try:
        from docx import Document
        return "\n".join(p.text for p in Document(fp).paragraphs)
    except Exception:
        return ""


def _extract_pptx(fp: str) -> str:
    try:
        from pptx import Presentation
        out = []
        for slide in Presentation(fp).slides:
            for shape in slide.shapes:
                if hasattr(shape, "text"):
                    out.append(shape.text)
        return "\n".join(out)
    except Exception:
        return ""


def _extract_xlsx(fp: str) -> str:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(fp, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                out.append("\t".join(str(c) if c is not None else "" for c in row))
        return "\n".join(out)
    except Exception:
        return ""


def _extract_image(fp: str) -> str:
    """OCR через tesseract."""
    try:
        import pytesseract
        from PIL import Image
        return pytesseract.image_to_string(Image.open(fp), lang="rus+eng")
    except Exception:
        return ""


def _extract_text(fp: str) -> str:
    ext = Path(fp).suffix.lower()
    if ext == ".pdf":
        return _extract_pdf(fp)
    if ext == ".docx":
        return _extract_docx(fp)
    if ext == ".pptx":
        return _extract_pptx(fp)
    if ext == ".xlsx":
        return _extract_xlsx(fp)
    if ext in IMAGE_EXT:
        return _extract_image(fp)
    if ext in EXTRACTABLE:
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception:
            return ""
    return ""


def _chunks(text: str) -> list[str]:
    if not text:
        return []
    out = []
    i = 0
    while i < len(text):
        out.append(text[i:i + CHUNK_SIZE])
        i += CHUNK_SIZE - CHUNK_OVERLAP
    return out


def _file_hash(fp: str) -> str:
    h = hashlib.sha1()
    with open(fp, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


# ============================================================
# Indexing
# ============================================================
def index_file(fp: str) -> dict:
    if not os.path.isfile(fp):
        return {"error": "not file"}
    ext = Path(fp).suffix.lower()
    if ext not in EXTRACTABLE and ext not in IMAGE_EXT:
        return {"skipped": "ext"}
    try:
        st = os.stat(fp)
        h = _file_hash(fp)
    except Exception as e:
        return {"error": str(e)}

    conn = sqlite3.connect(META_DB)
    row = conn.execute("SELECT hash FROM files WHERE path=?", (fp,)).fetchone()
    if row and row[0] == h:
        conn.close()
        return {"skipped": "unchanged"}

    text = _extract_text(fp)
    if len(text.strip()) < 30:
        conn.close()
        return {"skipped": "empty"}

    chunks = _chunks(text)
    from core import memory_vector
    n_added = 0
    for i, c in enumerate(chunks):
        try:
            memory_vector.add(
                text=c,
                meta={"file": fp, "chunk": i, "source": "doc_index"},
                collection="docs",
                id=f"{h}_{i}",
            )
            n_added += 1
        except Exception as e:
            logger.debug(f"chunk fail: {e}")

    conn.execute("""INSERT OR REPLACE INTO files (path, hash, size, mtime, indexed_at, chunks)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                 (fp, h, st.st_size, int(st.st_mtime), int(time.time()), n_added))
    conn.commit()
    conn.close()
    return {"path": fp, "chunks": n_added}


def index_paths(paths: Optional[list[str]] = None, max_files: int = 5000) -> dict:
    """Идёт по списку путей рекурсивно."""
    paths = paths or DOC_INDEX_PATHS
    total = 0
    new = 0
    skipped = 0
    for root_path in paths:
        if not os.path.isdir(root_path):
            continue
        for root, _, files in os.walk(root_path):
            if any(skip in root for skip in [".git", "node_modules", "__pycache__",
                                              "venv", ".venv", "Trash"]):
                continue
            for f in files:
                fp = os.path.join(root, f)
                res = index_file(fp)
                total += 1
                if res.get("chunks"):
                    new += 1
                else:
                    skipped += 1
                if total >= max_files:
                    return {"total": total, "new": new, "skipped": skipped, "stopped": "max_files"}
    return {"total": total, "new": new, "skipped": skipped}


def docs_search(query: str, k: int = 5) -> list[dict]:
    from core import memory_vector
    return memory_vector.search(query, k=k, collection="docs")


def docs_stats() -> dict:
    conn = sqlite3.connect(META_DB)
    n_files = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    n_chunks = conn.execute("SELECT SUM(chunks) FROM files").fetchone()[0] or 0
    last_index = conn.execute("SELECT MAX(indexed_at) FROM files").fetchone()[0]
    conn.close()
    return {"files": n_files, "chunks": n_chunks, "last_index": last_index}
