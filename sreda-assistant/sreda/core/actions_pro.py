"""
Расширения для actions.py — новые действия JARVIS-уровня.

Подключается монкей-патчем в app.py при старте:
    from core.actions_pro import install_pro_actions
    install_pro_actions()

После этого dispatcher в core.actions.execute_action знает новые
имена действий: nmap_scan, http_recon, browser_open, tg_send_message и т.д.
"""
import logging
from typing import Any

logger = logging.getLogger("ActionsPro")


# Регистрация новых действий: имя → функция (принимает **kwargs)
PRO_ACTIONS: dict[str, Any] = {}


def register(name: str):
    def deco(fn):
        PRO_ACTIONS[name] = fn
        return fn
    return deco


# ============================================================
# Security actions
# ============================================================
@register("nmap_scan")
def _nmap_scan(**kw):
    from core.security import nmap_scan
    return nmap_scan(kw.get("target", ""), fast=kw.get("fast", True), top_ports=kw.get("top_ports", 1000))


@register("http_recon")
def _http_recon(**kw):
    from core.security import http_recon
    return http_recon(kw.get("url", ""))


@register("search_cve")
def _search_cve(**kw):
    from core.security import search_cve
    return search_cve(kw.get("query", ""), max_results=kw.get("max_results", 5))


@register("ssl_audit")
def _ssl_audit(**kw):
    from core.security import ssl_audit
    return ssl_audit(kw.get("host", ""), port=kw.get("port", 443))


@register("subdomain_enum")
def _subdomain_enum(**kw):
    from core.security import subdomain_enum
    return subdomain_enum(kw.get("domain", ""))


@register("identify_hash")
def _identify_hash(**kw):
    from core.security import identify_hash
    return identify_hash(kw.get("hash_str", ""))


@register("decode_payload")
def _decode_payload(**kw):
    from core.security import decode_payload
    return decode_payload(kw.get("text", ""), kind=kw.get("kind", "auto"))


# ============================================================
# Browser actions (Playwright)
# ============================================================
@register("browser_open")
def _browser_open(**kw):
    from core.browser_agent import browser_open
    return browser_open(kw.get("url", ""))


@register("browser_extract")
def _browser_extract(**kw):
    from core.browser_agent import browser_extract
    return browser_extract(kw.get("url", ""), instruction=kw.get("instruction", "Весь видимый текст"))


@register("browser_click")
def _browser_click(**kw):
    from core.browser_agent import browser_click
    return browser_click(kw.get("selector", ""))


@register("browser_fill")
def _browser_fill(**kw):
    from core.browser_agent import browser_fill
    return browser_fill(kw.get("selector", ""), text=kw.get("text", ""))


@register("browser_screenshot")
def _browser_screenshot(**kw):
    from core.browser_agent import browser_screenshot
    return browser_screenshot(path=kw.get("path"))


# ============================================================
# Telegram actions
# ============================================================
@register("tg_send_message")
def _tg_send(**kw):
    from core.telegram_agent import tg_send_message
    return tg_send_message(kw.get("target", ""), kw.get("text", ""))


@register("tg_read_chat")
def _tg_read(**kw):
    from core.telegram_agent import tg_read_chat
    return tg_read_chat(kw.get("target", ""), limit=kw.get("limit", 20))


@register("tg_search_messages")
def _tg_search(**kw):
    from core.telegram_agent import tg_search_messages
    return tg_search_messages(kw.get("query", ""), target=kw.get("target"), limit=kw.get("limit", 20))


@register("tg_list_dialogs")
def _tg_dialogs(**kw):
    from core.telegram_agent import tg_list_dialogs
    return tg_list_dialogs(limit=kw.get("limit", 30))


# ============================================================
# Phone Termux actions (расширенные)
# ============================================================
@register("phone_termux_battery")
def _ptb(**kw):
    from core.phone_termux import phone_battery
    return phone_battery()


@register("phone_termux_sms")
def _pts(**kw):
    from core.phone_termux import phone_send_sms
    return phone_send_sms(kw.get("number", ""), kw.get("text", ""))


@register("phone_termux_notify")
def _ptn(**kw):
    from core.phone_termux import phone_notification
    return phone_notification(kw.get("title", ""), body=kw.get("body", ""))


@register("phone_termux_speak")
def _ptspeak(**kw):
    from core.phone_termux import phone_speak
    return phone_speak(kw.get("text", ""), lang=kw.get("lang", "ru"))


@register("phone_termux_location")
def _ptloc(**kw):
    from core.phone_termux import phone_location
    return phone_location()


@register("phone_termux_photo")
def _ptphoto(**kw):
    from core.phone_termux import phone_camera_photo
    return phone_camera_photo()


@register("phone_termux_torch")
def _pttorch(**kw):
    from core.phone_termux import phone_torch
    return phone_torch(on=kw.get("on", True))


@register("phone_termux_contacts")
def _ptcont(**kw):
    from core.phone_termux import phone_contacts
    return phone_contacts()


@register("phone_termux_inbox")
def _ptinbox(**kw):
    from core.phone_termux import phone_sms_inbox
    return phone_sms_inbox(limit=kw.get("limit", 10))


@register("phone_termux_url")
def _pturl(**kw):
    from core.phone_termux import phone_open_url
    return phone_open_url(kw.get("url", ""))


@register("phone_termux_status")
def _ptstatus(**kw):
    from core.phone_termux import phone_status
    return phone_status()


# ============================================================
# Web search pro (заменяет старый web_search)
# ============================================================
@register("web_search_pro")
def _websp(**kw):
    from core.search_pro import search_web
    return search_web(kw.get("query", ""), max_results=kw.get("max_results", 5), deep=kw.get("deep", False))


@register("web_news")
def _webnews(**kw):
    from core.search_pro import search_news
    return search_news(kw.get("query", ""), max_results=kw.get("max_results", 5))


@register("summarize_url_pro")
def _sumurl(**kw):
    from core.search_pro import summarize_url
    return summarize_url(kw.get("url", ""))


# ============================================================
# Memory / Reflection / Mind status
# ============================================================
@register("memory_recall")
def _mem_recall(**kw):
    from core.memory_vector import recall
    hits = recall(kw.get("query", ""), top_k=kw.get("top_k", 5))
    if not hits:
        return "(ничего не вспомнила)"
    return "\n".join(
        f"• [{h['metadata'].get('date','?')}] {h['metadata'].get('role','?')}: {h['content'][:300]}"
        for h in hits
    )


@register("reflect_now")
def _reflect(**kw):
    from core.reflection import reflect_now
    res = reflect_now(hours=kw.get("hours", 24))
    return f"🧠 Рефлексия: уроков {res.get('lessons', 0)}, фактов {res.get('facts', 0)}.\nРезюме: {res.get('summary','')}"


@register("mind_status")
def _mind_status(**kw):
    from core import cognitive_budget
    from core.memory import get_recent_messages, get_all_facts
    from core.patterns import get_patterns
    from core import reflection
    user_message = kw.get("query", "") or kw.get("user_message", "")
    recent = get_recent_messages(limit=int(kw.get("limit", 8)))
    facts = get_all_facts()
    patterns = get_patterns()
    try:
        lessons = reflection.load_recent_lessons(max_chars=1000)
    except Exception:
        lessons = []
    snapshot = cognitive_budget.status_snapshot(
        user_message=user_message,
        recent_messages=recent,
        facts=facts,
        patterns=patterns,
        lessons=lessons,
    )
    return (
        f"mode={snapshot['mode']} ({snapshot['reason']}, conf={snapshot['confidence']})\n"
        f"focus={snapshot['focus']}\n"
        f"facts={snapshot['facts_count']} patterns={snapshot['patterns_count']} lessons={snapshot['lessons_count']}\n"
        f"memory={snapshot.get('memory', {})}\n"
        f"feedback={snapshot.get('feedback', {})}"
    )


