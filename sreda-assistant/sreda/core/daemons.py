"""
core/daemons.py — проактивные фоновые мониторы Среды (Improvement Pack v5).

Среда работает, пока ты спишь. Лёгкие демоны крутятся в фоне, замечают важное
и шлют пуш (через core.push_notify), а заметное — кладут в очередь задач
(core.orchestrator) на проработку.

Встроенные мониторы (все опциональны, включаются env-флагами):
  • sites   — раз в N часов прогоняет твои сайты через web_qa.crawl, пушит при поломках
  • news    — следит за свежими заголовками (world_feed), пушит сводку утром
  • profile — раз в день пересобирает профиль (profile_engine)

Список сайтов: env SREDA_WATCH_SITES="https://a.com;https://b.com".
Тяжёлого ничего: всё на requests/RSS, без браузера.
"""

from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger("Daemons")

WATCH_SITES = [s.strip() for s in os.getenv("SREDA_WATCH_SITES", "").split(";") if s.strip()]
SITES_EVERY_H = int(os.getenv("SREDA_DAEMON_SITES_H", "6"))
NEWS_EVERY_H = int(os.getenv("SREDA_DAEMON_NEWS_H", "12"))
PROFILE_EVERY_H = int(os.getenv("SREDA_DAEMON_PROFILE_H", "24"))

_RUNNING = {"sites": False, "news": False, "profile": False}


def _push(title, body):
    try:
        from core import push_notify
        push_notify.send(title, body)
    except Exception as e:
        logger.debug(f"daemon push fail: {e}")


def _sites_loop():
    from core import web_qa
    while True:
        for url in WATCH_SITES:
            try:
                r = web_qa.crawl(url, max_pages=15)
                broken = r.get("broken") or []
                if broken:
                    _push(f"⚠️ {url}", f"Битых ссылок: {len(broken)} (первая: {broken[0].get('url')})")
            except Exception as e:
                logger.debug(f"sites daemon fail {url}: {e}")
        time.sleep(max(3600, SITES_EVERY_H * 3600))


def _news_loop():
    from core.world_feed import world_feed
    while True:
        time.sleep(max(3600, NEWS_EVERY_H * 3600))
        try:
            brief = world_feed.brief(limit=5)
            _push("Свежее в мире", brief[:300])
        except Exception as e:
            logger.debug(f"news daemon fail: {e}")


def _profile_loop():
    from core import profile_engine
    while True:
        time.sleep(max(3600, PROFILE_EVERY_H * 3600))
        try:
            profile_engine.rebuild()
        except Exception as e:
            logger.debug(f"profile daemon fail: {e}")


def start() -> str:
    started = []
    if WATCH_SITES and not _RUNNING["sites"]:
        threading.Thread(target=_sites_loop, daemon=True, name="sreda-d-sites").start()
        _RUNNING["sites"] = True; started.append(f"sites({len(WATCH_SITES)})")
    if os.getenv("SREDA_DAEMON_NEWS", "0") == "1" and not _RUNNING["news"]:
        threading.Thread(target=_news_loop, daemon=True, name="sreda-d-news").start()
        _RUNNING["news"] = True; started.append("news")
    if os.getenv("SREDA_DAEMON_PROFILE", "1") == "1" and not _RUNNING["profile"]:
        threading.Thread(target=_profile_loop, daemon=True, name="sreda-d-profile").start()
        _RUNNING["profile"] = True; started.append("profile")
    return "daemons: " + (", ".join(started) if started else "ничего не включено")


def status() -> dict:
    return {"running": {k: v for k, v in _RUNNING.items()}, "watch_sites": WATCH_SITES}
