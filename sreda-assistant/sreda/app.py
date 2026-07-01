import os
import logging
import uuid
from datetime import datetime
from werkzeug.utils import secure_filename
from flask import Flask, render_template, jsonify, request, send_from_directory, make_response
from flask_socketio import SocketIO, emit

from config import SERVER_HOST, SERVER_PORT, USER_NAME, ASSISTANT_NAME
from core.memory import (
    add_message, get_recent_messages, get_action_logs,
    get_all_facts, delete_fact, save_fact,
    get_notifications, mark_notifications_seen, push_notification,
)
from core.brain import process_message
from core import cortex
from core.patterns import get_patterns, toggle_pattern
from core.self_dev import (
    list_modules as self_list_modules,
    read_own_module,
    get_pending_patch,
    apply_pending_patch,
    discard_pending_patch,
    list_history as self_list_history,
)

try:
    from core.monitor import start_monitoring
except Exception as mon_err:
    _mon_err_msg = str(mon_err)
    def start_monitoring():
        logging.warning(f"Monitoring disabled (Windows/pywin32 not available): {_mon_err_msg}")

from core.system_info import get_system_snapshot, get_top_processes
from core.notes import (
    save_note as notes_save, list_notes as notes_list, delete_note,
    add_reminder, list_reminders, delete_reminder,
)
from core.briefing import build_briefing
from core.scheduler import start_scheduler, on_reminder
from core.actions_pro import install_pro_actions
from core import voice_live
from core import memory_vector
from core import reflection
from core import telegram_agent
from core import phone_termux
from core import browser_agent
from core import proactive
from core import workflow as wf_engine
from core import doc_index
from core import skills as skills_mod
from core import knowledge_graph as kg
from core import tg_control
from core import tg_morning
from core import tg_style
from core import post_writer
from core import live_session as _live_session
from core import learning
from core import ab_testing
from core import file_analyzer
from core import triage
from core import soul
try:
    from core import vad as _vad
except Exception as _e:
    _vad = None
from config import (
    PROACTIVE_ENABLED, PROACTIVE_INTERVAL_MIN,
    TG_CONTROL_ENABLED, TG_MORNING_ENABLED,
)

logger = logging.getLogger("SredaApp")

# Подключаем расширенные actions (security, browser, telegram, termux, vector memory, planner)
install_pro_actions()

# Wire socket emitter into project_builder so cards stream live to UI
try:
    from core import project_builder as _pb
    _pb.builder.set_socket_emitter(lambda ev, payload: socketio.emit(ev, payload))
except Exception as _e:
    logger.warning(f"project_builder socket wire fail: {_e}")

# Wire action_safety socket emitter
try:
    from core import action_safety as _safety
    _safety.set_emit_fn(lambda ev, d: socketio.emit(ev, d))
except Exception as _e:
    logger.warning(f"action_safety socket wire fail: {_e}")

# Autostart wake-word listener — Среда «всегда вкл», слушает «Среду / Jarvis»
try:
    from config import WAKE_LISTENER_AUTOSTART
    if WAKE_LISTENER_AUTOSTART:
        from core import wake_listener
        msg = wake_listener.autostart(emit_broadcast=lambda ev, d: socketio.emit(ev, d))
        logger.info(f"wake_listener: {msg}")
except Exception as _e:
    logger.warning(f"wake_listener autostart fail: {_e}")

# Autostart Proactive Cortex — Среда сама начинает разговор
try:
    from core import proactive_triggers as _pt

    def _proactive_speak(utterance):
        delivered = False
        for sid, sess in list(LIVE_SESSIONS.items()):
            try:
                socketio.emit('proactive_message', {'text': utterance.text}, to=sid)
                if hasattr(sess, 'speak_text'):
                    sess.speak_text(utterance.text)
                delivered = True
            except Exception:
                pass
        socketio.emit('proactive_message', {'text': utterance.text})
        if not delivered and not utterance.quiet:
            try:
                from core.wake_listener import _speak_server
                _speak_server(utterance.text)
            except Exception as _se:
                logger.debug(f"server tts fail: {_se}")
    _pt.start(speaker_fn=_proactive_speak)
except Exception as _e:
    logger.warning(f"proactive start fail: {_e}")

# Init learning tables (feedback / lessons / habits)
try:
    from core import learning as _lrn
    _lrn.init_tables()
except Exception as _e:
    logger.warning(f"learning init fail: {_e}")

# Reflection cron — ежедневно в 03:00 + еженедельно по воскресеньям в 04:00
try:
    from core import reflection as _rfl
    logger.info(_rfl.reflection_cron_loop())
except Exception as _e:
    logger.warning(f"reflection cron fail: {_e}")

# Habit miner cron — раз в сутки в 04:30 ищет повторяющиеся паттерны
try:
    from core import habit_miner as _hm
    logger.info(_hm.cron_loop())
except Exception as _e:
    logger.warning(f"habit miner cron fail: {_e}")

# Forgetting curve cron — раз в неделю в Sun 05:00 чистит забытое
try:
    from core import forgetting as _fg
    logger.info(_fg.cron_loop())
except Exception as _e:
    logger.warning(f"forgetting cron fail: {_e}")

# Dream loop cron — ночные размышления в 01:00
try:
    from core import dream_loop as _dl
    logger.info(_dl.cron_loop())
except Exception as _e:
    logger.warning(f"dream cron fail: {_e}")

# World model — entities (assets, incidents, IOC watchlist, todos)
try:
    from core import world_model as _wm
    _wm.init_db()
    logger.info("world_model: init ok")
except Exception as _e:
    logger.warning(f"world_model init fail: {_e}")

# Soul — личность и состояние Среды
try:
    soul.get_state()  # loads from disk
    logger.info(f"soul: mood={soul.get_state().sreda_mood}, user={soul.get_state().user_mood}")
except Exception as _e:
    logger.warning(f"soul init fail: {_e}")

# Discovery + старт фоновых движков (workflow + proactive)
try:
    skills_mod.discover()
except Exception as _e:
    logger.warning(f"skills discover fail: {_e}")
try:
    wf_engine.start_engine()
except Exception as _e:
    logger.warning(f"workflow engine fail: {_e}")

# Telegram control (Saved Messages listener)
try:
    if TG_CONTROL_ENABLED:
        logger.info(tg_control.start_control())
except Exception as _e:
    logger.warning(f"tg_control start fail: {_e}")

# Telegram morning brief scheduler
try:
    if TG_MORNING_ENABLED:
        logger.info(tg_morning.start_morning())
except Exception as _e:
    logger.warning(f"tg_morning start fail: {_e}")

# Подписка на каналы для обучения стилю (в фоне, не блокирует старт)
def _auto_join_learn_channels():
    import time as _t
    _t.sleep(8)  # дать клиенту авторизоваться
    try:
        from core.telegram_agent import tg_join_channel, is_configured
        from config import TG_LEARN_CHANNELS
        if not is_configured():
            return
        for ch in TG_LEARN_CHANNELS:
            try:
                r = tg_join_channel(ch["url"])
                logger.info(f"auto-join {ch['url']}: {r}")
            except Exception as e:
                logger.warning(f"auto-join {ch['url']} failed: {e}")
    except Exception as e:
        logger.warning(f"auto-join skipped: {e}")

try:
    import threading as _thr
    _thr.Thread(target=_auto_join_learn_channels, daemon=True,
                name="TGAutoJoin").start()
except Exception as _e:
    logger.warning(f"auto-join thread fail: {_e}")

app = Flask(__name__)
app.config['SECRET_KEY'] = 'sreda-secret-key-12345!'
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# Pack v3: токен-гейт на случай экспозиции наружу (Cloudflare Tunnel и т.п.).
# Без SREDA_REMOTE_TOKEN работает как раньше (локально); с токеном — закрывает всё.
try:
    from core import remote_gate
    remote_gate.install(app, socketio)
except Exception as _e:
    logger.warning(f"remote_gate install fail: {_e}")

# Pack v3.1: авто-тоннель — Среда сама открывает доступ и публикует адрес.
try:
    from core import autotunnel
    logger.info(autotunnel.start())
except Exception as _e:
    logger.warning(f"autotunnel start fail: {_e}")

# Pack v5: автономный агент — оркестратор задач, демоны, облачная синхронизация,
# самописанные навыки, авто-профиль.
for _name, _fn in [
    ("orchestrator", lambda: __import__("core.orchestrator", fromlist=["x"]).start(workers=3)),
    ("cloud_sync", lambda: __import__("core.cloud_sync", fromlist=["x"]).start_autosync(10)),
    ("profile", lambda: __import__("core.profile_engine", fromlist=["x"]).start_auto(6)),
    ("daemons", lambda: __import__("core.daemons", fromlist=["x"]).start()),
    ("self_learn", lambda: __import__("core.self_learn", fromlist=["x"]).load_all()),
]:
    try:
        logger.info(f"v5 {_name}: {_fn()}")
    except Exception as _e:
        logger.warning(f"v5 {_name} start fail: {_e}")