@register("thread_status")
def _thread_status(**kw):
    from core import thread_memory
    query = kw.get("query", "")
    status = thread_memory.status()
    digest = thread_memory.digest(max_chars=1000)
    return (
        f"summary={status.get('summary','')}\n"
        f"open_loops={status.get('open_loops_count', 0)}\n"
        f"turns={status.get('total_turns', 0)} user={status.get('user_turns', 0)} assistant={status.get('assistant_turns', 0)}\n"
        f"digest={digest}"
    )


@register("improvement_backlog")
def _improvement_backlog(**kw):
    from core import thread_memory
    from core import learning
    recent_fails = learning.recent_failures(limit=int(kw.get("limit", 5)))
    summary = thread_memory.digest(max_chars=900)
    items = ["🧩 Ближайшие улучшения:"]
    if summary:
        items.append("- Текущее состояние потока: " + summary.replace("\n", " | "))
    for f in recent_fails:
        items.append(f"- {f['action_name']} [{f['error_kind'] or 'unknown'}] → {f['error_text'][:140]}")
    if len(items) == 1:
        items.append("- Явных хвостов нет; можно усиливать планирование, память и self-heal.")
    return "\n".join(items)


@register("failure_status")
def _failure_status(**kw):
    from core import learning
    stats = learning.failure_stats()
    rows = learning.recent_failures(limit=int(kw.get("limit", 5)))
    lines = [f"failures={stats}"]
    for r in rows:
        lines.append(
            f"- {r['action_name']} [{r['error_kind'] or 'unknown'}] healed={r['healed']}: {r['error_text'][:180]}"
        )
    return "\n".join(lines)


@register("self_upgrade_next")
def _self_upgrade_next(**kw):
    """Compact roadmap of the next strongest upgrades for the agent."""
    from core import learning
    stats = learning.failure_stats()
    lessons = learning.top_lessons(limit=3)
    parts = ["Следующий лучший пакет улучшений:"]
    if stats.get("total", 0) == 0:
        parts.append("- Нужен сбор failure data: логировать каждый сбой действий.")
        parts.append("- Усилить memory recall и рефлексию на длинных тредах.")
        parts.append("- Добавить отдельный summary layer для длинных диалогов.")
    else:
        parts.append("- Починить самые частые ошибки по `failure_stats.by_kind`.")
        parts.append("- Усилить planner_repair для step-fail сценариев.")
        parts.append("- Добавить авто-выбор между fast/deep/planner на основе `mind_status`.")
    if lessons:
        parts.append("- Подтянуть стиль ответов под свежие уроки:")
        for l in lessons:
            parts.append(f"  • {l.get('situation','?')} → {l.get('fix','?')}")
    return "\n".join(parts)


# ============================================================
# Planner
# ============================================================
@register("plan_and_execute")
def _planex(**kw):
    """Сложный запрос → план → последовательное выполнение."""
    from core.planner import make_plan, execute_plan
    from core.actions import execute_action
    user_req = kw.get("user_request", "")
    plan = make_plan(user_req)
    if not plan.get("steps"):
        return f"План пустой: {plan.get('error', 'unknown')}"

    progress = []

    def _disp(action, **args):
        return execute_action(action, **args)

    def _on(sid, status, msg):
        progress.append(f"[{sid}] {status}: {msg[:120]}")

    result = execute_plan(plan, _disp, on_progress=_on)
    out = [f"🎯 Цель: {plan.get('goal')}", "", "Шаги:"]
    out += progress
    out.append("")
    out.append(f"Итог: {result.get('final', '?')}")
    return "\n".join(out)


# ============================================================
# Установка — monkey-patch dispatcher
# ============================================================
def install_pro_actions():
    """Подменяет execute_action чтобы он сначала проверял PRO_ACTIONS."""
    from core import actions as base_actions

    original = base_actions.execute_action

    def patched(action_name: str, **kwargs):
        # Skills: skill:<name>
        if action_name.startswith("skill:"):
            try:
                return _skill_dispatch(action_name, **kwargs)
            except Exception as e:
                logger.error(f"skill {action_name} failed: {e}")
                return f"Ошибка скилла '{action_name}': {e}"
        fn = PRO_ACTIONS.get(action_name)
        if fn is not None:
            try:
                return fn(**kwargs)
            except Exception as e:
                logger.error(f"pro action {action_name} failed: {e}")
                return f"Ошибка действия '{action_name}': {e}"
        return original(action_name, **kwargs)

    base_actions.execute_action = patched
    logger.info(f"Installed {len(PRO_ACTIONS)} pro actions: {list(PRO_ACTIONS.keys())}")


# ============================================================
# Giant-tier: Computer Use
# ============================================================
@register("describe_screen")
def _describe_screen(**kw):
    from core.computer_use import describe_screen
    return describe_screen(kw.get("question", "Опиши что на экране"))


@register("computer_task")
def _computer_task(**kw):
    from core.computer_use import computer_task
    return computer_task(
        kw.get("goal", ""),
        max_steps=int(kw.get("max_steps", 8)),
        dry_run=bool(kw.get("dry_run", True)),
    )


@register("click_at")
def _click_at(**kw):
    from core.computer_use import click
    return click(int(kw.get("x", 0)), int(kw.get("y", 0)),
                  button=kw.get("button", "left"),
                  clicks=int(kw.get("clicks", 1)),
                  confirm=bool(kw.get("dry_run", False)))


@register("type_at")
def _type_at(**kw):
    from core.computer_use import type_text
    return type_text(kw.get("text", ""), confirm=bool(kw.get("dry_run", False)))


# ============================================================
# Knowledge Graph
# ============================================================
@register("kg_extract")
def _kg_extract(**kw):
    from core.knowledge_graph import extract_and_save
    return str(extract_and_save(kw.get("text", ""), source=kw.get("source", "chat")))


@register("kg_find")
def _kg_find(**kw):
    from core.knowledge_graph import find_entity
    import json as _json
    return _json.dumps(find_entity(kw.get("name", "")), ensure_ascii=False)


@register("kg_neighbors")
def _kg_neighbors(**kw):
    from core.knowledge_graph import neighbors
    import json as _json
    return _json.dumps(neighbors(kw.get("name", ""), depth=int(kw.get("depth", 1))), ensure_ascii=False)


@register("kg_query")
def _kg_query(**kw):
    from core.knowledge_graph import graph_query
    return graph_query(kw.get("question", ""))


@register("kg_stats")
def _kg_stats(**kw):
    from core.knowledge_graph import kg_stats
    import json as _json
    return _json.dumps(kg_stats(), ensure_ascii=False)


# ============================================================
# Coding Agent
# ============================================================
@register("code_search")
def _code_search(**kw):
    from core.coding_agent import search_code
    import json as _json
    return _json.dumps(search_code(kw.get("query", ""),
                                     repo=kw.get("repo", ""),
                                     file_glob=kw.get("glob", "*.py")), ensure_ascii=False)


@register("code_read")
def _code_read(**kw):
    from core.coding_agent import read_code
    return read_code(kw.get("path", ""), repo=kw.get("repo", ""))


@register("code_replace")
def _code_replace(**kw):
    from core.coding_agent import replace_block
    return replace_block(kw.get("path", ""), kw.get("old", ""), kw.get("new", ""),
                          repo=kw.get("repo", ""))


@register("code_test")
def _code_test(**kw):
    from core.coding_agent import run_tests
    import json as _json
    return _json.dumps(run_tests(repo=kw.get("repo", "")), ensure_ascii=False)


@register("code_autofix")
def _code_autofix(**kw):
    from core.coding_agent import autopatch_from_error
    return autopatch_from_error(kw.get("error_log", ""), hint=kw.get("hint", ""),
                                  repo=kw.get("repo", ""))


@register("code_self_improve")
def _code_self_improve(**kw):
    from core.coding_agent import self_improve_from_log
    return self_improve_from_log()


# ============================================================
# Proactive
# ============================================================
@register("proactive_pending")
def _prop(**kw):
    from core.proactive import pending
    import json as _json
    return _json.dumps(pending(), ensure_ascii=False)


