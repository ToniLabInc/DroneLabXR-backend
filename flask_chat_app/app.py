"""Supervisor dashboard: session list, live video (WebRTC/WHEP) and chat (Socket.IO).

Professors arrive from Moodle: LTI launch -> DLXR API -> /sso?code=... -> /dashboard.
The game (headset) uses the same Socket.IO server to chat in room session_<id>.

Served by gunicorn with one worker and CHAT_THREADS threads (Socket.IO
"threading" mode): each connection has its own thread, so a slow call to the
API or MediaMTX never blocks the other users.
"""

import logging
import os
import re
import time
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, make_response, redirect, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Environment variable {name} is required")
    return value


DLXR_API_URL = require_env("DLXR_API_URL").rstrip("/")
MEDIAMTX_API_URL = require_env("MEDIAMTX_API_URL").rstrip("/")
MOODLE_URL = require_env("MOODLE_PUBLIC_URL").rstrip("/")
DASHBOARD_URL = require_env("DASHBOARD_PUBLIC_URL").rstrip("/")
AUTH_CACHE_SECONDS = float(require_env("CHAT_AUTH_CACHE_SECONDS"))
SESSION_POLL_SECONDS = float(require_env("CHAT_SESSION_POLL_SECONDS"))
STREAM_POLL_SECONDS = float(require_env("CHAT_STREAM_POLL_SECONDS"))

TOKEN_COOKIE = "dlxr_token"
MOODLE_LINK_COOKIE = "dlxr_moodle_session"
ROOM_RE = re.compile(r"session_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
API_TIMEOUT = 10

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
log = logging.getLogger("dashboard")

app = Flask(__name__)
app.config["SECRET_KEY"] = require_env("FLASK_SECRET")
app.config["TEMPLATES_AUTO_RELOAD"] = False
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins=[DASHBOARD_URL])

http = requests.Session()

CHAT_MESSAGES = Counter("flask_chat_messages_total", "Chat messages relayed", ["sender_role"])
CHAT_JOINS = Counter("flask_chat_room_joins_total", "Chat room joins", ["result"])
HTTP_REQUESTS = Counter("flask_http_requests_total", "HTTP requests", ["method", "endpoint", "status"])


# --------------------------------------------------------------------------- #
#  Identity (validated by the DLXR API, cached for CHAT_AUTH_CACHE_SECONDS)
# --------------------------------------------------------------------------- #
_user_cache: dict[str, tuple[float, dict | None]] = {}


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    now = time.monotonic()
    cached = _user_cache.get(token)
    if cached and now - cached[0] < AUTH_CACHE_SECONDS:
        return cached[1]
    try:
        response = http.get(f"{DLXR_API_URL}/auth/me", headers={"Authorization": f"Bearer {token}"}, timeout=API_TIMEOUT)
        user = response.json() if response.status_code == 200 else None
    except requests.RequestException:
        log.warning("DLXR API not reachable while validating a token")
        return None
    if len(_user_cache) > 5000:
        _user_cache.clear()
    _user_cache[token] = (now, user)
    return user


def browser_user() -> dict | None:
    """Instructor of this browser, tied to the Moodle session that opened the dashboard."""
    moodle_session = request.cookies.get("MoodleSession", "")
    if not moodle_session or moodle_session != request.cookies.get(MOODLE_LINK_COOKIE, ""):
        return None
    user = user_for_token(request.cookies.get(TOKEN_COOKIE))
    return user if user and user.get("role") == "instructor" else None


def api(method: str, path: str, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {request.cookies.get(TOKEN_COOKIE, '')}"
    return http.request(method, f"{DLXR_API_URL}{path}", headers=headers, timeout=API_TIMEOUT, **kwargs)


def relay(response: requests.Response):
    try:
        payload = response.json()
    except ValueError:
        payload = {"error": response.text[:500]}
    return jsonify(payload), response.status_code


# --------------------------------------------------------------------------- #
#  Live stream state: one MediaMTX call, cached CHAT_STREAM_POLL_SECONDS, shared
#  by all open dashboards
# --------------------------------------------------------------------------- #
_streams_cache: tuple[float, set[str]] = (0.0, set())


def live_stream_paths() -> set[str]:
    global _streams_cache
    now = time.monotonic()
    if now - _streams_cache[0] < STREAM_POLL_SECONDS:
        return _streams_cache[1]
    try:
        response = http.get(f"{MEDIAMTX_API_URL}/v3/paths/list", params={"itemsPerPage": 1000}, timeout=3)
        response.raise_for_status()
        ready = {item["name"] for item in response.json().get("items", []) if item.get("ready")}
    except (requests.RequestException, ValueError):
        log.warning("MediaMTX API not reachable")
        ready = set()
    _streams_cache = (now, ready)
    return ready


# --------------------------------------------------------------------------- #
#  HTTP routes
# --------------------------------------------------------------------------- #
@app.after_request
def count_requests(response):
    endpoint = request.url_rule.rule if request.url_rule else "unmatched"
    HTTP_REQUESTS.labels(method=request.method, endpoint=endpoint, status=response.status_code).inc()
    return response


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}


