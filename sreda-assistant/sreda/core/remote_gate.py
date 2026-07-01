"""
core/remote_gate.py — токен-защита эндпоинтов Среды (Pack v3).

Когда app.py открывается наружу (Cloudflare Tunnel / проброс порта), любой,
кто узнает URL, иначе получил бы полный контроль над ПК Влада: команды,
скриншоты, файлы. Этот гейт закрывает ВСЕ запросы (HTTP и Socket.IO),
кроме разрешённых, пока не предъявлен правильный токен.

Принцип:
  - токен берётся из env SREDA_REMOTE_TOKEN;
  - если токен НЕ задан → гейт выключен (режим «только локально», как раньше),
    но в лог пишется громкое предупреждение, если при этом слушаем 0.0.0.0;
  - токен принимается в любом из мест: заголовок X-Sreda-Token, ?t=...,
    Authorization: Bearer ..., или cookie sreda_token (ставится после первого
    успешного входа через ?t=, чтобы PWA не таскал токен в каждом URL);
  - сравнение строк — constant-time (hmac.compare_digest), без утечки по таймингу.

Подключение в app.py сразу после создания app/socketio:
    from core import remote_gate
    remote_gate.install(app, socketio)
"""

from __future__ import annotations

import os
import hmac
import logging

from flask import request, jsonify, make_response

logger = logging.getLogger("RemoteGate")

REMOTE_TOKEN = os.getenv("SREDA_REMOTE_TOKEN", "").strip()
COOKIE_NAME = "sreda_token"
COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # 30 дней

# Пути, доступные без токена: статика логина и health.
# Сама UI-страница тоже открыта (она спросит токен на клиенте),
# но любые данные/действия за ней — закрыты.
_OPEN_PREFIXES = ("/static/", "/gate", "/sw.js", "/service-worker.js",
                  "/manifest", "/favicon", "/icon-", "/healthz")


def _provided_token() -> str:
    tok = request.headers.get("X-Sreda-Token", "").strip()
    if tok:
        return tok
    auth = request.headers.get("Authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    tok = request.args.get("t", "").strip()
    if tok:
        return tok
    return request.cookies.get(COOKIE_NAME, "").strip()


def _ok(token: str) -> bool:
    if not REMOTE_TOKEN:
        return True  # гейт выключен
    return bool(token) and hmac.compare_digest(token, REMOTE_TOKEN)


def _is_open_path(path: str) -> bool:
    return any(path == p or path.startswith(p) for p in _OPEN_PREFIXES)


def install(app, socketio=None) -> str:
    """Навесить гейт на Flask app и (опционально) Socket.IO."""
    if not REMOTE_TOKEN:
        logger.warning(
            "SREDA_REMOTE_TOKEN не задан — гейт ВЫКЛЮЧЕН. Это нормально для "
            "локального запуска, но НЕ открывай app.py наружу без токена!"
        )

    @app.before_request
    def _gate():  # noqa: ANN202
        if not REMOTE_TOKEN:
            return None
        if request.method == "OPTIONS":
            return None
        path = request.path or "/"
        if _is_open_path(path):
            return None
        token = _provided_token()
        if _ok(token):
            # если пришёл валидный токен в ?t= — посадим cookie, чтобы дальше
            # PWA/браузер ходил без токена в URL
            if request.args.get("t", "").strip() and not request.cookies.get(COOKIE_NAME):
                resp = make_response("", 204)
                resp.set_cookie(COOKIE_NAME, token, max_age=COOKIE_MAX_AGE,
                                httponly=True, samesite="Lax")
                return resp
            return None
        # отказ
        wants_json = "application/json" in request.headers.get("Accept", "") \
            or path.startswith("/api/")
        if wants_json:
            return jsonify({"error": "unauthorized", "hint": "provide SREDA_REMOTE_TOKEN"}), 401
        return ("Среда: доступ закрыт. Нужен токен (?t=... или заголовок "
                "X-Sreda-Token).", 401)

    # Socket.IO: проверяем токен при подключении.
    if socketio is not None:
        @socketio.on("connect")
        def _gate_socket(auth=None):  # noqa: ANN001, ANN202
            if not REMOTE_TOKEN:
                return None
            token = ""
            if isinstance(auth, dict):
                token = (auth.get("token") or auth.get("t") or "").strip()
            if not token:
                token = _provided_token()
            if _ok(token):
                return None
            logger.warning("Socket.IO connect отклонён: нет/неверный токен")
            return False  # отклонить подключение

    state = "ВКЛ (токен задан)" if REMOTE_TOKEN else "выкл (локальный режим)"
    logger.info(f"remote_gate: {state}")
    return state


def status() -> dict:
    return {"enabled": bool(REMOTE_TOKEN),
            "token_len": len(REMOTE_TOKEN) if REMOTE_TOKEN else 0}