@register("proactive_mark")
def _prom(**kw):
    from core.proactive import mark
    return mark(int(kw.get("id", 0)), kw.get("status", "done"))


@register("proactive_think_now")
def _pron(**kw):
    from core.proactive import think_once
    import json as _json
    return _json.dumps(think_once(), ensure_ascii=False)


# ============================================================
# Document Index
# ============================================================
@register("docs_index")
def _di_index(**kw):
    from core.doc_index import index_paths
    paths = kw.get("paths")
    if isinstance(paths, str):
        paths = [p.strip() for p in paths.split(";") if p.strip()]
    import json as _json
    return _json.dumps(index_paths(paths=paths, max_files=int(kw.get("max_files", 5000))),
                        ensure_ascii=False)


@register("docs_search")
def _di_search(**kw):
    from core.doc_index import docs_search
    import json as _json
    return _json.dumps(docs_search(kw.get("query", ""), k=int(kw.get("k", 5))),
                        ensure_ascii=False)


@register("docs_stats")
def _di_stats(**kw):
    from core.doc_index import docs_stats
    import json as _json
    return _json.dumps(docs_stats(), ensure_ascii=False)


# ============================================================
# Workflows
# ============================================================
@register("workflow_run")
def _wf_run(**kw):
    from core.workflow import run_by_name
    import json as _json
    return _json.dumps(run_by_name(kw.get("name", "")), ensure_ascii=False)


@register("workflow_list")
def _wf_list(**kw):
    from core.workflow import discover
    import json as _json
    return _json.dumps([{"name": w["name"], "trigger": w.get("trigger", {})}
                          for w in discover()], ensure_ascii=False)


# ============================================================
# Wake word
# ============================================================
@register("wake_start")
def _wake_start(**kw):
    from core.wake_word import start
    def _cb(kw_text):
        try:
            from core.brain import process_message
            process_message("[wake] активирована голосом: " + kw_text)
        except Exception:
            pass
    return start(_cb)


@register("wake_stop")
def _wake_stop(**kw):
    from core.wake_word import stop
    return stop()


# ============================================================
# Skills — универсальный диспатч skill:<name>
# ============================================================
def _skill_dispatch(action_name: str, **kw):
    """Вызывается из install_pro_actions если action_name начинается с 'skill:'."""
    from core import skills
    name = action_name.split(":", 1)[1]
    return skills.call(name, kw)


# ============================================================
# Telegram Control / Style / Morning / Post writer
# ============================================================
@register("tg_join_channel")
def _tg_join(**kw):
    from core.telegram_agent import tg_join_channel
    return tg_join_channel(kw.get("url", ""))


@register("tg_send_file")
def _tg_send_file(**kw):
    from core.telegram_agent import tg_send_file
    return tg_send_file(
        kw.get("target", "me"),
        kw.get("file_path", ""),
        kw.get("caption", "")
    )


@register("tg_morning_send")
def _tg_morn_send(**kw):
    from core.tg_morning import send_morning_brief_now
    return send_morning_brief_now()


@register("tg_morning_update")
def _tg_morn_update(**kw):
    from core.tg_morning import update_morning_brief
    return update_morning_brief()


@register("tg_morning_state")
def _tg_morn_state(**kw):
    from core.tg_morning import _load_state
    import json
    return json.dumps(_load_state(), ensure_ascii=False, indent=2) or "(пусто)"


@register("tg_style_refresh")
def _tg_style_refresh(**kw):
    from core.tg_style import tg_style_refresh
    return tg_style_refresh(int(kw.get("limit_per_channel", 200)))


@register("tg_style_stats")
def _tg_style_stats(**kw):
    from core.tg_style import tg_style_stats
    return tg_style_stats()


@register("post_write")
def _post_write(**kw):
    from core.post_writer import write_post
    return write_post(
        kw.get("topic", ""),
        category=kw.get("category"),
        length_hint=kw.get("length_hint", "средний"),
        extra_brief=kw.get("extra_brief", ""),
    )


@register("post_publish")
def _post_publish(**kw):
    from core.post_writer import write_post_and_publish
    return write_post_and_publish(
        kw.get("topic", ""),
        target_url=kw.get("target_url") or kw.get("target") or "",
        category=kw.get("category"),
        length_hint=kw.get("length_hint", "средний"),
        dry_run=bool(kw.get("dry_run", True)),
    )


@register("tg_control_status")
def _tg_ctl_status(**kw):
    from core import tg_control
    from config import TG_CONTROL_ENABLED, TG_CONTROL_CHAT
    return (f"TG control enabled={TG_CONTROL_ENABLED}, "
            f"chat={TG_CONTROL_CHAT}, "
            f"started={tg_control._started}, "
            f"self_ids tracked={len(tg_control._self_ids)}")
# ============================================================
# PRO PACK — Coding/Surfing/Parsing
# ============================================================

# --- Coding ---
@register("code_plan_and_edit")
def _code_plan_edit(**kw):
    from core.pro.coding_agent_pro import plan_and_edit
    return plan_and_edit(
        kw.get("goal", ""),
        hint_files=kw.get("hint_files", []) or [],
        max_retries=int(kw.get("max_retries", 2)),
    )

@register("code_symbols")
def _code_symbols(**kw):
    from core.pro.tree_sitter_nav import list_symbols, ast_summary
    p = kw.get("path", "")
    return ast_summary(p)

@register("code_find_def")
def _code_find_def(**kw):
    from core.pro.tree_sitter_nav import find_definitions
    import json as _j
    return _j.dumps(find_definitions(kw.get("symbol", "")), ensure_ascii=False, indent=2)

@register("code_find_refs")
def _code_find_refs(**kw):
    from core.pro.tree_sitter_nav import find_references
    import json as _j
    return _j.dumps(find_references(kw.get("symbol", ""))[:50], ensure_ascii=False, indent=2)

@register("repl_exec")
def _repl_exec(**kw):
    from core.pro.repl_kernel import repl_exec
    return repl_exec(kw.get("code", ""), timeout=float(kw.get("timeout", 15)))

@register("repl_vars")
def _repl_vars(**kw):
    from core.pro.repl_kernel import repl_vars
    return ", ".join(repl_vars()) or "(пусто)"

@register("repl_reset")
def _repl_reset(**kw):
    from core.pro.repl_kernel import repl_reset
    return repl_reset()

@register("code_review_diff")
def _code_rev_diff(**kw):
    from core.pro.code_review import review_diff
    return review_diff(kw.get("diff", ""))

@register("code_review_commit")
def _code_rev_commit(**kw):
    from core.pro.code_review import review_commit
    return review_commit(kw.get("rev", "HEAD"), cwd=kw.get("cwd"))

@register("bug_localize")
def _bug_loc(**kw):
    from core.pro.bug_localizer import localize, localize_last_error
    if kw.get("from_log"):
        return localize_last_error()
    return localize(kw.get("traceback", ""))

# --- Surfing ---
@register("browse_vision")
def _browse_vision(**kw):
    from core.pro.browser_pro import browse_vision
    return browse_vision(kw.get("url", ""), kw.get("goal", ""),
                          max_steps=int(kw.get("max_steps", 8)))

@register("parallel_research")
def _par_research(**kw):
    from core.pro.browser_pro import parallel_research
    return parallel_research(kw.get("query", ""), kw.get("urls", []) or [])

@register("smart_wait")
def _smart_wait(**kw):
    from core.pro.browser_pro import smart_wait
    return smart_wait(kw.get("condition", ""), int(kw.get("max_wait", 20)))

@register("browse_stealth")
def _stealth(**kw):
    from core.pro.browser_stealth import open_stealth
    return open_stealth(kw.get("url", ""), headless=bool(kw.get("headless", False)))

@register("use_real_chrome")
def _real_chrome(**kw):
    from core.pro.browser_stealth import use_real_chrome
    return use_real_chrome(kw.get("profile_path"))