@app.get("/")
def index():
    return render_template("auth.html", moodle_url=MOODLE_URL)


@app.get("/sso")
def sso():
    """Hand-off from the LTI launch: exchange the one-time code for an access token."""
    code = request.args.get("code", "")
    try:
        response = http.post(f"{DLXR_API_URL}/auth/sso/exchange", json={"code": code}, timeout=API_TIMEOUT)
    except requests.RequestException:
        return render_template("auth.html", moodle_url=MOODLE_URL, error="The DLXR API is not reachable."), 503
    if response.status_code != 200:
        return render_template("auth.html", moodle_url=MOODLE_URL,
                               error="This login link has expired. Open the activity in Moodle again."), 401
    data = response.json()
    if data["user"].get("role") != "instructor":
        return render_template("auth.html", moodle_url=MOODLE_URL, error="The dashboard is for instructors."), 403
    out = make_response(redirect("/dashboard"))
    out.set_cookie(TOKEN_COOKIE, data["access_token"], httponly=True, samesite="Lax")
    out.set_cookie("dlxr_course_title", data.get("course_title") or "", samesite="Lax")
    moodle_session = request.cookies.get("MoodleSession", "")
    if moodle_session:
        out.set_cookie(MOODLE_LINK_COOKIE, moodle_session, httponly=True, samesite="Lax")
    return out


@app.get("/logout")
def logout():
    out = make_response(redirect("/"))
    for name in (TOKEN_COOKIE, MOODLE_LINK_COOKIE, "dlxr_course_title"):
        out.delete_cookie(name)
    return out


@app.get("/dashboard")
def dashboard():
    user = browser_user()
    if user is None:
        return render_template("auth.html", moodle_url=MOODLE_URL), 401
    return render_template(
        "dashboard.html",
        user=user,
        course_title=request.cookies.get("dlxr_course_title", ""),
        moodle_url=MOODLE_URL,
        config={"sessionPollSeconds": SESSION_POLL_SECONDS},
    )


@app.get("/api/check-session")
def check_session():
    if browser_user() is None:
        return jsonify({"valid": False}), 401
    return jsonify({"valid": True})


@app.get("/api/sessions")
def list_sessions():
    if browser_user() is None:
        return jsonify({"error": "Unauthorized"}), 401
    params = {"limit": request.args.get("limit", "100"),
              "include_synthetic": request.args.get("include_synthetic", "false")}
    try:
        response = api("GET", "/api/sessions", params=params)
    except requests.RequestException as exc:
        return jsonify({"error": f"DLXR API unavailable: {exc}"}), 503
    if response.status_code != 200:
        return relay(response)
    live = live_stream_paths()
    sessions = response.json()
    for item in sessions:
        item["room"] = f"session_{item['id']}"
        item["video_live"] = item["room"] in live
    sessions.sort(key=lambda s: s["started_at"], reverse=True)
    sessions.sort(key=lambda s: not s["active"])  # live first, newest first
    return jsonify({"sessions": sessions, "fetched_at": datetime.now(timezone.utc).isoformat()})


@app.delete("/api/sessions/<uuid:session_id>")
def delete_session(session_id):
    if browser_user() is None:
        return jsonify({"error": "Unauthorized"}), 401
    return relay(api("DELETE", f"/api/sessions/{session_id}"))


@app.get("/api/sessions/<uuid:session_id>/chat")
def chat_history(session_id):
    if browser_user() is None:
        return jsonify({"error": "Unauthorized"}), 401
    return relay(api("GET", f"/api/sessions/{session_id}/chat"))