# Pack v6: ночной цикл саморазвития (только если SREDA_EVOLVE=1).
try:
    import os as _os6
    if _os6.getenv("SREDA_EVOLVE", "0") == "1":
        from core import evolve
        logger.info(f"v6 evolve: {evolve.start_nightly(int(_os6.getenv('SREDA_EVOLVE_HOUR', '4')))}")
except Exception as _e:
    logger.warning(f"v6 evolve start fail: {_e}")

# Pack v8: долгая автономия (только если SREDA_AUTONOMY=1).
try:
    from core import autonomy
    logger.info(f"v8 autonomy: {autonomy.start()}")
except Exception as _e:
    logger.warning(f"v8 autonomy start fail: {_e}")


# ───────────── Service Worker (served from root scope, no-cache) ─────────────

@app.route('/sw.js')
@app.route('/service-worker.js')
def service_worker():
    """
    Service Worker должен жить в корневой области, чтобы контролировать весь сайт.
    Header `Service-Worker-Allowed: /` страхует на случай, если SW зарегистрируют
    из /static/. Cache-Control: no-cache — браузер обязан ревалидировать SW.
    """
    resp = make_response(send_from_directory(app.static_folder, 'sw.js'))
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.headers['Content-Type'] = 'application/javascript; charset=utf-8'
    return resp


# ───────────── UI ─────────────

@app.route('/')
def index():
    return render_template('index.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


@app.route('/live')
def live():
    """JARVIS-режим: live voice + screen sharing."""
    return render_template('live.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


# ───────────── Pack v3: удалённое управление ПК (мобильный PWA) ────────────

@app.route('/healthz')
def _healthz():
    return jsonify({"ok": True, "service": "sreda"})


@app.route('/api/remote/<action>', methods=['POST', 'GET'])
def _remote_action(action):
    """Единая точка управления ПК с телефона. Защищено remote_gate."""
    from core import remote_pc
    params = {}
    if request.method == 'POST':
        params = request.get_json(silent=True) or {}
    params.update(request.args.to_dict())
    result = remote_pc.dispatch(action, params)
    return jsonify(result), (200 if result.get('ok') else 400)


@app.route('/api/remote')
def _remote_menu():
    from core import remote_pc, remote_gate
    return jsonify({"actions": sorted(remote_pc.ACTIONS.keys()),
                    "gate": remote_gate.status()})


@app.route('/api/remote/poll')
def _remote_poll():
    """Pack v9: тонкий клиент забирает следующую команду для ПК."""
    from core import remote_pc
    return jsonify(remote_pc.poll())


@app.route('/api/remote/ack', methods=['POST'])
def _remote_ack():
    from core import remote_pc
    d = request.get_json(silent=True) or {}
    return jsonify(remote_pc.ack(d.get('id', ''), d.get('result', {})))


@app.route('/api/lite')
def _lite_status():
    from core import lite_mode
    return jsonify(lite_mode.status())


@app.route('/api/push/vapid')
def _push_vapid():
    from core import push_notify
    return jsonify({"publicKey": push_notify.public_key()})


@app.route('/api/push/subscribe', methods=['POST'])
def _push_subscribe():
    from core import push_notify
    sub = request.get_json(silent=True) or {}
    return jsonify(push_notify.subscribe(sub))


@app.route('/api/push/test', methods=['POST', 'GET'])
def _push_test():
    from core import push_notify
    return jsonify(push_notify.send("Среда", "Пуш-уведомления работают ✅", "/"))

@app.route('/dashboard')
def dashboard():
    """Holographic HUD: threat sphere + soul status + world model."""
    return render_template('dashboard.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


# ───────────── REST API ─────────────

@app.route('/api/sreda_status')
def api_sreda_status():
    """Возвращает что работает, а что нет (для диагностики)."""
    import shutil
    return jsonify({
        "vector_memory": memory_vector.stats(),
        "telegram_configured": telegram_agent.is_configured(),
        "termux_configured": phone_termux.is_configured(),
        "browser_available": browser_agent.is_available(),
        "voice": voice_live.status(),
        "vad": (_vad.status() if _vad else {"silero_file_exists": False, "silero_loaded": False, "error": "onnxruntime не установлен"}),
        "nmap_installed": bool(shutil.which("nmap")),
        "proactive_running": proactive.is_running(),
        "workflows_count": len(wf_engine.discover()),
        "skills_count": len(skills_mod.list_skills()),
        "doc_index_files": len(doc_index.index_paths()),
        "cortex": cortex.brain_status(),
    })


@app.route('/api/reflect', methods=['POST'])
def api_reflect():
    """Запустить рефлексию вручную."""
    hours = request.json.get("hours", 24) if request.is_json else 24
    res = reflection.reflect_now(hours=hours)
    return jsonify(res)


@app.route('/api/logs')
def api_logs():
    return jsonify(get_action_logs(limit=80))


@app.route('/api/facts', methods=['GET'])
def api_facts():
    facts = get_all_facts()
    return jsonify([{"key": k, "value": v} for k, v in facts.items()])


@app.route('/api/facts/save', methods=['POST'])
def api_facts_save():
    d = request.json or {}
    if d.get("key") and d.get("value"):
        save_fact(d["key"], d["value"])
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "key/value missing"}), 400


@app.route('/api/facts/delete', methods=['POST'])
def api_facts_delete():
    d = request.json or {}
    if d.get("key"):
        delete_fact(d["key"])
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "key missing"}), 400


@app.route('/api/patterns', methods=['GET'])
def api_patterns():
    return jsonify(get_patterns())


@app.route('/api/patterns/toggle', methods=['POST'])
def api_patterns_toggle():
    d = request.json or {}
    if d.get("id") is not None:
        toggle_pattern(d["id"], d.get("active", 0))
        return jsonify({"status": "success"})
    return jsonify({"status": "error"}), 400


@app.route('/api/reports/<period>')
def api_reports(period):
    from core.reports import get_real_reports
    try:
        return jsonify(get_real_reports(period))
    except Exception as e:
        return jsonify({"title": "Ошибка", "apps": {}, "sites": {}, "summary": f"Ошибка: {e}"})


@app.route('/api/system')
def api_system():
    snap = get_system_snapshot()
    snap["top_processes"] = get_top_processes(6)
    return jsonify(snap)


@app.route('/api/notes', methods=['GET'])
def api_notes_list():
    q = request.args.get("q", "")
    return jsonify(notes_list(50, q))


@app.route('/api/notes', methods=['POST'])
def api_notes_create():
    d = request.json or {}
    if not d.get("title") and not d.get("body"):
        return jsonify({"status": "error", "message": "title or body required"}), 400
    nid = notes_save(d.get("title", "Заметка"), d.get("body", ""), d.get("tags", ""))
    return jsonify({"status": "ok", "id": nid})


@app.route('/api/notes/<int:nid>', methods=['DELETE'])
def api_notes_delete(nid):
    delete_note(nid)
    return jsonify({"status": "ok"})


@app.route('/api/reminders', methods=['GET'])
def api_reminders_list():
    show_all = request.args.get("all") == "1"
    return jsonify(list_reminders(include_done=show_all))


@app.route('/api/reminders', methods=['POST'])
def api_reminders_create():
    d = request.json or {}
    r = add_reminder(
        text=d.get("text", ""),
        fire_at_iso=d.get("fire_at", ""),
        relative=d.get("relative", "")
    )
    return jsonify(r)


@app.route('/api/reminders/<int:rid>', methods=['DELETE'])
def api_reminders_delete(rid):
    delete_reminder(rid)
    return jsonify({"status": "ok"})


@app.route('/api/notifications')
def api_notifications():
    unseen = request.args.get("unseen") == "1"
    return jsonify(get_notifications(unseen_only=unseen, limit=30))


@app.route('/api/notifications/seen', methods=['POST'])
def api_notifications_seen():
    mark_notifications_seen()
    return jsonify({"status": "ok"})


@app.route('/api/briefing')
def api_briefing():
    city = request.args.get("city", "")
    return jsonify(build_briefing(city))


# ───────────── Image upload ─────────────

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


@app.route('/api/upload', methods=['POST'])
def api_upload():
    # Поддержка как одиночной 'image', так и пачки ('image' getlist или 'images')
    files = request.files.getlist('image') or request.files.getlist('images')
    if not files:
        return jsonify({"status": "error", "message": "no file"}), 400

    saved: list[dict] = []
    errors: list[str] = []
    for f in files:
        if not f or not f.filename:
            continue
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ALLOWED_IMAGE_EXT:
            errors.append(f"{f.filename}: unsupported type {ext}")
            continue
        safe = secure_filename(f.filename) or f"image{ext}"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique = f"{ts}_{uuid.uuid4().hex[:8]}_{safe}"
        out_path = os.path.join(UPLOAD_DIR, unique)
        try:
            f.save(out_path)
            saved.append({"filename": unique, "url": f"/static/uploads/{unique}"})
        except Exception as e:
            errors.append(f"{f.filename}: save failed: {e}")

    if not saved:
        return jsonify({"status": "error", "message": "; ".join(errors) or "no valid files"}), 400

    # Back-compat: одиночное поле как раньше
    first = saved[0]
    return jsonify({
        "status": "ok",
        "url": first["url"],
        "filename": first["filename"],
        "files": saved,
        "errors": errors,
    })