@register("stealth_test")
def _stealth_test(**kw):
    from core.pro.browser_stealth import test_stealth
    return test_stealth()

@register("web_watch_add")
def _web_watch_add(**kw):
    from core.pro.web_monitor import add_watch
    return add_watch(kw.get("url", ""), kind=kw.get("kind", "page"),
                     selector=kw.get("selector"), interval_min=int(kw.get("interval_min", 30)),
                     label=kw.get("label", ""))

@register("web_watch_list")
def _web_watch_list(**kw):
    from core.pro.web_monitor import list_watches
    import json as _j
    return _j.dumps(list_watches(), ensure_ascii=False, indent=2)

@register("web_watch_check_all")
def _web_watch_check_all(**kw):
    from core.pro.web_monitor import check_all
    return check_all()

@register("wayback_snapshot")
def _wb_snap(**kw):
    from core.pro.wayback import wayback_snapshot
    return wayback_snapshot(kw.get("url", ""), kw.get("when"))

@register("wayback_history")
def _wb_hist(**kw):
    from core.pro.wayback import wayback_history
    import json as _j
    return _j.dumps(wayback_history(kw.get("url", ""), int(kw.get("limit", 10))),
                    ensure_ascii=False, indent=2)

@register("wayback_diff")
def _wb_diff(**kw):
    from core.pro.wayback import wayback_diff
    return wayback_diff(kw.get("url", ""), kw.get("year1", ""), kw.get("year2"))

# --- Parsing ---
@register("extract")
def _extract(**kw):
    from core.pro.extractor import extract
    import json as _j
    res = extract(kw.get("schema", {}), kw.get("source", ""),
                  source_kind=kw.get("source_kind", "text"))
    return _j.dumps(res, ensure_ascii=False, indent=2)

@register("tables_from_file")
def _tbl_file(**kw):
    from core.pro.table_extractor import tables_from_file, tables_to_markdown
    return tables_to_markdown(tables_from_file(kw.get("path", "")))

@register("tables_from_url")
def _tbl_url(**kw):
    from core.pro.table_extractor import tables_from_url, tables_to_markdown
    return tables_to_markdown(tables_from_url(kw.get("url", "")))

@register("finance_import_statement")
def _fin_imp(**kw):
    from core.pro.finance_parser import parse_statement
    return parse_statement(kw.get("path", ""))

@register("finance_sms")
def _fin_sms(**kw):
    from core.pro.finance_parser import parse_bank_sms
    import json as _j
    tx = parse_bank_sms(kw.get("text", ""))
    return _j.dumps(tx, ensure_ascii=False, indent=2) if tx else "Не распарсил"

@register("finance_receipt")
def _fin_rec(**kw):
    from core.pro.finance_parser import parse_receipt_image
    import json as _j
    return _j.dumps(parse_receipt_image(kw.get("path", "")), ensure_ascii=False, indent=2)

@register("finance_summary")
def _fin_sum(**kw):
    from core.pro.finance_parser import summary
    return summary(kw.get("month"))

@register("transcribe_media")
def _tr_media(**kw):
    from core.pro.transcript_extractor import transcribe_media
    import json as _j
    r = transcribe_media(kw.get("path", ""), kw.get("lang", "ru"))
    if r.get("error"): return r["error"]
    return f"Длительность: {r['duration']:.0f}с\n\n{r['text'][:2000]}..."

@register("video_summary")
def _vid_sum(**kw):
    from core.pro.transcript_extractor import summarize_video
    return summarize_video(kw.get("path", ""))

@register("video_qa")
def _vid_qa(**kw):
    from core.pro.transcript_extractor import qa_over_transcript
    return qa_over_transcript(kw.get("path", ""), kw.get("question", ""))

@register("youtube_transcript")
def _yt_tr(**kw):
    from core.pro.transcript_extractor import youtube_transcript
    return youtube_transcript(kw.get("url", ""), kw.get("lang", "ru"))

@register("arxiv_search")
def _arx_search(**kw):
    from core.pro.arxiv_lookup import arxiv_search
    import json as _j
    return _j.dumps(arxiv_search(kw.get("query", ""), int(kw.get("limit", 10))),
                    ensure_ascii=False, indent=2)

@register("arxiv_summary")
def _arx_sum(**kw):
    from core.pro.arxiv_lookup import paper_summarize
    return paper_summarize(kw.get("arxiv_id", ""))

@register("semantic_scholar")
def _ss(**kw):
    from core.pro.arxiv_lookup import semantic_scholar
    import json as _j
    return _j.dumps(semantic_scholar(kw.get("query", ""), int(kw.get("limit", 10))),
                    ensure_ascii=False, indent=2)


# ============================================================
# Project Builder — Среда строит проекты с нуля
# ============================================================
@register("project_create")
def _project_create(**kw):
    from core.project_builder import project_create
    req = kw.get("request", "") or kw.get("description", "")
    if not req:
        return "Нужно описать что построить (поле 'request')"
    res = project_create(
        request=req,
        name=kw.get("name"),
        stack=kw.get("stack"),
        auto_run=bool(kw.get("auto_run", True)),
    )
    if not res.get("ok"):
        return f"❌ {res.get('error','неизвестная ошибка')}"
    msg = [f"🛠 Проект '{res['name']}' создан (стек {res.get('stack')})"]
    if res.get("url"):
        msg.append(f"🌐 запущен на {res['url']}")
    elif res.get("running"):
        msg.append("✅ запущен (URL пока не определён)")
    elif res.get("run_error"):
        msg.append(f"⚠ запустить не вышло: {res['run_error']}")
    msg.append(f"📁 {res.get('path')}")
    return "\n".join(msg)


@register("project_run")
def _project_run(**kw):
    from core.project_builder import project_run
    name = kw.get("name", "")
    if not name:
        return "Нужно имя проекта"
    res = project_run(name)
    if not res.get("ok"):
        return f"❌ {res.get('error','не удалось запустить')}"
    if res.get("already_running"):
        return f"Уже работает на {res.get('url') or '(URL не определён)'}"
    return f"🌐 {name} поднялся на {res.get('url') or '(URL не определён)'}"


@register("project_stop")
def _project_stop(**kw):
    from core.project_builder import project_stop
    name = kw.get("name", "")
    res = project_stop(name)
    return "⏹ остановлен" if res.get("ok") else f"❌ {res.get('error')}"


@register("project_status")
def _project_status(**kw):
    from core.project_builder import project_status
    import json as _j
    return _j.dumps(project_status(kw.get("name", "")), ensure_ascii=False, indent=2)


@register("project_list")
def _project_list(**kw):
    from core.project_builder import project_list
    items = project_list()
    if not items:
        return "Проектов пока нет."
    lines = []
    for it in items:
        mark = "▶" if it["running"] else "·"
        url = f" → {it['url']}" if it.get("url") else ""
        lines.append(f"{mark} {it['name']}{url}")
    return "\n".join(lines)


@register("project_open")
def _project_open(**kw):
    from core.project_builder import project_open
    res = project_open(kw.get("name", ""))
    return f"🌐 открыла {res.get('url')}" if res.get("ok") else f"❌ {res.get('error')}"


# ============================================================
# Browser Live — Среда кликает в браузере во время звонка
# ============================================================
@register("browser_live_start")
def _bl_start(**kw):
    from core import browser_live as bl
    r = bl.start()
    return ("✅ Браузер-режим включён." if r.get("ok") else f"❌ {r.get('error')}")


@register("browser_live_stop")
def _bl_stop(**kw):
    from core import browser_live as bl
    return bl.stop()


@register("browser_navigate")
def _bl_navigate(**kw):
    from core import browser_live as bl
    return bl.navigate(kw.get("url", ""))


@register("browser_click_ref")
def _bl_click_ref(**kw):
    from core import browser_live as bl
    return bl.click_ref(kw.get("ref", kw.get("selector", "")))


