"""
core/triage.py — универсальный пайплайн обработки внешних сигналов.

Что приходит снаружи (через webhooks, file upload, voice):
  - SIEM alert (Splunk/QRadar/ELK)
  - Phishing email
  - Suspicious file
  - Voice memo

Что делает triage:
  1. Извлекает IOC (через secops.extract_iocs)
  2. Делает enrichment (если есть API keys — VT/AbuseIPDB; иначе MalwareBazaar/urlscan)
  3. Связывает с world_model (auto-watch, открывает incident если score высокий)
  4. Возвращает структурированный отчёт + verdict

Verdict: clean | suspicious | malicious | inconclusive
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

logger = logging.getLogger("triage")


# ────────────────────────────────────────────────────────────
# IOC enrichment
# ────────────────────────────────────────────────────────────
def enrich_ip(ip: str) -> dict:
    out = {"ip": ip}
    try:
        from core import secops
        if os.getenv("ABUSEIPDB_KEY"):
            out["abuseipdb"] = secops.abuseipdb_lookup(ip)
    except Exception as e:
        out["error"] = str(e)
    return out


def enrich_hash(h: str) -> dict:
    out = {"hash": h}
    try:
        from core import secops
        if os.getenv("VT_API_KEY"):
            out["virustotal"] = secops.vt_lookup(h)
        # MalwareBazaar — без ключа
        out["malwarebazaar"] = secops.mb_query(h)
    except Exception as e:
        out["error"] = str(e)
    return out


def enrich_url(url: str) -> dict:
    out = {"url": url}
    try:
        from core import secops
        if os.getenv("VT_API_KEY"):
            out["virustotal"] = secops.vt_lookup(url)
        # urlscan — без ключа, free
        out["urlscan"] = secops.urlscan_lookup(url)
    except Exception as e:
        out["error"] = str(e)
    return out


def enrich_domain(domain: str) -> dict:
    out = {"domain": domain}
    try:
        from core import secops
        if os.getenv("VT_API_KEY"):
            out["virustotal"] = secops.vt_lookup(domain)
    except Exception as e:
        out["error"] = str(e)
    return out


# ────────────────────────────────────────────────────────────
# Verdict — простая агрегация
# ────────────────────────────────────────────────────────────
def _scan_verdict(enrichments: list[dict]) -> tuple[str, list[str]]:
    """Возвращает (verdict, reasons)."""
    reasons = []
    bad = 0
    suspicious = 0
    inconclusive = True

    for e in enrichments:
        for key, val in e.items():
            if key in ("ip", "hash", "url", "domain", "error"):
                continue
            inconclusive = False
            text = str(val).lower()
            if "malicious" in text or "вреднос" in text:
                bad += 1
                reasons.append(f"{key} → malicious")
            elif "suspicious" in text or "подозрит" in text:
                suspicious += 1
                reasons.append(f"{key} → suspicious")

    if bad > 0:
        return "malicious", reasons
    if suspicious >= 2:
        return "malicious", reasons
    if suspicious == 1:
        return "suspicious", reasons
    if inconclusive:
        return "inconclusive", ["Нет данных от enrichment-источников"]
    return "clean", reasons


# ────────────────────────────────────────────────────────────
# Main pipelines
# ────────────────────────────────────────────────────────────
def triage_text(text: str, *, source: str = "manual",
                auto_watch: bool = True) -> dict:
    """
    Универсальный пайплайн: извлечь IOC → обогатить → вердикт.
    Возвращает dict, в котором уже всё есть для отчёта.
    """
    from core import secops

    iocs = secops.extract_iocs(text)
    enrichments = []

    # IP
    for ip in iocs.get("ipv4", [])[:5]:
        enrichments.append(enrich_ip(ip))
    # Hashes
    for h in (iocs.get("md5", []) + iocs.get("sha1", []) + iocs.get("sha256", []))[:5]:
        enrichments.append(enrich_hash(h))
    # URL
    for url in iocs.get("url", [])[:5]:
        enrichments.append(enrich_url(url))
    # Domain (только если нет такого URL уже)
    seen_in_urls = {url.split("/")[2] for url in iocs.get("url", []) if url.count("/") >= 2}
    for d in iocs.get("domain", [])[:5]:
        if d not in seen_in_urls:
            enrichments.append(enrich_domain(d))

    verdict, reasons = _scan_verdict(enrichments)

    # Auto-watch — добавить IOC в world_model
    if auto_watch:
        try:
            from core import world_model as wm
            wm.init_db()
            for ip in iocs.get("ipv4", []):
                wm.watch_ioc(ip, "ip", note=f"auto from {source}")
            for h in iocs.get("sha256", []):
                wm.watch_ioc(h, "sha256", note=f"auto from {source}")
            for h in iocs.get("md5", []):
                wm.watch_ioc(h, "md5", note=f"auto from {source}")
            for url in iocs.get("url", []):
                wm.watch_ioc(url, "url", note=f"auto from {source}")

            # Если verdict — malicious, открываем incident
            if verdict == "malicious":
                wm.open_incident(
                    f"[auto] {source} → malicious",
                    severity="high",
                    note=f"Reasons: {'; '.join(reasons[:5])}",
                )
        except Exception as e:
            logger.debug(f"world_model wire fail: {e}")

    return {
        "verdict": verdict,
        "reasons": reasons,
        "iocs": iocs,
        "enrichments": enrichments,
        "source": source,
        "at": time.time(),
    }


def triage_alert_markdown(alert_text: str, *, source: str = "siem") -> str:
    """Запускает triage и возвращает готовый markdown."""
    result = triage_text(alert_text, source=source)
    verdict = result["verdict"]
    iocs = result["iocs"]

    emoji = {"malicious": "🔴", "suspicious": "🟡", "clean": "🟢", "inconclusive": "⚪"}.get(verdict, "⚪")

    lines = [f"# {emoji} Triage: {verdict.upper()} (source: {source})", ""]
    if result["reasons"]:
        lines.append("**Причины:**")
        for r in result["reasons"][:5]:
            lines.append(f"- {r}")
        lines.append("")

    # IOC сводка
    ioc_count = sum(len(v) for v in iocs.values())
    lines.append(f"## IOC найдено: {ioc_count}")
    for k, v in iocs.items():
        if v:
            lines.append(f"- **{k}** ({len(v)}): " + ", ".join(f"`{x}`" for x in v[:5]))
    lines.append("")

    # Enrichment
    if result["enrichments"]:
        lines.append(f"## Enrichment ({len(result['enrichments'])})")
        for e in result["enrichments"][:5]:
            key = e.get("ip") or e.get("hash") or e.get("url") or e.get("domain") or "?"
            lines.append(f"### `{key}`")
            for k, v in e.items():
                if k in ("ip", "hash", "url", "domain"):
                    continue
                vs = str(v)
                if len(vs) > 300:
                    vs = vs[:300] + "…"
                lines.append(f"- **{k}**: {vs}")
            lines.append("")

    return "\n".join(lines)