# ───────────── Self-dev ─────────────

@app.route('/api/self/modules')
def api_self_modules():
    try:
        mods = self_list_modules()
        return jsonify({"status": "ok", "modules": mods})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e), "modules": []}), 500


@app.route('/api/self/module')
def api_self_module():
    path = request.args.get("path", "")
    try:
        src = read_own_module(path)
        return jsonify({"status": "ok", "path": path, "source": src})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@app.route('/api/self/history')
def api_self_history():
    return jsonify(self_list_history(limit=50))


# ───────────── Giant API ─────────────

@app.route('/api/proactive', methods=['GET'])
def api_proactive_get():
    return jsonify(proactive.pending())


@app.route('/api/proactive/mark', methods=['POST'])
def api_proactive_mark():
    data = request.get_json(silent=True) or {}
    return jsonify({"result": proactive.mark(int(data.get("id", 0)), data.get("status", "done"))})


@app.route('/api/proactive/think', methods=['POST'])
def api_proactive_think():
    return jsonify(proactive.think_once())


@app.route('/api/skills', methods=['GET'])
def api_skills_list():
    return jsonify(skills_mod.list_skills())


@app.route('/api/skills/run', methods=['POST'])
def api_skills_run():
    data = request.get_json(silent=True) or {}
    return jsonify({"result": skills_mod.call(data.get("name", ""), data.get("args", {}))})


@app.route('/api/docs/search', methods=['POST'])
def api_docs_search():
    data = request.get_json(silent=True) or {}
    return jsonify(doc_index.docs_search(data.get("query", ""), k=int(data.get("k", 5))))


@app.route('/api/docs/index', methods=['POST'])
def api_docs_index():
    data = request.get_json(silent=True) or {}
    return jsonify(doc_index.index_paths(paths=data.get("paths"), max_files=int(data.get("max_files", 5000))))


@app.route('/api/docs/stats', methods=['GET'])
def api_docs_stats():
    return jsonify(doc_index.docs_stats())


@app.route('/api/kg/query', methods=['POST'])
def api_kg_query():
    data = request.get_json(silent=True) or {}
    return jsonify({"result": kg.graph_query(data.get("question", ""))})


@app.route('/api/kg/stats', methods=['GET'])
def api_kg_stats():
    return jsonify(kg.kg_stats())


@app.route('/api/workflows', methods=['GET'])
def api_workflows_list():
    return jsonify([{"name": w["name"], "trigger": w.get("trigger", {})}
                     for w in wf_engine.discover()])


@app.route('/api/workflows/run', methods=['POST'])
def api_workflows_run():
    data = request.get_json(silent=True) or {}
    return jsonify(wf_engine.run_by_name(data.get("name", "")))


@app.route('/api/feedback', methods=['POST'])
def api_feedback():
    data = request.get_json(silent=True) or {}
    rating = int(data.get("rating", 0))
    fb_id = learning.add_feedback(data.get("message_id"), data.get("user_query"), data.get("assistant_reply"), rating, data.get("comment"))
    ab_trial_id = data.get("ab_trial_id")
    if ab_trial_id:
        try:
            ab_testing.record_feedback(ab_trial_id, rating)
        except Exception:
            pass
    return jsonify({"ok": True, "id": fb_id})


@app.route('/api/feedback/stats')
def api_feedback_stats():
    return jsonify(learning.feedback_stats())


@app.route('/api/lessons')
def api_lessons():
    return jsonify(learning.list_lessons(50))


# ───────────── File analyzer / Triage / Webhooks / Soul / CTI / Code audit ─────────────

@app.route('/api/file/analyze', methods=['POST'])
def api_file_analyze():
    """Принимает либо path (string), либо файл в form-data 'file'."""
    data_json = request.get_json(silent=True) or {}
    path = data_json.get("path") or ""
    if not path and 'file' in request.files:
        f = request.files['file']
        if f and f.filename:
            import time as _t
            safe = secure_filename(f.filename) or "file.bin"
            unique = f"{int(_t.time())}_{uuid.uuid4().hex[:8]}_{safe}"
            out_path = os.path.join(UPLOAD_DIR, unique)
            f.save(out_path)
            path = out_path
    if not path or not os.path.isfile(path):
        return jsonify({"status": "error", "message": "no file path"}), 400
    try:
        report = file_analyzer.analyze_file(path)
        return jsonify({"status": "ok", "path": path, "report": report})
    except Exception as e:
        logger.exception("file analyze")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/triage/text', methods=['POST'])
def api_triage_text():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    source = data.get("source", "manual")
    if not text:
        return jsonify({"status": "error", "message": "no text"}), 400
    try:
        report = triage.triage_alert_markdown(text, source=source)
        return jsonify({"status": "ok", "report": report})
    except Exception as e:
        logger.exception("triage")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/hook/siem', methods=['POST'])
def api_hook_siem():
    """Webhook для SIEM (Splunk/QRadar/ELK)."""
    data = request.get_json(silent=True) or {}
    text = data.get("alert") or data.get("message") or str(data)[:4000]
    try:
        report = triage.triage_alert_markdown(str(text), source="siem")
        # Push в чат
        socketio.emit('proactive_message', {'text': report[:8000], 'kind': 'siem_alert'})
        # Сохранить как наблюдение для soul
        soul.note_observation(f"SIEM alert обработан, см. чат", priority="high")
        return jsonify({"status": "ok", "report": report})
    except Exception as e:
        logger.exception("siem hook")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/hook/phish', methods=['POST'])
def api_hook_phish():
    """Webhook для входящих фишинговых репортов."""
    data = request.get_json(silent=True) or {}
    text = data.get("body") or data.get("text") or ""
    headers = data.get("headers", "")
    full = f"{headers}\n\n{text}"
    try:
        report = triage.triage_alert_markdown(full, source="phish")
        socketio.emit('proactive_message', {'text': report[:8000], 'kind': 'phish_report'})
        soul.note_observation("Phishing-репорт обработан", priority="med")
        return jsonify({"status": "ok", "report": report})
    except Exception as e:
        logger.exception("phish hook")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/soul/status')