@register("browser_type_ref")
def _bl_type_ref(**kw):
    from core import browser_live as bl
    return bl.type_ref(
        kw.get("ref", kw.get("selector", "")),
        kw.get("text", ""),
        press_enter=bool(kw.get("press_enter", False)),
    )


@register("browser_press")
def _bl_press(**kw):
    from core import browser_live as bl
    return bl.press_key(kw.get("key", ""))


@register("browser_scroll")
def _bl_scroll(**kw):
    from core import browser_live as bl
    direction = kw.get("direction", "down")
    amount = int(kw.get("amount", kw.get("dy", 600)))
    dy = -abs(amount) if direction in ("up", "вверх") else abs(amount)
    return bl.scroll(dy)


@register("browser_back")
def _bl_back(**kw):
    from core import browser_live as bl
    return bl.go_back()


@register("browser_forward")
def _bl_forward(**kw):
    from core import browser_live as bl
    return bl.go_forward()


@register("browser_snapshot")
def _bl_snapshot(**kw):
    from core import browser_agent as ba
    snap = ba.snapshot()
    if "error" in snap:
        return snap["error"]
    return f"URL: {snap['url']}\n{snap['title']}\n{snap['elements_text']}"


# ============================================================
# Skill Self-Authoring + Learning admin actions
# ============================================================
@register("propose_skills_from_habits")
def _propose_skills_from_habits(**kw):
    from core import skill_authoring
    min_conf = float(kw.get("min_confidence", 0.7))
    n = int(kw.get("max", 3))
    res = skill_authoring.propose_from_habits(min_confidence=min_conf, max_proposals=n)
    if not res:
        return "Среда не нашла подходящих привычек для оформления в скиллы."
    lines = ["Создала скиллов: " + str(len([r for r in res if r.get('status') == 'created']))]
    for r in res:
        if r.get("status") == "created":
            lines.append(f"  - {r['skill_name']}: {r.get('description','')}")
    return "\n".join(lines)


@register("reject_skill")
def _reject_skill(**kw):
    from core import skill_authoring
    name = kw.get("name", "")
    if not name:
        return "укажи name скилла"
    ok = skill_authoring.reject_skill(name)
    return f"Удалён: {name}" if ok else f"Не удалось удалить {name}"


@register("list_lessons")
def _list_lessons(**kw):
    from core import learning
    rows = learning.list_lessons(limit=int(kw.get("limit", 20)))
    if not rows:
        return "Уроков пока нет."
    return "\n".join(
        f"#{r['id']} ({r['weight']:.1f}): {r['situation']} → {r['fix']}"
        for r in rows
    )


@register("feedback_stats")
def _feedback_stats(**kw):
    from core import learning
    s = learning.feedback_stats()
    return f"👍 {s['thumbs_up']} · 👎 {s['thumbs_down']} · за неделю: {s['last_week']}"


@register("list_habits")
def _list_habits(**kw):
    from core import learning
    rows = learning.list_habits()
    if not rows:
        return "Привычек ещё не нашла."
    return "\n".join(
        f"  {h['name']} [{h['trigger_kind']}] conf={h['confidence']:.2f} obs={h['observations']}"
        for h in rows[:20]
    )


@register("mine_habits")
def _mine_habits(**kw):
    from core import habit_miner
    return str(habit_miner.mine_now(window_days=int(kw.get("window_days", 30))))


@register("reflect_now")
def _reflect_now(**kw):
    from core import reflection
    return str(reflection.reflect_now(hours=int(kw.get("hours", 24))))


@register("weekly_reflect")
def _weekly_reflect(**kw):
    from core import reflection
    return str(reflection.weekly_reflect())


# ============================================================
# ReAct multi-step agent
# ============================================================
@register("react_solve")
def _react_solve(**kw):
    from core.react_agent import run_react
    task = kw.get("task") or kw.get("query") or ""
    if not task:
        return "Нужна задача (task)."
    max_steps = int(kw.get("max_steps", 8))
    allow_dangerous = bool(kw.get("allow_dangerous", False))
    res = run_react(task, max_steps=max_steps, allow_dangerous=allow_dangerous)
    head = "✓" if res["ok"] else f"⏹ stopped ({res.get('early_stop') or 'maxsteps'})"
    return f"{head} {res['answer']}\n\n— Trace —\n{res['trace'][:2000]}"


# ============================================================
# Macro Recorder
# ============================================================
@register("macro_record_start")
def _mac_start(**kw):
    from core import macro_recorder as _m
    mode = kw.get("mode", "ui")
    return _m.start(mode=mode)

@register("macro_record_stop")
def _mac_stop(**kw):
    from core import macro_recorder as _m
    name = kw.get("name", "")
    desc = kw.get("description", "")
    if not name:
        return "укажи name"
    res = _m.stop_and_save(name, desc)
    return str(res)

@register("macro_status")
def _mac_status(**kw):
    from core import macro_recorder as _m
    return str(_m.status())


# ============================================================
# Dream Loop + Autonomous
# ============================================================
@register("dream_now")
def _dream_now(**kw):
    from core import dream_loop
    res = dream_loop.run_one_dream_cycle()
    return f"Подумала над {res['cycles']} темами."

@register("dream_recent")
def _dream_recent(**kw):
    from core import dream_loop
    hours = int(kw.get("hours", 24))
    items = dream_loop.get_recent_dreams(hours)
    if not items:
        return "Ничего ночью не приснилось."
    lines = []
    for d in items[-5:]:
        lines.append(f"• {d.get('topic', '')[:60]}: {d.get('thoughts', '')[:200]}")
    return "\n".join(lines)

@register("autonomous_start")
def _auto_start(**kw):
    from core import dream_loop
    task = kw.get("task") or kw.get("query") or ""
    if not task:
        return "Нужна задача (task)."
    hours = float(kw.get("max_hours", 4))
    task_id = dream_loop.start_autonomous_task(task, max_hours=hours)
    return f"Запущена автономная задача: {task_id}\nЯ напишу когда закончу."

@register("autonomous_list")
def _auto_list(**kw):
    from core import dream_loop
    tasks = dream_loop.list_autonomous()
    if not tasks:
        return "Нет активных автономных задач."
    return "\n".join(
        f"• {t['id']}: {t['status']} — {t['task'][:60]}" for t in tasks
    )

@register("autonomous_status")
def _auto_status(**kw):
    from core import dream_loop
    task_id = kw.get("task_id", "")
    t = dream_loop.get_autonomous(task_id)
    if not t:
        return f"Задача {task_id} не найдена."
    return f"{t['status']}: {t['task'][:80]} (шагов: {len(t.get('steps', []))})"


# ============================================================
# SecOps actions (SOC / Threat Intel / Detection Engineering)
# ============================================================
@register("defang_text")
def _defang_text(**kw):
    from core.secops import defang
    return defang(kw.get("text", ""))


@register("refang_text")
def _refang_text(**kw):
    from core.secops import refang
    return refang(kw.get("text", ""))


@register("extract_iocs_text")
def _extract_iocs(**kw):
    from core.secops import format_iocs
    return format_iocs(kw.get("text", ""), do_defang=bool(kw.get("defang", True)))


@register("multi_decode")
def _multi_decode(**kw):
    from core.secops import multi_decode
    return multi_decode(kw.get("text", ""), depth=int(kw.get("depth", 1)))


@register("file_hash")
def _file_hash(**kw):
    from core.secops import hash_file
    return hash_file(kw.get("path", ""))


@register("file_entropy")
def _file_entropy(**kw):
    from core.secops import file_entropy
    return file_entropy(kw.get("path", ""))


@register("strings_extract")
def _strings_extract(**kw):
    from core.secops import strings_extract
    return strings_extract(
        kw.get("path", ""),
        min_len=int(kw.get("min_len", 4)),
        max_count=int(kw.get("max_count", 500)),
    )


@register("pe_analyze")
def _pe_analyze(**kw):
    from core.secops import pe_analyze
    return pe_analyze(kw.get("path", ""))


