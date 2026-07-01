"""
core/file_analyzer.py — универсальный анализатор файлов.

Влад кидает в чат файл — Среда определяет тип и прогоняет
через релевантные тулзы. Возвращает структурированный отчёт.

Поддержка:
  PE (EXE/DLL/SYS)   → entropy, hash, sections, imports, IOC strings
  EML (письмо)        → headers, X-Originating-IP, sender, links, IOC
  PDF                 → embedded JS, URI actions, text, IOC
  Office (DOCX/XLSX)  → text, macros (если есть olevba)
  PCAP                → tshark summary (если есть)
  Code (.py/.js/...)  → Bandit/Semgrep через core.code_audit
  Plain text/JSON     → IOC extract + decode payloads
  Image               → OCR (если есть) + IOC extract
  Любой binary        → entropy, strings, hashes

Главная функция: analyze_file(path) → str (markdown отчёт)
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
from typing import Optional

logger = logging.getLogger("file_analyzer")


# ────────────────────────────────────────────────────────────
# Type detection (без python-magic — по сигнатурам)
# ────────────────────────────────────────────────────────────
_MAGIC = [
    (b"\x4d\x5a",                "pe"),       # MZ → PE
    (b"\x7fELF",                 "elf"),
    (b"%PDF",                    "pdf"),
    (b"PK\x03\x04",              "zip"),      # DOCX/XLSX/JAR/APK тоже ZIP
    (b"\xd0\xcf\x11\xe0",        "ole"),      # старые DOC/XLS
    (b"\xd4\xc3\xb2\xa1",        "pcap"),     # libpcap LE
    (b"\xa1\xb2\xc3\xd4",        "pcap"),     # libpcap BE
    (b"\x0a\x0d\x0d\x0a",        "pcapng"),
    (b"\x89PNG",                 "image"),
    (b"\xff\xd8\xff",            "image"),    # JPEG
    (b"GIF8",                    "image"),
    (b"RIFF",                    "riff"),     # WAV/AVI/WEBP
]

_TEXT_EXTS = {".txt", ".log", ".md", ".json", ".yaml", ".yml", ".csv", ".ini", ".cfg", ".xml", ".html"}
_CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".c", ".cpp", ".h", ".hpp", ".php", ".rb", ".cs"}
_EML_EXTS = {".eml", ".msg"}


def detect_type(path: str) -> str:
    """Возвращает: pe | elf | pdf | docx | xlsx | ole | pcap | image | eml | code | text | bin"""
    if not os.path.isfile(path):
        return "missing"
    ext = os.path.splitext(path)[1].lower()

    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except Exception:
        return "bin"

    # Sigs
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            if kind == "zip":
                # Уточнить — DOCX/XLSX/APK
                if ext == ".docx": return "docx"
                if ext == ".xlsx": return "xlsx"
                if ext == ".apk":  return "apk"
                if ext == ".jar":  return "jar"
                return "zip"
            if kind == "riff":
                if ext == ".wav": return "wav"
                if ext == ".webp": return "image"
                return "bin"
            return kind

    if ext in _EML_EXTS:
        return "eml"
    if ext in _CODE_EXTS:
        return "code"
    if ext in _TEXT_EXTS:
        return "text"

    # Last resort: попробовать прочитать как текст
    try:
        head.decode("utf-8")
        return "text"
    except Exception:
        return "bin"


# ────────────────────────────────────────────────────────────
# Helpers
# ────────────────────────────────────────────────────────────
def _hashes(path: str) -> dict:
    h_md5 = hashlib.md5()
    h_sha1 = hashlib.sha1()
    h_sha256 = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h_md5.update(chunk); h_sha1.update(chunk); h_sha256.update(chunk)
            size += len(chunk)
    return {
        "size": size,
        "md5": h_md5.hexdigest(),
        "sha1": h_sha1.hexdigest(),
        "sha256": h_sha256.hexdigest(),
    }


def _entropy_block(path: str) -> str:
    try:
        from core.secops import shannon_entropy
        with open(path, "rb") as f:
            data = f.read(min(2 * 1024 * 1024, os.path.getsize(path)))
        e = shannon_entropy(data)
        verdict = ""
        if e > 7.5:
            verdict = " ⚠ packed/encrypted likely"
        elif e > 7.0:
            verdict = " ⚠ high entropy"
        return f"Энтропия: {e:.2f} / 8.00{verdict}"
    except Exception as e:
        return f"Энтропия: (ошибка: {e})"


def _ioc_block(text: str) -> str:
    try:
        from core.secops import format_iocs
        return format_iocs(text, do_defang=True)
    except Exception:
        return "IOC: модуль secops недоступен"


# ────────────────────────────────────────────────────────────
# Per-type analyzers
# ────────────────────────────────────────────────────────────
def analyze_pe(path: str) -> str:
    lines = ["## PE-файл", ""]
    h = _hashes(path)
    lines.append(f"Размер: {h['size']:,} байт")
    lines.append(f"MD5:    `{h['md5']}`")
    lines.append(f"SHA1:   `{h['sha1']}`")
    lines.append(f"SHA256: `{h['sha256']}`")
    lines.append("")
    lines.append(_entropy_block(path))
    lines.append("")

    # Детальный PE-анализ через secops.pe_analyze
    try:
        from core.secops import pe_analyze
        lines.append("### PE-структура")
        lines.append("```")
        lines.append(pe_analyze(path))
        lines.append("```")
    except Exception as e:
        lines.append(f"PE-анализ упал: {e}")
    lines.append("")

    # Strings + IOC
    try:
        from core.secops import strings_extract, extract_iocs, format_iocs
        s = strings_extract(path, min_len=6, max_results=400)
        lines.append("### IOC в strings")
        lines.append(format_iocs(s, do_defang=True))
    except Exception as e:
        lines.append(f"Strings/IOC: {e}")

    return "\n".join(lines)


def analyze_eml(path: str) -> str:
    """Разбор email-сообщения (.eml)."""
    import email
    from email import policy

    lines = ["## EML — письмо", ""]
    try:
        with open(path, "rb") as f:
            msg = email.message_from_binary_file(f, policy=policy.default)
    except Exception as e:
        return f"## EML\n\nНе смогла прочитать: {e}"

    # Headers что важны
    key_headers = ["From", "To", "Cc", "Subject", "Date", "Reply-To",
                   "Return-Path", "Message-ID",
                   "X-Originating-IP", "X-Sender-IP", "X-Mailer",
                   "Authentication-Results", "Received-SPF",
                   "DKIM-Signature", "ARC-Authentication-Results"]
    lines.append("### Headers")
    for k in key_headers:
        v = msg.get(k)
        if v:
            v_str = str(v).replace("\n", " ").replace("\r", "")
            lines.append(f"- **{k}**: {v_str[:300]}")
    lines.append("")

    # Received chain — путь письма
    received = msg.get_all("Received") or []
    if received:
        lines.append("### Received chain (от свежего к старому)")
        for i, r in enumerate(received[:6]):
            r_clean = str(r).replace("\n", " ").replace("\r", "")
            lines.append(f"{i+1}. {r_clean[:200]}")
        lines.append("")

    # Тело
    body_parts = []
    try:
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                try:
                    body_parts.append(part.get_content())
                except Exception:
                    pass
    except Exception:
        pass
    full_body = "\n".join(str(b) for b in body_parts)

    # IOC из тела + headers
    full_text = "\n".join(str(msg.get(k) or "") for k in key_headers) + "\n" + full_body
    lines.append("### IOC из письма")
    lines.append(_ioc_block(full_text))

    # Подозрительные признаки
    suspicious = []
    if msg.get("Reply-To") and msg.get("From"):
        if str(msg.get("Reply-To")) != str(msg.get("From")):
            suspicious.append("Reply-To ≠ From — подмена")
    auth = str(msg.get("Authentication-Results") or "")
    if "spf=fail" in auth.lower() or "dkim=fail" in auth.lower():
        suspicious.append("SPF/DKIM fail")
    if "dmarc=fail" in auth.lower():
        suspicious.append("DMARC fail")
    if msg.get_all("Attachment") or any(
        part.get_filename() for part in (msg.walk() if hasattr(msg, "walk") else [])
    ):
        suspicious.append("Есть вложение(я)")

    if suspicious:
        lines.append("")
        lines.append("### ⚠ Признаки")
        for s in suspicious:
            lines.append(f"- {s}")

    return "\n".join(lines)


def analyze_pdf(path: str) -> str:
    lines = ["## PDF", ""]
    h = _hashes(path)
    lines.append(f"Размер: {h['size']:,} байт  ·  SHA256: `{h['sha256'][:16]}…`")
    lines.append(_entropy_block(path))
    lines.append("")

    # Подозрительные ключевые слова в PDF
    try:
        with open(path, "rb") as f:
            data = f.read()
        suspicious_keys = [b"/JS", b"/JavaScript", b"/AA", b"/OpenAction",
                           b"/Launch", b"/EmbeddedFile", b"/RichMedia",
                           b"/SubmitForm", b"/URI"]
        found = []
        for k in suspicious_keys:
            cnt = data.count(k)
            if cnt > 0:
                found.append((k.decode(), cnt))
        if found:
            lines.append("### ⚠ Активные элементы")
            for k, c in found:
                lines.append(f"- `{k}` × {c}")
        else:
            lines.append("Активных элементов (JS/Launch/EmbeddedFile) не найдено.")
        lines.append("")
    except Exception as e:
        lines.append(f"PDF parse: {e}")

    # Текст + IOC через pdftotext если есть
    text_dump = ""
    if _has_bin("pdftotext"):
        try:
            r = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                capture_output=True, timeout=30,
            )
            text_dump = r.stdout.decode("utf-8", errors="ignore")
        except Exception:
            pass

    if not text_dump:
        # Fallback — просто извлечь strings
        try:
            from core.secops import strings_extract
            text_dump = strings_extract(path, min_len=6, max_results=500)
        except Exception:
            pass

    if text_dump:
        lines.append("### IOC в тексте PDF")
        lines.append(_ioc_block(text_dump))

    return "\n".join(lines)


def analyze_office(path: str, kind: str) -> str:
    lines = [f"## Office-документ ({kind.upper()})", ""]
    h = _hashes(path)
    lines.append(f"SHA256: `{h['sha256']}`")
    lines.append(_entropy_block(path))
    lines.append("")

    # Макросы через olevba — самый главный сигнал
    if _has_module("oletools.olevba"):
        try:
            from oletools.olevba import VBA_Parser
            vp = VBA_Parser(path)
            if vp.detect_vba_macros():
                lines.append("### ⚠ Найдены VBA-макросы")
                analysis = vp.analyze_macros()
                if analysis:
                    for kw_type, kw, desc in analysis[:30]:
                        lines.append(f"- **{kw_type}**: `{kw}` — {desc}")
            else:
                lines.append("VBA-макросов не найдено.")
            vp.close()
        except Exception as e:
            lines.append(f"olevba ошибка: {e}")
    else:
        lines.append("_Поставь `pip install oletools` для разбора макросов_")
    lines.append("")

    # Текст
    text_dump = ""
    if kind == "docx" and _has_module("docx"):
        try:
            import docx
            doc = docx.Document(path)
            text_dump = "\n".join(p.text for p in doc.paragraphs)
        except Exception:
            pass
    elif kind == "xlsx" and _has_module("openpyxl"):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(path, data_only=True)
            for sn in wb.sheetnames:
                ws = wb[sn]
                for row in ws.iter_rows(values_only=True):
                    text_dump += " ".join(str(v) for v in row if v) + "\n"
        except Exception:
            pass

    if text_dump:
        lines.append("### IOC в тексте документа")
        lines.append(_ioc_block(text_dump))

    return "\n".join(lines)


def analyze_pcap(path: str) -> str:
    lines = ["## PCAP", ""]
    h = _hashes(path)
    lines.append(f"Размер: {h['size']:,} байт  ·  SHA256: `{h['sha256'][:16]}…`")
    if not _has_bin("tshark"):
        lines.append("_Поставь Wireshark/tshark для разбора_")
        return "\n".join(lines)

    try:
        # Top conversations
        r = subprocess.run(
            ["tshark", "-r", path, "-q", "-z", "conv,ip"],
            capture_output=True, timeout=30,
        )
        lines.append("### Top IP conversations")
        lines.append("```")
        lines.append(r.stdout.decode("utf-8", errors="ignore")[:3000])
        lines.append("```")
    except Exception as e:
        lines.append(f"tshark: {e}")

    try:
        r = subprocess.run(
            ["tshark", "-r", path, "-Y", "http.request", "-T", "fields",
             "-e", "ip.dst", "-e", "http.host", "-e", "http.request.uri"],
            capture_output=True, timeout=20,
        )
        out = r.stdout.decode("utf-8", errors="ignore")[:3000]
        if out:
            lines.append("### HTTP-запросы")
            lines.append("```")
            lines.append(out)
            lines.append("```")
    except Exception:
        pass

    return "\n".join(lines)


def analyze_code(path: str) -> str:
    lines = ["## Код", ""]
    h = _hashes(path)
    lines.append(f"Файл: `{os.path.basename(path)}`  ·  SHA256: `{h['sha256'][:16]}…`")
    lines.append("")
    try:
        from core import code_audit
        report = code_audit.audit_file(path)
        lines.append(report)
    except Exception as e:
        lines.append(f"code_audit недоступен: {e}")
    return "\n".join(lines)


def analyze_text(path: str) -> str:
    lines = ["## Текст / JSON / лог", ""]
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(2 * 1024 * 1024)  # max 2MB
    except Exception as e:
        return f"## Текст\n\nЧитать не смогла: {e}"

    lines.append(f"Размер: {len(content):,} символов")
    lines.append("")
    lines.append("### IOC в файле")
    lines.append(_ioc_block(content))
    return "\n".join(lines)


def analyze_image(path: str) -> str:
    lines = ["## Изображение", ""]
    h = _hashes(path)
    lines.append(f"Размер: {h['size']:,} байт  ·  SHA256: `{h['sha256'][:16]}…`")

    # OCR если доступно
    try:
        from core import vision_ocr
        text = vision_ocr.image_to_text(path) if hasattr(vision_ocr, "image_to_text") else ""
    except Exception:
        text = ""

    if text:
        lines.append("")
        lines.append("### Текст (OCR)")
        lines.append("```")
        lines.append(text[:2000])
        lines.append("```")
        lines.append("### IOC")
        lines.append(_ioc_block(text))
    else:
        lines.append("_OCR недоступен или текста нет_")

    return "\n".join(lines)


def analyze_bin(path: str) -> str:
    lines = ["## Бинарный файл (неизвестного типа)", ""]
    h = _hashes(path)
    lines.append(f"Размер: {h['size']:,} байт")
    lines.append(f"SHA256: `{h['sha256']}`")
    lines.append(_entropy_block(path))
    lines.append("")
    try:
        from core.secops import strings_extract
        s = strings_extract(path, min_len=6, max_results=300)
        lines.append("### IOC в strings")
        lines.append(_ioc_block(s))
    except Exception as e:
        lines.append(f"strings: {e}")
    return "\n".join(lines)


# ────────────────────────────────────────────────────────────
# Main entrypoint
# ────────────────────────────────────────────────────────────
def analyze_file(path: str, type_hint: Optional[str] = None) -> str:
    """
    Главная точка входа. Определяет тип файла и вызывает нужный анализатор.
    """
    if not os.path.isfile(path):
        return f"⚠ Файл не найден: `{path}`"

    t = type_hint or detect_type(path)

    header = f"# Анализ файла\n\n`{os.path.basename(path)}` ({t})\n\n---\n\n"

    if t == "pe":
        return header + analyze_pe(path)
    if t == "eml":
        return header + analyze_eml(path)
    if t == "pdf":
        return header + analyze_pdf(path)
    if t in ("docx", "xlsx", "ole"):
        return header + analyze_office(path, t)
    if t in ("pcap", "pcapng"):
        return header + analyze_pcap(path)
    if t == "code":
        return header + analyze_code(path)
    if t == "image":
        return header + analyze_image(path)
    if t == "text":
        return header + analyze_text(path)
    if t == "elf":
        return header + analyze_bin(path) + "\n\n_(ELF: для детального анализа поставь `radare2` или `ghidra`)_"

    return header + analyze_bin(path)


# ────────────────────────────────────────────────────────────
# Utility
# ────────────────────────────────────────────────────────────
def _has_bin(name: str) -> bool:
    import shutil
    return shutil.which(name) is not None


def _has_module(modname: str) -> bool:
    try:
        __import__(modname)
        return True
    except Exception:
        return False