def api_soul_status():
    try:
        return jsonify({"status": "ok", **soul.user_facing_status()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/cti/digest')
def api_cti_digest():
    try:
        from core import cti_feed
        report = cti_feed.daily_digest()
        return jsonify({"status": "ok", "report": report})
    except Exception as e:
        logger.exception("cti digest")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/world/standup')
def api_world_standup():
    try:
        from core import world_model as wm
        offset = int(request.args.get("day", 0))
        return jsonify({"status": "ok", "report": wm.standup(day_offset=offset)})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/world/incidents')
def api_world_incidents():
    try:
        from core import world_model as wm
        return jsonify({"status": "ok", "incidents": wm.get_incidents()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/world/iocs')
def api_world_iocs():
    try:
        from core import world_model as wm
        return jsonify({"status": "ok", "iocs": wm.get_iocs()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/world/todos')
def api_world_todos():
    try:
        from core import world_model as wm
        return jsonify({"status": "ok", "todos": wm.get_todos()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/world/heatmap')
def api_world_heatmap():
    try:
        from core import world_model as wm
        return jsonify({"status": "ok", "heatmap": wm.get_heatmap()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/cti/match')
def api_cti_match():
    try:
        from core import cti_feed
        return jsonify({"status": "ok", "matches": cti_feed.daily_match()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/phish/scan', methods=['POST'])
def api_phish_scan():
    try:
        from core import phish_kit
        data = request.get_json(silent=True) or {}
        url_or_path = data.get("url") or data.get("path") or ""
        return jsonify({"status": "ok", "scan": phish_kit.scan(url_or_path)})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/triage/parallel', methods=['POST'])
def api_triage_parallel():
    try:
        from core import triage_async
        data = request.get_json(silent=True) or {}
        text = data.get("text") or ""
        return jsonify({"status": "ok", "report": triage_async.parallel_report(text)})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/pcap/yara', methods=['POST'])
def api_pcap_yara():
    try:
        from core import pcap_to_yara
        data = request.get_json(silent=True) or {}
        path = data.get("path") or ""
        return jsonify({"status": "ok", "yara": pcap_to_yara.yara_from_pcap(path)})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/soul/diary')
def api_soul_diary():
    try:
        from core import diary
        day = request.args.get("day")
        if day:
            return jsonify({"status": "ok", "diary": diary.read_diary(day)})
        return jsonify({"status": "ok", "diary": diary.list_diary()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/soul/diary/write', methods=['POST'])
def api_soul_diary_write():
    try:
        from core import diary
        return jsonify({"status": "ok", "path": diary.write_today()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/code/audit', methods=['POST'])
def api_code_audit():
    data = request.get_json(silent=True) or {}
    path = (data.get("path") or "").strip()
    if not path:
        return jsonify({"status": "error", "message": "no path"}), 400
    try:
        from core import code_audit
        if os.path.isdir(path):
            report = code_audit.audit_dir(path)
        elif os.path.isfile(path):
            report = code_audit.audit_file(path)
        else:
            return jsonify({"status": "error", "message": "path not found"}), 400
        return jsonify({"status": "ok", "report": report})
    except Exception as e:
        logger.exception("code audit")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/confirm', methods=['POST'])
def api_confirm():
    from core import action_safety as _safety
    data = request.get_json(silent=True) or {}
    confirm_id = data.get("confirm_id")
    decision = data.get("decision")
    res = _safety.resolve(confirm_id, decision)
    return jsonify(res)


@app.route('/api/confirm/list')
def api_confirm_list():
    from core import action_safety as _safety
    return jsonify(_safety.list_pending())


# ───────────── Telegram Control REST API ─────────────

@app.route('/api/tg/morning/run', methods=['POST'])
def api_tg_morning_run():
    try:
        return jsonify({"ok": True, "result": tg_morning.send_morning_brief_now()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/tg/morning/update', methods=['POST'])
def api_tg_morning_update():
    try:
        return jsonify({"ok": True, "result": tg_morning.update_morning_brief()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/tg/state', methods=['GET'])
def api_tg_state():
    return jsonify({
        "control_enabled": TG_CONTROL_ENABLED,
        "control_started": tg_control._started,
        "self_ids_tracked": len(tg_control._self_ids),
        "morning_enabled": TG_MORNING_ENABLED,
        "morning_state": tg_morning._load_state(),
        "style_stats": tg_style.tg_style_stats(),
    })


@app.route('/api/tg/style/refresh', methods=['POST'])
def api_tg_style_refresh():
    data = request.get_json(silent=True) or {}
    try:
        result = tg_style.tg_style_refresh(int(data.get("limit_per_channel", 200)))
        return jsonify({"ok": True, "result": result})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/tg/post', methods=['POST'])
def api_tg_post():
    data = request.get_json(silent=True) or {}
    topic = data.get("topic", "")
    if not topic:
        return jsonify({"ok": False, "error": "topic обязателен"}), 400
    category = data.get("category")
    target_url = data.get("target_url")
    dry_run = bool(data.get("dry_run", True))
    try:
        if target_url:
            res = post_writer.write_post_and_publish(
                topic, target_url=target_url, category=category, dry_run=dry_run
            )
        else:
            res = post_writer.write_post(topic, category=category)
        return jsonify({"ok": True, "result": res})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/tg/join', methods=['POST'])
def api_tg_join():
    from core.telegram_agent import tg_join_channel
    data = request.get_json(silent=True) or {}
    url = data.get("url", "")
    if not url:
        return jsonify({"ok": False, "error": "url обязателен"}), 400
    return jsonify({"ok": True, "result": tg_join_channel(url)})


# ───────────── WebSocket ─────────────

class CancelToken:
    def __init__(self):
        self.is_cancelled = False

    def cancel(self):
        self.is_cancelled = True

active_generations = {}


@socketio.on('cancel_generation')
def handle_cancel_generation():
    sid = request.sid
    if sid in active_generations:
        active_generations[sid].cancel()
        logger.info(f"Cancellation requested for session {sid}")


@socketio.on('user_message')
def handle_user_message(data):
    data = data or {}
    text = (data.get('message') or '').strip()
    image_url = (data.get('image_url') or '').strip()
    image_urls_raw = data.get('image_urls') or []
    if isinstance(image_urls_raw, str):
        image_urls_raw = [image_urls_raw]
    image_urls = [u for u in (image_urls_raw or []) if isinstance(u, str) and u.strip()]
    # back-compat: если есть только image_url — добавим в список
    if image_url and image_url not in image_urls:
        image_urls.insert(0, image_url)
    if not image_url and image_urls:
        image_url = image_urls[0]
    if not text and not image_url and not image_urls:
        return

    log_text = text or (f"[картинки x{len(image_urls)}]" if len(image_urls) > 1 else f"[картинка] {image_url}")
    add_message("user", log_text)

    # Pack v6: параллельный чат — тяжёлые задачи в фон (orchestrator), чат остаётся свободен.
    # Они НЕ отменяются при следующем сообщении — работают параллельно разговору.
    if text and not image_url and not image_urls:
        try:
            from core import chat_router
            if chat_router.classify(text) == "background":
                _sid = request.sid
                r = chat_router.handle(text, emit=lambda payload, s=_sid: socketio.emit(
                    'assistant_message',
                    {'text': payload.get('text', ''), 'engine': 'orchestrator', 'task_id': payload.get('task_id')},
                    to=s))
                add_message("assistant", r['reply'])
                emit('assistant_message', {'text': r['reply'], 'engine': 'orchestrator-ack', 'task_id': r.get('task_id')})
                emit('msg_status', {'status': 'idle'})
                return
        except Exception as _e:
            logger.warning(f"chat_router fail: {_e}")

    sid = request.sid
    # Cancel any previous active generation in this session
    if sid in active_generations:
        active_generations[sid].cancel()

    token = CancelToken()
    active_generations[sid] = token

    emit('msg_status', {'status': 'typing'})

    prompt = text
    # Start thread-safe background task with separate prompt and image_url parameters
    socketio.start_background_task(
        target=process_user_message_async,
        sid=sid,
        prompt=prompt or ("Что на картинках?" if len(image_urls) > 1 else "Что на картинке?"),
        image_url=image_url,
        image_urls=image_urls,
        token=token,
    )


def process_user_message_async(sid, prompt, image_url, token, image_urls=None):
    import time
    start_time = time.time()
    
    def on_chunk(chunk_text):
        if token.is_cancelled:
            return
        socketio.emit('msg_chunk', {'chunk': chunk_text}, to=sid)
        
    def heartbeat_loop():
        while not token.is_cancelled:
            time.sleep(3.0)
            if token.is_cancelled:
                break
            elapsed = int(time.time() - start_time)
            socketio.emit('msg_status', {'status': 'still_thinking', 'elapsed': elapsed}, to=sid)
            
    # Start concurrent heartbeat loop
    socketio.start_background_task(target=heartbeat_loop)
    
    try:
        result = cortex.think(
            prompt,
            image_url=image_url,
            image_urls=image_urls,
            on_chunk_callback=on_chunk,
            cancel_token=token,
            trace_emit=lambda ev, p: socketio.emit(ev, p, to=sid),
        )
        
        # Mark as done / stop heartbeat
        if not token.is_cancelled:
            token.cancel()
        else:
            active_generations.pop(sid, None)
            return
            
        reply = result.get("reply", "")
        actions = result.get("actions_taken", [])
        engine = result.get("engine", "Mistral")
        patch = result.get("patch")
        
        add_message("assistant", reply)
        
        payload = {
            'reply': reply,
            'actions': actions,
            'engine': engine,
            'brain_location': result.get('brain_location'),
            'latency_ms': result.get('latency_ms'),
            'trace': result.get('trace', []),
        }
        if patch:
            payload['patch'] = patch
            
        socketio.emit('assistant_message', payload, to=sid)
    except Exception as e:
        token.cancel()
        logger.error(f"Brain failure in async processing: {e}")
        socketio.emit('assistant_message', {
            'reply': f"Сбой в моём мозгу: {e}",
            'actions': [],
            'engine': 'Error',
        }, to=sid)
    finally:
        active_generations.pop(sid, None)


@socketio.on('patch_decision')
def handle_patch_decision(data):
    d = data or {}
    pid_raw = d.get("id")
    action = (d.get("action") or "").lower().strip()
    try:
        pid = int(pid_raw)
    except (TypeError, ValueError):
        emit('patch_resolved', {"status": "error", "message": "id некорректен."})
        return
    if action == "apply":
        res = apply_pending_patch(pid)
        if res.get("status") == "ok":
            msg = f"Применила изменение в {res.get('file')}. Резервная копия — {res.get('backup')}. Перезапусти меня (или перезагрузи модуль), чтобы новый код заработал."
            add_message("assistant", msg)
            emit('patch_resolved', {"status": "ok", "id": pid, "message": msg})
        else:
            emit('patch_resolved', {"status": "error", "id": pid, "message": res.get("message", "Не получилось.")})
    elif action == "discard":
        res = discard_pending_patch(pid)
        msg = "Хорошо, отменила предложение."
        add_message("assistant", msg)
        emit('patch_resolved', {"status": res.get("status", "ok"), "id": pid, "message": msg})
    else:
        emit('patch_resolved', {"status": "error", "message": f"неизвестное действие {action}"})


@socketio.on('connect')
def handle_connect():
    history = get_recent_messages(limit=20)
    emit('chat_history', history)


# ───────────── Live режим: голос + screen ─────────────

@socketio.on('live_audio')
def handle_live_audio(data):
    """
    Принимает аудио чанк (например, webm/opus blob от MediaRecorder), 
    транскрибирует, отправляет в brain, возвращает текст + опционально TTS.
    
    data = {"audio": <base64>, "format": "webm|wav", "with_tts": True/False}
    """
    import base64
    try:
        audio_b64 = data.get("audio", "")
        fmt = data.get("format", "webm")
        if not audio_b64:
            emit('live_error', {"message": "empty audio"})
            return
        audio_bytes = base64.b64decode(audio_b64)
        suffix = f".{fmt}"
        text = voice_live.stt_transcribe_bytes(audio_bytes, language="ru", suffix=suffix)
        if not text:
            emit('live_error', {"message": "не услышала"})
            return
        emit('live_transcript', {"text": text})

        # Прогоняем через мозг
        result = cortex.think(text)
        reply = result.get("reply", "")
        emit('live_reply', {
            "text": reply,
            "engine": result.get("engine"),
            "actions": result.get("actions_taken", []),
        })
        add_message("user", text)
        add_message("assistant", reply)

        # TTS опционально
        if data.get("with_tts"):
            wav_path = voice_live.tts_speak(reply)
            if wav_path and os.path.exists(wav_path):
                with open(wav_path, "rb") as f:
                    wav_b64 = base64.b64encode(f.read()).decode()
                emit('live_tts', {"audio": wav_b64, "format": "wav"})
    except Exception as e:
        logger.error(f"live_audio error: {e}")
        emit('live_error', {"message": str(e)})


@socketio.on('live_screen')
def handle_live_screen(data):
    """
    Принимает PNG-base64 кадр экрана + опциональный вопрос → Среда «смотрит»
    через vision модель и возвращает описание.
    
    data = {"image": "<base64>", "question": "что на экране?"}
    """
    import base64
    import tempfile
    try:
        img_b64 = data.get("image", "")
        question = data.get("question", "Что на экране? Кратко.")
        if not img_b64:
            return
        if "," in img_b64:
            img_b64 = img_b64.split(",", 1)[1]
        raw = base64.b64decode(img_b64)
        # сохраняем во временный файл
        from config import DATA_DIR
        import time
        path = os.path.join(DATA_DIR, f"_live_screen_{int(time.time()*1000)}.png")
        with open(path, "wb") as f:
            f.write(raw)
        description = voice_live.vision_describe(path, question=question)
        try:
            os.remove(path)
        except Exception:
            pass
        emit('live_vision', {"description": description})
    except Exception as e:
        logger.error(f"live_screen error: {e}")
        emit('live_error', {"message": str(e)})


# ───────────── Live: новые звонок-сессии (LiveSession-протокол) ─────────────
# sid → LiveSession. Создаётся по 'live_start', умирает по 'live_stop' / disconnect.
LIVE_SESSIONS: dict[str, _live_session.LiveSession] = {}


def _make_emitter(sid):
    """Возвращает функцию emit(event, payload) для конкретного sid."""
    def _emit(event_name, payload):
        try:
            socketio.emit(event_name, payload, to=sid)
        except Exception as e:
            logger.error(f"emit {event_name} → {sid} fail: {e}")
    return _emit


@socketio.on('live_start')
def handle_live_start(data):
    sid = request.sid
    data = data or {}
    tts = bool(data.get('tts', True))
    lang = data.get('lang', 'ru')
    # если уже была — закрываем
    old = LIVE_SESSIONS.pop(sid, None)
    if old:
        try: old.close()
        except Exception: pass
    sess = _live_session.LiveSession(sid=sid, emit_fn=_make_emitter(sid),
                                     tts_enabled=tts, language=lang)
    LIVE_SESSIONS[sid] = sess
    emit('live_ready', {"sid": sid, "tts": tts, "lang": lang})


@socketio.on('live_stop')
def handle_live_stop():
    sid = request.sid
    sess = LIVE_SESSIONS.pop(sid, None)
    if sess:
        sess.close()
    emit('live_stopped', {"sid": sid})


@socketio.on('live_audio_chunk')
def _live_audio_chunk(data):
    sid = request.sid
    sess = LIVE_SESSIONS.get(sid)
    if not sess:
        return
    # data — либо bytes (бинарный канал socket.io), либо dict с pcm в base64
    try:
        chunk = data.get("pcm") if isinstance(data, dict) else data
        if isinstance(chunk, str):
            # base64
            import base64 as _b64
            if "," in chunk:
                chunk = chunk.split(",", 1)[1]
            chunk = _b64.b64decode(chunk)
        if not chunk:
            return
        sess.feed_audio(bytes(chunk))
    except Exception as e:
        logger.error(f"live_audio_chunk err: {e}")


@socketio.on('live_screen_frame')
def handle_live_screen_frame(data):
    """Принимает JPEG кадр в base64. Кладётся в slot, отдельно НЕ обрабатывается."""
    sid = request.sid
    sess = LIVE_SESSIONS.get(sid)
    if not sess:
        return
    try:
        img = data.get("image", "") if isinstance(data, dict) else ""
        if img:
            sess.feed_screen(img)
    except Exception as e:
        logger.error(f"live_screen_frame err: {e}")


@socketio.on('live_interrupt')
def handle_live_interrupt():
    sid = request.sid
    sess = LIVE_SESSIONS.get(sid)
    if sess:
        sess.interrupt(reason="user_request")


@socketio.on('live_set_tts')
def handle_live_set_tts(data):
    sid = request.sid
    sess = LIVE_SESSIONS.get(sid)
    if sess and isinstance(data, dict):
        sess.set_tts(bool(data.get('tts', True)))


# ───────────── Browser-live: Среда кликает в браузере ─────────────
@socketio.on('browser_live_toggle')
def _browser_live_toggle():
    sid = request.sid
    try:
        from core import browser_live as _bl
    except Exception as e:
        emit('browser_live_status', {"active": False, "error": str(e)})
        return

    if _bl.is_active():
        _bl.stop()
        active = False
    else:
        _bl.start(emit_fn=lambda ev, payload: socketio.emit(ev, payload))
        active = True

    emit('browser_live_status', {"active": active}, to=sid)


@socketio.on('disconnect')
def _on_disconnect():
    sid = request.sid
    sess = LIVE_SESSIONS.pop(sid, None)
    if sess:
        try: sess.close()
        except Exception: pass


def _broadcast_reminder(reminder):
    """Pushed when a reminder fires (called by scheduler)."""
    try:
        socketio.emit('reminder_fired', {
            "id": reminder["id"],
            "text": reminder["text"],
            "fire_at": reminder["fire_at"],
        })
    except Exception as e:
        logger.error(f"Reminder broadcast failed: {e}")



# ═══════════ Pack v3 REST endpoints ═══════════

@app.route('/api/council/ask', methods=['POST'])
def api_council_ask():
    data = request.get_json(silent=True) or {}
    q = (data.get('question') or '').strip()
    rounds = int(data.get('rounds', 1))
    if not q:
        return jsonify({'status': 'error', 'message': 'no question'}), 400
    try:
        from core import council
        result = council.debate(q, rounds=rounds)
        return jsonify({'status': 'ok', **result})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/hunter/start', methods=['POST'])
def api_hunter_start():
    data = request.get_json(silent=True) or {}
    try:
        from core import hunter
        return jsonify({'status': 'ok', 'message': hunter.start(interval_min=int(data.get('interval_min', 30)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/hunter/stop', methods=['POST'])
def api_hunter_stop():
    try:
        from core import hunter
        return jsonify({'status': 'ok', 'message': hunter.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/hunter/status')
def api_hunter_status():
    try:
        from core import hunter
        return jsonify({'status': 'ok', **hunter.status()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/hunter/digest')
def api_hunter_digest():
    try:
        from core import hunter
        return jsonify({'status': 'ok', 'digest': hunter.digest(hours=int(request.args.get('hours', 12)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/hunter/run_now', methods=['POST'])
def api_hunter_run_now():
    try:
        from core import hunter
        r = hunter.run_one_pass()
        return jsonify({'status': 'ok', 'findings_count': len(r['findings']), 'elapsed_sec': r['elapsed_sec']})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/osint/reverse', methods=['POST'])
def api_osint_reverse():
    data = request.get_json(silent=True) or {}
    ioc = (data.get('ioc') or '').strip()
    if not ioc:
        return jsonify({'status': 'error', 'message': 'no ioc'}), 400
    try:
        from core import inverse_osint
        return jsonify({'status': 'ok', 'result': inverse_osint.reverse_lookup(ioc)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/globe/pulses')
def api_globe_pulses():
    try:
        from core import threat_globe
        return jsonify({'status': 'ok', 'pulses': threat_globe.collect_pulses(max_items=int(request.args.get('max', 80)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/globe/stats')
def api_globe_stats():
    try:
        from core import threat_globe
        return jsonify({'status': 'ok', **threat_globe.stats_overlay()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/emul/groups')
def api_emul_groups():
    try:
        from core import emulation_lab
        return jsonify({'status': 'ok', 'groups': emulation_lab.list_groups()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/emul/run', methods=['POST'])
def api_emul_run():
    data = request.get_json(silent=True) or {}
    try:
        from core import emulation_lab
        return jsonify({'status': 'ok', 'report': emulation_lab.emulate(
            (data.get('group') or '').strip(),
            mode=(data.get('mode') or 'dryrun').strip())})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/predictive/now')
def api_predictive_now():
    try:
        from core import predictive
        return jsonify({
            'status': 'ok',
            'forecast': predictive.forecast_now(),
            'overview': predictive.daily_overview(),
            'recommendations': predictive.recommendations(),
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/bait/scan', methods=['POST'])
def api_bait_scan():
    data = request.get_json(silent=True) or {}
    try:
        from core import bait_detector
        return jsonify({'status': 'ok', 'result': bait_detector.scan(data.get('text', ''))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/ensemble/ask', methods=['POST'])
def api_ensemble_ask():
    data = request.get_json(silent=True) or {}
    q = (data.get('question') or '').strip()
    if not q:
        return jsonify({'status': 'error', 'message': 'no question'}), 400
    try:
        from core import llm_ensemble
        return jsonify({'status': 'ok', **llm_ensemble.ask_ensemble(q)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/selfmod/scan', methods=['POST'])
def api_selfmod_scan():
    try:
        from core import self_modify
        proposals = self_modify.generate_proposals()
        return jsonify({'status': 'ok', 'proposals_count': len(proposals)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/selfmod/list')
def api_selfmod_list():
    try:
        from core import self_modify
        return jsonify({'status': 'ok', 'proposals': self_modify.list_proposals(
            status=request.args.get('status', 'pending'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/selfmod/approve', methods=['POST'])
def api_selfmod_approve():
    data = request.get_json(silent=True) or {}
    try:
        from core import self_modify
        return jsonify({'status': 'ok', 'message': self_modify.approve(
            data.get('id', ''), do_git_commit=bool(data.get('git', False)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/appsec/pentest', methods=['POST'])
def api_appsec_pentest():
    data = request.get_json(silent=True) or {}
    target = (data.get('target') or '').strip()
    if not target:
        return jsonify({'status': 'error', 'message': 'no target'}), 400
    try:
        from core import appsec_pentest
        return jsonify({'status': 'ok', 'result': appsec_pentest.pentest(
            target, deep=bool(data.get('deep', False)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/persona/list')
def api_voice_persona_list():
    try:
        from core import voice_persona
        return jsonify({
            'status': 'ok',
            'personas': voice_persona.list_personas(),
            'active': voice_persona.get_active(),
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/persona/set', methods=['POST'])
def api_persona_set():
    data = request.get_json(silent=True) or {}
    try:
        from core import voice_persona
        return jsonify({'status': 'ok', 'message': voice_persona.set_persona(data.get('name', 'default'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/netmon/start', methods=['POST'])
def api_netmon_start():
    try:
        from core import net_monitor
        return jsonify({'status': 'ok', 'message': net_monitor.start(
            iface=(request.get_json(silent=True) or {}).get('iface'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/netmon/status')
def api_netmon_status():
    try:
        from core import net_monitor
        return jsonify({'status': 'ok', **net_monitor.status()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/netmon/alerts')
def api_netmon_alerts():
    try:
        from core import net_monitor
        return jsonify({'status': 'ok', 'alerts': net_monitor.recent_alerts(
            hours=int(request.args.get('hours', 24)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/cti/story_morning')
def api_cti_morning():
    try:
        from core import cti_narrator
        return jsonify({'status': 'ok', 'story': cti_narrator.morning_story()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/graph/data')
def api_graph_data():
    try:
        from core import graph_rag
        return jsonify({'status': 'ok', **graph_rag.graph_for_visualization(
            limit_nodes=int(request.args.get('limit', 200)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/graph/stats')
def api_graph_stats():
    try:
        from core import graph_rag
        return jsonify({'status': 'ok', **graph_rag.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/graph/search')
def api_graph_search():
    try:
        from core import graph_rag
        return jsonify({'status': 'ok', 'results': graph_rag.search_node(
            request.args.get('q', ''), limit=int(request.args.get('limit', 20)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# Page routes for new HUD pages
@app.route('/globe')
def globe_page():
    return render_template('globe.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


@app.route('/council')
def council_page():
    return render_template('council.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


@app.route('/graph')
def graph_page():
    return render_template('graph.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


# ───────────── Timeline (time-scrubber) ─────────────

@app.route('/timeline')
def timeline_page():
    return render_template('timeline.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


@app.route('/api/timeline')
def api_timeline():
    try:
        from core import timeline
        since = request.args.get('since', type=float)
        until = request.args.get('until', type=float)
        limit = request.args.get('limit', default=300, type=int)
        kinds = request.args.get('kinds')
        kinds_list = [k for k in (kinds.split(',') if kinds else []) if k]
        events = timeline.fetch(since_ts=since, until_ts=until,
                                kinds=kinds_list or None, limit=limit)
        return jsonify({'status': 'ok', 'events': events, 'count': len(events)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/timeline/event/<path:event_id>')
def api_timeline_event(event_id: str):
    try:
        from core import timeline
        ev = timeline.event(event_id)
        if not ev:
            return jsonify({'status': 'not_found'}), 404
        return jsonify({'status': 'ok', 'event': ev})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/timeline/stats')
def api_timeline_stats():
    try:
        from core import timeline
        hours = request.args.get('hours', default=48, type=int)
        return jsonify({'status': 'ok', **timeline.stats(hours=hours)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ───────────── Screen Buddy (двойник экрана) ─────────────

@app.route('/api/screen_buddy/start', methods=['POST'])
def api_buddy_start():
    try:
        from core import screen_buddy
        data = request.get_json(silent=True) or {}
        if data.get('interval') or data.get('cooldown'):
            screen_buddy.config(interval=data.get('interval'), cooldown=data.get('cooldown'))
        return jsonify({'status': 'ok', **screen_buddy.start(socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/screen_buddy/stop', methods=['POST'])
def api_buddy_stop():
    try:
        from core import screen_buddy
        return jsonify({'status': 'ok', **screen_buddy.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/screen_buddy/status')
def api_buddy_status():
    try:
        from core import screen_buddy
        return jsonify({'status': 'ok', 'running': screen_buddy.is_running(),
                        'config': screen_buddy.config()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ───────────── Reflection Digests ─────────────

@app.route('/api/digest/morning', methods=['POST', 'GET'])
def api_digest_morning():
    try:
        from core import reflection_digest
        d = reflection_digest.build_morning_digest(save=True)
        return jsonify({'status': 'ok', **d})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/digest/evening', methods=['POST', 'GET'])
def api_digest_evening():
    try:
        from core import reflection_digest
        d = reflection_digest.build_evening_digest(save=True)
        return jsonify({'status': 'ok', **d})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/digest/list')
def api_digest_list():
    try:
        from core import reflection_digest
        return jsonify({'status': 'ok', 'digests': reflection_digest.list_recent(limit=14)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ═══════════════════════════════════════════════════════════════
# JARVIS-pack v1 (37 features) — все новые API ниже
# ═══════════════════════════════════════════════════════════════

# ─── Planner Hier ───────────────────────────────────────────────

@app.route('/api/planner/plan', methods=['POST'])
def api_planner_plan():
    try:
        from core import planner_hier
        d = request.get_json(force=True) or {}
        plan = planner_hier.build_plan(d.get('user_message', ''), d.get('context_hint', ''))
        return jsonify({'status': 'ok', 'plan': plan})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/planner/execute/<plan_id>', methods=['POST'])
def api_planner_execute(plan_id):
    try:
        from core import planner_hier
        plan = planner_hier.get_plan(plan_id)
        if not plan:
            return jsonify({'status': 'error', 'message': 'not_found'}), 404
        result = planner_hier.execute(plan, emit=socketio.emit)
        return jsonify({'status': 'ok', 'result': result})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/planner/recent')
def api_planner_recent():
    try:
        from core import planner_hier
        return jsonify({'status': 'ok', 'plans': planner_hier.list_recent(limit=30)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/planner/get/<plan_id>')
def api_planner_get(plan_id):
    try:
        from core import planner_hier
        p = planner_hier.get_plan(plan_id)
        return jsonify({'status': 'ok' if p else 'not_found', 'plan': p}), (200 if p else 404)
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Failure Cases ──────────────────────────────────────────────

@app.route('/api/failures/stats')
def api_failures_stats():
    try:
        from core import failure_cases
        return jsonify({'status': 'ok', 'stats': failure_cases.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Budget ─────────────────────────────────────────────────────

@app.route('/api/budget/presets')
def api_budget_presets():
    try:
        from core import budget
        return jsonify({'status': 'ok',
                        'presets': {k: v.to_dict() for k, v in budget.PRESETS.items()}})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Episodic memory ────────────────────────────────────────────

@app.route('/api/memory/episodes')
def api_memory_episodes():
    try:
        from core import episodic_memory
        return jsonify({'status': 'ok', 'episodes': episodic_memory.list_recent(limit=50),
                        'stats': episodic_memory.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/memory/episode/<eid>')
def api_memory_episode(eid):
    try:
        from core import episodic_memory
        ep = episodic_memory.get_episode(eid)
        return jsonify({'status': 'ok', 'episode': ep}) if ep else \
               (jsonify({'status': 'not_found'}), 404)
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/memory/recall')
def api_memory_recall():
    try:
        from core import episodic_memory
        q = request.args.get('q', '')
        k = int(request.args.get('k', 5))
        return jsonify({'status': 'ok', 'results': episodic_memory.recall(q, k)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Forgetting curve ──────────────────────────────────────────

@app.route('/api/forgetting/active')
def api_forgetting_active():
    try:
        from core import forgetting_curve
        return jsonify({'status': 'ok', 'facts': forgetting_curve.active_facts()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/forgetting/tick', methods=['POST'])
def api_forgetting_tick():
    try:
        from core import forgetting_curve
        return jsonify({'status': 'ok', 'tick': forgetting_curve.scheduler_tick()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Cross-modal recall ────────────────────────────────────────

@app.route('/api/crossmodal/recall')
def api_crossmodal_recall():
    try:
        from core import cross_modal_recall
        q = request.args.get('q', '')
        k = int(request.args.get('k', 5))
        return jsonify({'status': 'ok', 'results': cross_modal_recall.recall(q, k),
                        'stats': cross_modal_recall.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Self distillation ─────────────────────────────────────────

@app.route('/api/distill/build', methods=['POST'])
def api_distill_build():
    try:
        from core import self_distillation
        days = int((request.get_json(silent=True) or {}).get('days_back', 7))
        return jsonify({'status': 'ok', 'result': self_distillation.build_dataset(days)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/distill/stats')
def api_distill_stats():
    try:
        from core import self_distillation
        return jsonify({'status': 'ok', 'stats': self_distillation.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Auto-skill authoring ──────────────────────────────────────

@app.route('/api/autoskill/author', methods=['POST'])
def api_autoskill_author():
    try:
        from core import auto_skill_authoring
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': auto_skill_authoring.author_from_message(d.get('message', ''))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/autoskill/list')
def api_autoskill_list():
    try:
        from core import auto_skill_authoring
        return jsonify({'status': 'ok', 'skills': auto_skill_authoring.list_skills()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Plugin discovery ──────────────────────────────────────────

@app.route('/api/plugins/search')
def api_plugins_search():
    try:
        from core import plugin_discovery
        q = request.args.get('q', '')
        eco = request.args.get('ecosystem', 'python')
        return jsonify({'status': 'ok', 'results': plugin_discovery.search(q, eco, 8)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/plugins/install', methods=['POST'])
def api_plugins_install():
    try:
        from core import plugin_discovery
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': plugin_discovery.install(d.get('name'), d.get('ecosystem', 'python'),
                                                            confirm=bool(d.get('confirm')))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Bug self-report ───────────────────────────────────────────

@app.route('/api/bugs/issues')
def api_bugs_issues():
    try:
        from core import bug_self_report
        st = request.args.get('status', 'open')
        return jsonify({'status': 'ok', 'issues': bug_self_report.list_issues(st),
                        'stats': bug_self_report.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/bugs/group', methods=['POST'])
def api_bugs_group():
    try:
        from core import bug_self_report
        return jsonify({'status': 'ok', 'results': bug_self_report.group_and_analyze()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/bugs/resolve/<issue_id>', methods=['POST'])
def api_bugs_resolve(issue_id):
    try:
        from core import bug_self_report
        note = (request.get_json(silent=True) or {}).get('note', '')
        return jsonify({'status': 'ok', 'resolved': bug_self_report.resolve(issue_id, note)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Persona switch ────────────────────────────────────────────

@app.route('/api/persona/switch/list')
def api_persona_switch_list():
    try:
        from core import persona_switch
        return jsonify({'status': 'ok', 'personas': persona_switch.list_personas(),
                        'current': persona_switch.current()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/persona/switch', methods=['POST'])
def api_persona_switch():
    try:
        from core import persona_switch
        name = (request.get_json(force=True) or {}).get('name', '')
        return jsonify({'status': 'ok', 'result': persona_switch.switch(name)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/persona/current')
def api_persona_current():
    try:
        from core import persona_switch
        return jsonify({'status': 'ok', 'persona': persona_switch.current()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Council ───────────────────────────────────────────────────

@app.route('/api/council/debate', methods=['POST'])
def api_council_debate():
    try:
        from core import council
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'debate': council.debate(d.get('question', ''),
                                                 rounds=int(d.get('rounds', 3)),
                                                 emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/council/recent')
def api_council_recent():
    try:
        from core import council
        return jsonify({'status': 'ok', 'debates': council.list_recent()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/council/get/<did>')
def api_council_get(did):
    try:
        from core import council
        d = council.get(did)
        return jsonify({'status': 'ok' if d else 'not_found', 'debate': d}), (200 if d else 404)
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Agent-to-agent ────────────────────────────────────────────

@app.route('/api/a2a/init', methods=['POST'])
def api_a2a_init():
    try:
        from core import agent_to_agent
        return jsonify({'status': 'ok', 'keys': agent_to_agent.init_keys()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/a2a/peers')
def api_a2a_peers():
    try:
        from core import agent_to_agent
        return jsonify({'status': 'ok', 'peers': agent_to_agent.list_peers()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/a2a/peers/add', methods=['POST'])
def api_a2a_peers_add():
    try:
        from core import agent_to_agent
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': agent_to_agent.add_peer(d.get('handle', ''),
                                                          d.get('pubkey_b64', ''),
                                                          d.get('allowed_topics'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/a2a/send', methods=['POST'])
def api_a2a_send():
    try:
        from core import agent_to_agent
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': agent_to_agent.send(d.get('to', ''), d.get('topic', ''),
                                                       d.get('body') or {})})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/a2a/inbox', methods=['POST'])
def api_a2a_inbox():
    """Принимает входящие сообщения от других Сред."""
    try:
        from core import agent_to_agent
        env = request.get_json(force=True) or {}
        return jsonify({'status': 'ok', 'result': agent_to_agent.receive(env)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/a2a/messages')
def api_a2a_messages():
    try:
        from core import agent_to_agent
        return jsonify({'status': 'ok', 'messages': agent_to_agent.inbox()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Ghost / Public-Private ────────────────────────────────────

@app.route('/api/ghost/state')
def api_ghost_state():
    try:
        from core import ghost_mode
        return jsonify({'status': 'ok', 'active': ghost_mode.is_active()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/ghost/toggle', methods=['POST'])
def api_ghost_toggle():
    try:
        from core import ghost_mode
        d = request.get_json(silent=True) or {}
        enable = bool(d.get('enable')) if 'enable' in d else not ghost_mode.is_active()
        return jsonify({'status': 'ok',
                        'state': ghost_mode.enable(d.get('reason', 'manual')) if enable
                                 else ghost_mode.disable()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/public/post', methods=['POST'])
def api_public_post():
    try:
        from core import public_private_persona
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': public_private_persona.write_post(d.get('topic', ''),
                                                                     d.get('tone', 'informative'),
                                                                     d.get('length', 'medium'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Time-travel undo ──────────────────────────────────────────

@app.route('/api/undo/list')
def api_undo_list():
    try:
        from core import time_travel_undo
        return jsonify({'status': 'ok', 'ops': time_travel_undo.list_ops(),
                        'stats': time_travel_undo.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/undo/last', methods=['POST'])
def api_undo_last():
    try:
        from core import time_travel_undo
        n = int((request.get_json(silent=True) or {}).get('n', 1))
        return jsonify({'status': 'ok', 'results': time_travel_undo.undo_last(n)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Live coding pair ──────────────────────────────────────────

@app.route('/api/coding/event', methods=['POST'])
def api_coding_event():
    try:
        from core import live_coding_pair
        return jsonify({'status': 'ok',
                        'result': live_coding_pair.ingest_event(request.get_json(force=True) or {})})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/coding/suggest')
def api_coding_suggest():
    try:
        from core import live_coding_pair
        return jsonify({'status': 'ok',
                        'result': live_coding_pair.suggest(request.args.get('file', ''),
                                                            int(request.args.get('line', 0)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/coding/ask', methods=['POST'])
def api_coding_ask():
    try:
        from core import live_coding_pair
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': live_coding_pair.ask(d.get('file', ''),
                                                        int(d.get('line', 0)),
                                                        d.get('question', ''))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Dreams ────────────────────────────────────────────────────

@app.route('/api/dreams/tonight', methods=['POST'])
def api_dreams_tonight():
    try:
        from core import dream_sequences
        return jsonify({'status': 'ok', 'result': dream_sequences.dream_tonight()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/dreams/list')
def api_dreams_list():
    try:
        from core import dream_sequences
        return jsonify({'status': 'ok', 'dreams': dream_sequences.list_dreams()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Future cast ───────────────────────────────────────────────

@app.route('/api/futures/cast', methods=['POST'])
def api_futures_cast():
    try:
        from core import future_cast
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': future_cast.cast(d.get('hypothesis', ''),
                                                    int(d.get('horizon_days', 30)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/futures/list')
def api_futures_list():
    try:
        from core import future_cast
        return jsonify({'status': 'ok', 'casts': future_cast.list_recent_casts()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/futures/outcome/<cast_id>', methods=['POST'])
def api_futures_outcome(cast_id):
    try:
        from core import future_cast
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'ok': future_cast.report_actual_outcome(cast_id,
                                                                 d.get('which_scenario', ''),
                                                                 d.get('notes', ''))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Empathy ───────────────────────────────────────────────────

@app.route('/api/empathy/state')
def api_empathy_state():
    try:
        from core import empathy_mirror
        return jsonify({'status': 'ok', 'state': empathy_mirror.state()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Continuous conversation ───────────────────────────────────

@app.route('/api/cc/start', methods=['POST'])
def api_cc_start():
    try:
        from core import continuous_conversation
        return jsonify({'status': 'ok', 'state': continuous_conversation.start_window()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/cc/state')
def api_cc_state():
    try:
        from core import continuous_conversation
        return jsonify({'status': 'ok', 'state': continuous_conversation.stats()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/cc/stop', methods=['POST'])
def api_cc_stop():
    try:
        from core import continuous_conversation
        return jsonify({'status': 'ok', 'state': continuous_conversation.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Voice macros ──────────────────────────────────────────────

@app.route('/api/voice_macros/list')
def api_voice_macros_list():
    try:
        from core import voice_macros
        return jsonify({'status': 'ok', 'macros': voice_macros.list_macros()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/voice_macros/add', methods=['POST'])
def api_voice_macros_add():
    try:
        from core import voice_macros
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': voice_macros.add_macro(d.get('phrase', ''),
                                                          d.get('steps', []),
                                                          bool(d.get('enabled', True)))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/voice_macros/run', methods=['POST'])
def api_voice_macros_run():
    try:
        from core import voice_macros
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': voice_macros.run(d.get('phrase', ''), emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Screen observer ──────────────────────────────────────────

@app.route('/api/screen_observer/start', methods=['POST'])
def api_screen_observer_start():
    try:
        from core import screen_observer
        return jsonify({'status': 'ok', 'result': screen_observer.start(emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/screen_observer/stop', methods=['POST'])
def api_screen_observer_stop():
    try:
        from core import screen_observer
        return jsonify({'status': 'ok', 'result': screen_observer.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/screen_observer/at')
def api_screen_observer_at():
    try:
        from core import screen_observer
        ts = float(request.args.get('ts', '0'))
        return jsonify({'status': 'ok', 'frame': screen_observer.query_at(ts)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/screen_observer/range')
def api_screen_observer_range():
    try:
        from core import screen_observer
        t0 = float(request.args.get('t0', '0'))
        t1 = float(request.args.get('t1', '0'))
        return jsonify({'status': 'ok',
                        'frames': screen_observer.query_range(t0, t1)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Audio scene ──────────────────────────────────────────────

@app.route('/api/audio_scene/start', methods=['POST'])
def api_audio_scene_start():
    try:
        from core import audio_scene
        return jsonify({'status': 'ok', 'result': audio_scene.start(emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/audio_scene/stop', methods=['POST'])
def api_audio_scene_stop():
    try:
        from core import audio_scene
        return jsonify({'status': 'ok', 'result': audio_scene.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/audio_scene/current')
def api_audio_scene_current():
    try:
        from core import audio_scene
        return jsonify({'status': 'ok', 'scene': audio_scene.current_scene()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── OS firehose ──────────────────────────────────────────────

@app.route('/api/os_firehose/start', methods=['POST'])
def api_os_firehose_start():
    try:
        from core import os_firehose
        return jsonify({'status': 'ok', 'result': os_firehose.start(emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/os_firehose/stop', methods=['POST'])
def api_os_firehose_stop():
    try:
        from core import os_firehose
        return jsonify({'status': 'ok', 'result': os_firehose.stop()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/os_firehose/recent')
def api_os_firehose_recent():
    try:
        from core import os_firehose
        kind = request.args.get('kind') or None
        limit = int(request.args.get('limit', 100))
        return jsonify({'status': 'ok', 'events': os_firehose.recent_events(kind, limit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Computer use ─────────────────────────────────────────────

@app.route('/api/computer_use/run', methods=['POST'])
def api_computer_use_run():
    try:
        from core import computer_use
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': computer_use.run_task(d.get('goal', ''),
                                                         max_steps=int(d.get('max_steps', 12)),
                                                         emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/computer_use/available')
def api_computer_use_available():
    try:
        from core import computer_use
        return jsonify({'status': 'ok', 'available': computer_use.is_available()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── OS Automation ────────────────────────────────────────────

@app.route('/api/os_auto/generate', methods=['POST'])
def api_os_auto_generate():
    try:
        from core import os_automation
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': os_automation.generate(d.get('description', ''))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/os_auto/save', methods=['POST'])
def api_os_auto_save():
    try:
        from core import os_automation
        d = request.get_json(force=True) or {}
        return jsonify({'status': 'ok',
                        'result': os_automation.save_script(d.get('name', ''),
                                                             d.get('script_text', ''),
                                                             d.get('lang', 'ahk'))})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/os_auto/list')
def api_os_auto_list():
    try:
        from core import os_automation
        return jsonify({'status': 'ok', 'scripts': os_automation.list_scripts()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/os_auto/run', methods=['POST'])
def api_os_auto_run():
    try:
        from core import os_automation
        name = (request.get_json(force=True) or {}).get('name', '')
        return jsonify({'status': 'ok', 'result': os_automation.run_once(name)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Phone control ────────────────────────────────────────────

@app.route('/api/phone/connected')
def api_phone_connected():
    try:
        from core import phone_control
        return jsonify({'status': 'ok', 'connected': phone_control.is_connected(),
                        'devices': phone_control.devices()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/phone/ui_tree')
def api_phone_ui_tree():
    try:
        from core import phone_control
        return jsonify({'status': 'ok', 'nodes': phone_control.ui_tree()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/phone/tap_by_text', methods=['POST'])
def api_phone_tap_by_text():
    try:
        from core import phone_control
        text = (request.get_json(force=True) or {}).get('text', '')
        return jsonify({'status': 'ok', 'result': phone_control.tap_by_text(text)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── Email autopilot ──────────────────────────────────────────

@app.route('/api/email/run', methods=['POST'])
def api_email_run():
    try:
        from core import email_autopilot
        return jsonify({'status': 'ok', 'result': email_autopilot.run_once(emit=socketio.emit)})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/email/drafts')
def api_email_drafts():
    try:
        from core import email_autopilot
        return jsonify({'status': 'ok', 'drafts': email_autopilot.list_drafts()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ─── JARVIS HUD page ──────────────────────────────────────────

@app.route('/jarvis')
def jarvis_page():
    return render_template('jarvis_hud.html', user_name=USER_NAME, assistant_name=ASSISTANT_NAME)


# ═══════════════════════════════════════════════════════════════
# END of JARVIS-pack v1
# ═══════════════════════════════════════════════════════════════


# ───────────── Запуск ─────────────

if __name__ == '__main__':
    print("=" * 56)
    print(f"  «{ASSISTANT_NAME}» в эфире, {USER_NAME}!")
    print(f"  ПК:        http://localhost:{SERVER_PORT}")
    print(f"  Live HUD:  http://localhost:{SERVER_PORT}/live")
    print(f"  Телефон:   http://<IP_твоего_ПК>:{SERVER_PORT}")
    print(f"  Статус:    http://localhost:{SERVER_PORT}/api/sreda_status")
    print("=" * 56)

    try:
        start_monitoring()
    except Exception as e:
        print(f"Мониторинг не стартовал: {e}")

    try:
        on_reminder(_broadcast_reminder)
        start_scheduler()
    except Exception as e:
        print(f"Планировщик не стартовал: {e}")

    # ─── Ambient pulse (фоновый тик состояния для UI)
    try:
        from core import ambient
        ambient.start(socketio.emit, interval=1.0)
        logger.info("Ambient pulse запущен")
    except Exception as e:
        logger.warning(f"Ambient pulse не стартовал: {e}")

    # ─── Утренний/вечерний digest — врежем в существующий scheduler
    try:
        from core import reflection_digest, scheduler as _sched
        reflection_digest.schedule_with_scheduler(_sched)
    except Exception as e:
        logger.debug(f"Digest schedule skipped: {e}")

    # ─── JARVIS-pack: scheduled jobs + hooks
    try:
        from core import bug_self_report
        bug_self_report.install_global_hook()
    except Exception as e:
        logger.warning(f"bug_self_report.install_global_hook failed: {e}")

    if PROACTIVE_ENABLED:
        def _on_new_idea(ideas):
            try:
                socketio.emit('proactive_new', {'ideas': ideas})
            except Exception:
                pass
        try:
            proactive.start_daemon(interval_minutes=PROACTIVE_INTERVAL_MIN, on_new=_on_new_idea)
            logger.info("Proactive daemon стартовал")
        except Exception as e:
            logger.warning(f"Proactive не стартовал: {e}")

    # Nightly reflection — раз в час проверяем не пора ли
    try:
        import threading
        import time as _time
        def _reflection_loop():
            while True:
                try:
                    reflection.schedule_nightly()
                except Exception as e:
                    logger.error(f"reflection loop err: {e}")
                _time.sleep(300)  # каждые 5 минут чекаем
        threading.Thread(target=_reflection_loop, daemon=True).start()
    except Exception as e:
        print(f"Reflection loop не стартовал: {e}")

    socketio.run(app, host=SERVER_HOST, port=SERVER_PORT, debug=False, allow_unsafe_werkzeug=True)