@register("yara_gen")
def _yara_gen(**kw):
    from core.secops import yara_gen
    return yara_gen(
        name=kw.get("name", "RuleGen"),
        strings=kw.get("strings"),
        sample_path=kw.get("sample_path"),
        min_str_len=int(kw.get("min_str_len", 6)),
        author=kw.get("author", "Среда"),
        tag=kw.get("tag", "auto_generated"),
    )


@register("sigma_skeleton")
def _sigma_skeleton(**kw):
    from core.secops import sigma_skeleton
    return sigma_skeleton(
        title=kw.get("title", "Untitled"),
        description=kw.get("description", ""),
        product=kw.get("product", "windows"),
        category=kw.get("category", "process_creation"),
        selection=kw.get("selection"),
        level=kw.get("level", "medium"),
        tags=kw.get("tags"),
    )


@register("vt_lookup")
def _vt_lookup(**kw):
    from core.secops import vt_lookup
    return vt_lookup(kw.get("ioc", ""))


@register("mb_query")
def _mb_query(**kw):
    from core.secops import mb_query
    return mb_query(kw.get("hash_str", "") or kw.get("hash", ""))


@register("abuseipdb_lookup")
def _abuseipdb(**kw):
    from core.secops import abuseipdb_lookup
    return abuseipdb_lookup(kw.get("ip", ""), max_age_days=int(kw.get("max_age_days", 90)))


@register("urlscan_lookup")
def _urlscan(**kw):
    from core.secops import urlscan_lookup
    return urlscan_lookup(kw.get("query", ""))


@register("shodan_lookup")
def _shodan(**kw):
    from core.secops import shodan_lookup
    return shodan_lookup(kw.get("target", "") or kw.get("query", ""))


@register("attack_lookup")
def _attack(**kw):
    from core.secops import attack_lookup
    return attack_lookup(kw.get("query", ""))


# ============================================================
# Soul / Emotion / World Model / CTI / File Analyzer / Triage / Code Audit
# ============================================================
@register("analyze_file")
def _analyze_file(**kw):
    from core import file_analyzer
    return file_analyzer.analyze_file(kw.get("path", ""))


@register("audit_code")
def _audit_code(**kw):
    from core import code_audit
    path = kw.get("path", "")
    import os
    if os.path.isdir(path):
        return code_audit.audit_dir(path)
    return code_audit.audit_file(path)


@register("triage_text")
def _triage(**kw):
    from core import triage
    return triage.triage_alert_markdown(kw.get("text", ""), source=kw.get("source", "manual"))


@register("cti_digest")
def _cti(**kw):
    from core import cti_feed
    return cti_feed.daily_digest()


@register("cti_search")
def _cti_search(**kw):
    from core import cti_feed
    items = cti_feed.search_cti(kw.get("query", ""), limit=int(kw.get("limit", 8)))
    return "\n\n".join(f"## {i.source} — {i.title}\n{i.link}\n{i.summary[:300]}" for i in items) or "Ничего не нашла."


@register("world_standup")
def _standup(**kw):
    from core import world_model as wm
    return wm.standup(day_offset=int(kw.get("day", 0)))


@register("world_watch_ioc")
def _watch(**kw):
    from core import world_model as wm
    eid = wm.watch_ioc(kw.get("ioc", ""), kw.get("ioc_type", "hash"), note=kw.get("note", ""))
    return f"IOC #{eid} добавлен в watchlist"


@register("world_open_incident")
def _inc(**kw):
    from core import world_model as wm
    eid = wm.open_incident(kw.get("name", ""), severity=kw.get("severity", "med"), note=kw.get("note", ""))
    return f"Инцидент #{eid} открыт"


@register("world_add_todo")
def _todo(**kw):
    from core import world_model as wm
    eid = wm.add_todo(kw.get("text", ""))
    return f"Задача #{eid} добавлена"


@register("world_log_decision")
def _decision(**kw):
    from core import world_model as wm
    eid = wm.log_decision(kw.get("text", ""), rationale=kw.get("rationale", ""))
    return f"Решение #{eid} записано"


@register("soul_status")
def _soul_status(**kw):
    from core import soul
    s = soul.user_facing_status()
    return f"Среда: {s['sreda_mood']}, Влад: {s['user_mood']} ({s['user_mood_confidence']:.0%}), без перерыва {s['hours_since_break']} ч"


@register("soul_note")
def _soul_note(**kw):
    from core import soul
    soul.note_observation(kw.get("text", ""), priority=kw.get("priority", "med"))
    return "Записала."


# ============================================================
# Soul Phase-2: diary / quiet_mode / inner_voice / style_polish
# ============================================================
@register("diary_write")
def _diary_write(**kw):
    from core import diary
    return diary.write_entry(day_offset=int(kw.get("day_offset", 0)), force=True)


@register("diary_read")
def _diary_read(**kw):
    from core import diary
    return diary.read_entry(kw.get("day", "")) or "_(нет записи на этот день)_"


@register("diary_list")
def _diary_list(**kw):
    from core import diary
    return "\n".join(f"- {d}" for d in diary.list_entries(limit=int(kw.get("limit", 14))))


@register("quiet_mode_set")
def _quiet_set(**kw):
    from core import quiet_mode
    mode = kw.get("mode", "normal")
    minutes = int(kw.get("minutes", 30))
    return quiet_mode.set_mode(mode, duration_sec=minutes * 60)


@register("quiet_mode_status")
def _quiet_status(**kw):
    from core import quiet_mode
    return f"Режим: {quiet_mode.current_mode()}, осталось: {quiet_mode.time_left()}s"


# ============================================================
# Phase 3: PCAP / Phish-kit / CVE↔stack / async-triage
# ============================================================
@register("pcap_to_yara")
def _pcap_yara(**kw):
    from core import pcap_to_yara
    return pcap_to_yara.yara_from_pcap(kw.get("path", ""), rule_name=kw.get("name", "PCAP_Suspicious"))


@register("phish_scan_url")
def _phish_url(**kw):
    from core import phish_kit
    return phish_kit.scan_url(kw.get("url", ""))


@register("phish_scan_file")
def _phish_file(**kw):
    from core import phish_kit
    return phish_kit.scan_file(kw.get("path", ""))


@register("cve_stack_match")
def _cve_stack(**kw):
    from core import cve_stack_matcher
    return cve_stack_matcher.daily_match()


@register("cve_stack_register")
def _cve_register(**kw):
    from core import cve_stack_matcher
    eid = cve_stack_matcher.register_asset(
        kw.get("name", ""),
        kw.get("vendor", ""),
        kw.get("product", ""),
        kw.get("version", ""),
    )
    return f"✅ Asset зарегистрирован (id={eid})"


@register("triage_parallel")
def _triage_par(**kw):
    from core import triage_async
    return triage_async.triage_iocs_parallel(text=kw.get("text", ""))


@register("enrich_cache_stats")
def _ec_stats(**kw):
    from core import enrich_cache
    s = enrich_cache.stats()
    return "\n".join(f"{k}: {v}" for k, v in s.items()) if s else "(пусто)"

# ============================================================
# Pack v3: Council, Hunter, Inverse OSINT, Threat Globe, Emulation,
# Predictive, Bait Detector, LLM Ensemble, Self-Modify, AppSec,
# Voice Persona, Net Monitor, CTI Narrator, YARA Genetic, GraphRAG
# ============================================================
@register("council_ask")
def _council_ask(**kw):
    from core import council
    return council.quick_question(kw.get("question", ""))


@register("council")
def _council_pro(**kw):
    """Новый совет: 6 агентов параллельно на пуле ключей + судья."""
    from core import council_pro
    res = council_pro.council_ask(kw.get("question", "") or kw.get("query", ""),
                                  context=kw.get("context", ""))
    if not res.get("ok"):
        return res.get("final", "Совет не смог ответить.")
    return (f"{res['final']}\n\n_(совет: {res.get('heads')} голов, "
            f"{res.get('total_ms')}ms)_")