@app.post("/api/sessions/<uuid:session_id>/stream-token")
def stream_token(session_id):
    if browser_user() is None:
        return jsonify({"error": "Unauthorized"}), 401
    return relay(api("POST", f"/api/sessions/{session_id}/stream-token"))


# --------------------------------------------------------------------------- #
#  Socket.IO chat. Rooms are session_<session id>.
#  Browser: authenticated by its HttpOnly cookie. Game: token in the connect
#  "auth" payload or in each event payload ("token").
# --------------------------------------------------------------------------- #
_socket_users: dict[str, tuple[dict, str]] = {}  # sid -> (user, token)
_room_access: dict[tuple[str, str], tuple[float, bool]] = {}


def socket_identity(data: dict | None) -> tuple[dict, str] | None:
    token = (data or {}).get("token")
    if token:
        user = user_for_token(token)
        if user:
            _socket_users[request.sid] = (user, token)
    return _socket_users.get(request.sid)


def may_join(user: dict, token: str, room: str) -> bool:
    match = ROOM_RE.fullmatch(room or "")
    if match is None:
        return False
    if user.get("role") == "instructor":
        return True
    key = (token, room)
    cached = _room_access.get(key)
    if cached and time.monotonic() - cached[0] < AUTH_CACHE_SECONDS:
        return cached[1]
    try:
        response = http.get(f"{DLXR_API_URL}/api/sessions/{match.group(1)}",
                            headers={"Authorization": f"Bearer {token}"}, timeout=API_TIMEOUT)
        allowed = response.status_code == 200
    except requests.RequestException:
        return False
    _room_access[key] = (time.monotonic(), allowed)
    return allowed


def store_message(token: str, session_id: str, text: str) -> None:
    try:
        response = http.post(f"{DLXR_API_URL}/api/sessions/{session_id}/chat", json={"message": text},
                             headers={"Authorization": f"Bearer {token}"}, timeout=API_TIMEOUT)
        if response.status_code != 201:
            log.warning("Chat message not stored (HTTP %s): %s", response.status_code, response.text[:200])
    except requests.RequestException:
        log.warning("Chat message not stored: DLXR API not reachable")


@socketio.on("connect")
def on_connect(auth=None):
    # Identity is checked on every event; a game client may send its token only with "join".
    token = (auth or {}).get("token") or request.cookies.get(TOKEN_COOKIE)
    user = user_for_token(token)
    if user is not None:
        _socket_users[request.sid] = (user, token)


@socketio.on("disconnect")
def on_disconnect(*_args):
    _socket_users.pop(request.sid, None)


def _join(data: dict, room_key: str, leave_key: str | None = None):
    identity = socket_identity(data)
    if identity is None:
        emit("chat_error", {"error": "Not authenticated"})
        return
    user, token = identity
    room = (data or {}).get(room_key)
    if not may_join(user, token, room):
        CHAT_JOINS.labels(result="denied").inc()
        emit("chat_error", {"error": f"Not allowed to join {room}"})
        return
    old = (data or {}).get(leave_key) if leave_key else None
    if old and old != room:
        leave_room(old)
    join_room(room)
    CHAT_JOINS.labels(result="ok").inc()
    emit("room_switched", {"room": room})
    emit("message", {"room": room, "msg": f"{user['display_name']} joined", "system": True}, to=room)


@socketio.on("join")
def on_join(data):
    _join(data, "room")


@socketio.on("switch_room")
def on_switch_room(data):
    _join(data, "new_room", "old_room")


@socketio.on("send_message")
def on_send_message(data):
    identity = socket_identity(data)
    if identity is None:
        emit("chat_error", {"error": "Not authenticated"})
        return
    user, token = identity
    room = (data or {}).get("room")
    text = str((data or {}).get("msg") or "").strip()[:2000]
    match = ROOM_RE.fullmatch(room or "")
    if not text or match is None or not may_join(user, token, room):
        emit("chat_error", {"error": "Message not sent"})
        return
    role = "instructor" if user.get("role") == "instructor" else "learner"
    CHAT_MESSAGES.labels(sender_role=role).inc()
    emit("message", {
        "room": room,
        "msg": f"{user['display_name']}: {text}",
        "sender": user["display_name"],
        "sender_role": role,
        "text": text,
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }, to=room)
    socketio.start_background_task(store_message, token, match.group(1), text)