@register("world_brief")
def _world_brief(**kw):
    """Свежие мировые заголовки через RSS (без ключей)."""
    from core.world_feed import world_feed
    return world_feed.brief(limit=int(kw.get("limit", 8)))


@register("notify")
def _notify(**kw):
    """Пуш-уведомление на телефон/десктоп Через Web Push."""
    from core import push_notify
    r = push_notify.send(kw.get("title", "Среда"),
                         kw.get("body", "") or kw.get("text", ""),
                         kw.get("url", "/"))
    if r.get("ok"):
        return f"Отправила пуш ({r.get('sent')} устройств)."
    return f"Пуш не ушёл: {r.get('error')}"


# ──────────── Pack v4: Среда-тестировщик сайтов ────────────
@register("site_audit")
def _site_audit(**kw):
    from core import web_qa
    a = web_qa.audit(kw.get("url", ""))
    if not a.get("ok"):
        return f"Аудит не удался: {a.get('error')}"
    iss = "; ".join(a["issues"]) or "проблем не найдено"
    return (f"{a['url']} — score {a['score']}/100, {a['load_ms']}ms, {a['size_kb']}KB. "
            f"Замечания: {iss}")


@register("link_check")
def _link_check(**kw):
    from core import web_qa
    r = web_qa.link_check(kw.get("urls") or kw.get("url", ""))
    if not r.get("ok"):
        return f"Нет ссылок для проверки."
    b = r["broken"]
    head = f"Проверено {r['total']}, битых {len(b)}, медленных {len(r['slow'])}."
    if b:
        head += " Битые: " + "; ".join(f"{x.get('status')} {x['url']}" for x in b[:10])
    return head


@register("web_crawl")
def _web_crawl(**kw):
    from core import web_qa
    r = web_qa.crawl(kw.get("url", ""), max_pages=int(kw.get("max_pages", 25)))
    return (f"Обойдено {r['crawled']} страниц, битых {len(r['broken'])}, "
            f"медленных {len(r['slow'])}.")


@register("web_scenario")
def _web_scenario(**kw):
    from core import web_qa
    r = web_qa.scenario(kw.get("url", ""), kw.get("goal", "") or kw.get("task", ""),
                        max_steps=int(kw.get("max_steps", 8)))
    if r.get("ok"):
        return f"Сценарий «{r.get('goal')}»: {r.get('result')} за {len(r.get('steps', []))} шагов."
    return f"Сценарий не прошёл: {r.get('result') or r.get('error')}"


@register("visual_check")
def _visual_check(**kw):
    from core import web_qa
    r = web_qa.visual_check(kw.get("url", ""), kw.get("viewport", "desktop"))
    return r.get("verdict") if r.get("ok") else f"Визуал не проверен: {r.get('error')}"


@register("web_regression")
def _web_regression(**kw):
    from core import web_qa
    r = web_qa.regression(kw.get("url", ""), kw.get("name"))
    if not r.get("ok"):
        return f"Регрессия не удалась: {r.get('error')}"
    if r.get("baseline_created"):
        return "Эталон сохранён — сравню при следующем запуске."
    return f"Изменилось {r.get('changed_pct')}% — {r.get('verdict')}."


@register("qa_report")
def _qa_report(**kw):
    from core import web_qa
    r = web_qa.report(kw.get("url", ""), push=bool(kw.get("push", False)),
                      deep=bool(kw.get("deep", False)))
    return r.get("report", "Отчёт пуст.")


# ──────────── Pack v5: автономный агент ────────────
@register("think_deep")
def _think_deep(**kw):
    """Многошаговое рассуждение: цель→граф→исполнение→синтез."""
    from core import mind_graph
    r = mind_graph.think(kw.get("goal", "") or kw.get("task", ""),
                         context=kw.get("context", ""))
    return r.get("final", "Не смог подумать.")


@register("task_submit")
def _task_submit(**kw):
    from core import orchestrator
    tid = orchestrator.submit(kw.get("goal", ""), kind=kw.get("kind", "think"),
                              action=kw.get("action"), args=kw.get("args") or {},
                              priority=int(kw.get("priority", 5)))
    return f"Задача {tid} поставлена в очередь."


@register("task_status")
def _task_status(**kw):
    from core import orchestrator
    import json as _j
    return _j.dumps(orchestrator.status(kw.get("id", "")), ensure_ascii=False)[:1500]


@register("task_list")
def _task_list(**kw):
    from core import orchestrator
    import json as _j
    return _j.dumps(orchestrator.list_tasks(kw.get("state")), ensure_ascii=False)[:2000]


@register("goal_create")
def _goal_create(**kw):
    from core import goals
    g = goals.create(kw.get("title", ""), plan_now=bool(kw.get("plan", True)))
    return f"Цель {g['id']} создана: {g['title']} (шагов: {len(g['steps'])})."


@register("goal_list")
def _goal_list(**kw):
    from core import goals
    import json as _j
    return _j.dumps(goals.list_goals(kw.get("state")), ensure_ascii=False)[:2000]


@register("profile_rebuild")
def _profile_rebuild(**kw):
    from core import profile_engine
    r = profile_engine.rebuild()
    return "Профиль обновлён." if r.get("ok") else f"Не удалось: {r.get('error')}"


@register("profile_get")
def _profile_get(**kw):
    from core import profile_engine
    import json as _j
    return _j.dumps(profile_engine.get(), ensure_ascii=False)[:2000]


@register("learn_skill")
def _learn_skill(**kw):
    from core import self_learn
    r = self_learn.author(kw.get("name", ""), kw.get("description", "") or kw.get("desc", ""))
    return r.get("msg") if r.get("ok") else f"Не смогла создать навык: {r.get('error')}"


@register("cloud_push")
def _cloud_push(**kw):
    from core import cloud_sync
    import json as _j
    return _j.dumps(cloud_sync.push(), ensure_ascii=False)


@register("cloud_pull")
def _cloud_pull(**kw):
    from core import cloud_sync
    import json as _j
    return _j.dumps(cloud_sync.pull(), ensure_ascii=False)


# ──────────── Pack v6: интернет-агент + саморазвитие ────────────
@register("web_ask")
def _web_ask(**kw):
    """Спросить интернет вживую (web-enabled модель)."""
    from core import web_agent
    r = web_agent.ask(kw.get("query", "") or kw.get("q", ""))
    return r.get("answer") if r.get("ok") else f"Интернет не ответил: {r.get('error')}"


@register("web_fetch")
def _web_fetch(**kw):
    from core import web_agent
    r = web_agent.fetch(kw.get("url", ""))
    return r.get("text") if r.get("ok") else f"Не скачал: {r.get('error')}"


@register("evolve_now")
def _evolve_now(**kw):
    """Один шаг саморазвития: идея→навык→тест→коммит."""
    from core import evolve
    r = evolve.cycle(deploy=bool(kw.get("deploy", True)))
    if r.get("ok") and r.get("authored"):
        return f"Создала навык '{r['name']}'" + (" и закоммитила в git." if r.get("committed") else ".")
    return f"Шаг развития: {r.get('error') or ('пропущен ' + str(r.get('name','')) if r.get('skipped') else 'без результата')}"


@register("evolve_report")
def _evolve_report(**kw):
    from core import evolve
    return evolve.report(days=int(kw.get("days", 7)))


@register("selfcheck")
def _selfcheck(**kw):
    """Само-диагностика всех систем Среды."""
    from core import selfcheck
    return selfcheck.run().get("report", "Диагностика не выполнилась.")


@register("swarm")
def _swarm(**kw):
    """Команда из Сред (рои): директор → отделы параллельно → интегратор."""
    from core import swarm
    r = swarm.run(kw.get("goal", "") or kw.get("task", ""))
    if r.get("ok"):
        return f"{r['final']}\n\n_(команда: {r.get('heads')} отделов, {r.get('total_ms')}ms)_"
    return r.get("final", "Команда не справилась.")


@register("lite_status")
def _lite_status(**kw):
    """Нагрузка Среды на ПК + режим."""
    from core import lite_mode
    import json as _j
    return _j.dumps(lite_mode.footprint(), ensure_ascii=False)


@register("jarvis_status")
def _jarvis_status(**kw):
    """Единый сводный статус всех систем Среды v1–v10 + краткая справка."""
    from core import jarvis
    import json as _j
    st = _j.dumps(jarvis.status(), ensure_ascii=False)
    return f"{jarvis.summary()}\n\n_status_: {st}"


@register("jarvis_ask")
def _jarvis_ask(**kw):
    """Парадная дверь: один вход, мощность Среда подбирает сама (auto/fast/council/team/background)."""
    from core import jarvis
    r = jarvis.ask(kw.get("text", "") or kw.get("goal", ""), kw.get("prefer", "auto"))
    return r.get("reply") or "(пусто)"


@register("autonomy_suggest")
def _autonomy_suggest(**kw):
    from core import autonomy
    r = autonomy.suggest_goals(int(kw.get("n", 3)))
    return "\n".join(f"→ {g}" for g in r.get("goals", [])) if r.get("ok") else f"Не смогла: {r.get('error')}"


@register("autonomy_advance")
def _autonomy_advance(**kw):
    from core import autonomy
    r = autonomy.advance(kw.get("goal"))
    if r.get("ok"):
        return r.get("note") or f"Продвинула шаг: {r.get('advanced_step','')}\n{r.get('result','')}"
    return f"Не смогла: {r.get('error')}"


@register("autonomy_report")
def _autonomy_report(**kw):
    from core import autonomy
    return autonomy.weekly_report()

@register("hunter_start")
def _hunter_start(**kw):
    from core import hunter
    return hunter.start(interval_min=int(kw.get("interval_min", 30)))


@register("hunter_stop")
def _hunter_stop(**kw):
    from core import hunter
    return hunter.stop()


@register("hunter_digest")
def _hunter_digest(**kw):
    from core import hunter
    return hunter.digest(hours=int(kw.get("hours", 12)))


@register("hunter_run_now")
def _hunter_run_now(**kw):
    from core import hunter
    r = hunter.run_one_pass()
    return f"Hunter pass: {len(r['findings'])} findings за {r['elapsed_sec']:.1f}s"


@register("inverse_osint")
def _inverse(**kw):
    from core import inverse_osint
    return inverse_osint.reverse_lookup_markdown(kw.get("ioc", ""))


@register("emulate_apt")
def _emulate(**kw):
    from core import emulation_lab
    return emulation_lab.emulate(kw.get("group", ""), mode=kw.get("mode", "dryrun"))


@register("list_apt_groups")
def _list_apt(**kw):
    from core import emulation_lab
    groups = emulation_lab.list_groups()
    return "\n".join(f"- **{g['name']}** ({', '.join(g['aka'])}) — {g['ttp_count']} TTPs" for g in groups)


@register("predictive_now")
def _predict(**kw):
    from core import predictive
    return predictive.health_markdown()


@register("bait_scan")
def _bait_scan(**kw):
    from core import bait_detector
    text = kw.get("text", "")
    if not text and kw.get("path"):
        result = bait_detector.scan_file(kw["path"])
    else:
        result = bait_detector.scan(text)
    return bait_detector.report_markdown(result)


@register("ensemble_ask")
def _ensemble(**kw):
    from core import llm_ensemble
    return llm_ensemble.ensemble_markdown(kw.get("question", ""))


@register("self_modify_scan")
def _sm_scan(**kw):
    from core import self_modify
    proposals = self_modify.generate_proposals()
    return self_modify.status_markdown()


@register("self_modify_status")
def _sm_status(**kw):
    from core import self_modify
    return self_modify.status_markdown()


@register("self_modify_approve")
def _sm_approve(**kw):
    from core import self_modify
    return self_modify.approve(kw.get("id", ""), do_git_commit=bool(kw.get("git", False)))


@register("self_modify_reject")
def _sm_reject(**kw):
    from core import self_modify
    return self_modify.reject(kw.get("id", ""), reason=kw.get("reason", ""))


@register("appsec_pentest")
def _pentest(**kw):
    from core import appsec_pentest
    return appsec_pentest.pentest_markdown(kw.get("target", ""), deep=bool(kw.get("deep", False)))


@register("voice_persona_set")
def _persona_set(**kw):
    from core import voice_persona
    return voice_persona.set_persona(kw.get("name", "default"))


@register("voice_persona_list")
def _persona_list(**kw):
    from core import voice_persona
    items = voice_persona.list_personas()
    return "\n".join(f"- **{p['key']}** ({p['label']}) — {p['desc']}" for p in items)


@register("netmon_start")
def _netmon_start(**kw):
    from core import net_monitor
    return net_monitor.start(iface=kw.get("iface"))


@register("netmon_stop")
def _netmon_stop(**kw):
    from core import net_monitor
    return net_monitor.stop()


@register("netmon_alerts")
def _netmon_alerts(**kw):
    from core import net_monitor
    return net_monitor.alerts_markdown(hours=int(kw.get("hours", 24)))


@register("cti_story_morning")
def _cti_morning(**kw):
    from core import cti_narrator
    return cti_narrator.morning_story()


@register("cti_story_evening")
def _cti_evening(**kw):
    from core import cti_narrator
    return cti_narrator.evening_story()


@register("yara_evolve")
def _yara_evolve(**kw):
    from core import yara_genetic
    positives = kw.get("positives", []) or []
    negatives = kw.get("negatives", []) or []
    return yara_genetic.evolve_markdown(positives, negatives,
                                        generations=int(kw.get("generations", 30)),
                                        name=kw.get("name", "auto_rule"))


@register("graph_stats")
def _graph_stats(**kw):
    from core import graph_rag
    s = graph_rag.stats()
    return f"Nodes: {s.get('nodes',0)}, Edges: {s.get('edges',0)}\nBy type: {s.get('by_type',{})}"


@register("graph_search")
def _graph_search(**kw):
    from core import graph_rag
    items = graph_rag.search_node(kw.get("query", ""), limit=int(kw.get("limit", 20)))
    return "\n".join(f"- [{i['type']}] `{i['name']}` ×{i['mentions']}" for i in items) or "Ничего не нашлось"

# ============================================================
# Improvement Pack v2 — Autonomous Dev (build → git → deploy)
# ============================================================
@register("autodev_build")
def _autodev_build(**kw):
    from core.autodev import autodev_build
    req = kw.get("request", "") or kw.get("description", "")
    if not req:
        return "Опиши что построить (поле 'request')."
    res = autodev_build(req, name=kw.get("name"), stack=kw.get("stack"))
    lines = [f"🛠 Проект '{res.get('name')}' — {res.get('stack')}"]
    if res.get("url"):
        lines.append(f"💻 локально: {res['url']}")
    dep = res.get("deploy") or {}
    if dep.get("live_url"):
        lines.append(f"🌐 онлайн: {dep['live_url']}")
    if dep.get("repo"):
        lines.append(f"📦 git: {dep['repo']}")
    if res.get("deploy_error"):
        lines.append(f"⚠ деплой: {res['deploy_error']}")
    lines.append(f"📁 {res.get('path')}")
    return "\n".join(lines)


@register("git_deploy")
def _git_deploy(**kw):
    from core.autodev import git_deploy
    from core.project_builder import _project_dir
    name = kw.get("name", "")
    if not name:
        return "Нужно имя проекта (name)."
    path = kw.get("path") or _project_dir(name)
    res = git_deploy(name=name, path=path, pages=bool(kw.get("pages", True)),
                     private=bool(kw.get("private", False)))
    if not res.get("ok"):
        return f"❌ деплой не удался: {res.get('error')}"
    out = [f"📦 git: {res.get('repo')}"]
    if res.get("live_url"):
        out.append(f"🌐 онлайн: {res['live_url']} ({res.get('note','')})")
    if res.get("deploy_hint"):
        out.append(res["deploy_hint"])
    return "\n".join(out)
