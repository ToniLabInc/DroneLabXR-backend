# =============================
# app.py (Flask + WebSocket Server)
# =============================
from __future__ import annotations

import os
import time
import requests
from urllib.parse import urlencode

from flask import Flask, render_template, request, jsonify, make_response, Response
from flask_socketio import SocketIO, join_room, leave_room, emit
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["FLASK_SECRET"]

# --- Prometheus metrics ---
CHAT_MESSAGES = Counter("flask_chat_messages_total", "Total chat messages sent")
CHAT_JOINS = Counter("flask_chat_room_joins_total", "Total room joins")
HTTP_REQUESTS = Counter("flask_http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"])

@app.after_request
def _count_requests(response):
    HTTP_REQUESTS.labels(method=request.method, endpoint=request.path, status=response.status_code).inc()
    return response

@app.route("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)
# --- End Prometheus metrics ---

socketio = SocketIO(app, cors_allowed_origins="*")

# Unique boot ID — changes every time the server restarts
_boot_id = str(time.time())

# Shared identity API
DLXR_API_BASE = os.environ["DLXR_API_BASE"].rstrip("/")


def _as_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _session_room_and_stream(session_id: str) -> tuple[str, str]:
    stream_key = f"session_{session_id}"
    return stream_key, stream_key


def _extract_bearer() -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    cookie_token = request.cookies.get("dlxr_token")
    if cookie_token:
        return cookie_token
    return None


def _current_user(token: str | None = None) -> dict | None:
    # INSTANT LOGOUT: Tie the chat session strictly to the exact Moodle session ID
    if token is None:
        current_moodle = request.cookies.get("MoodleSession", "")
        linked_moodle = request.cookies.get("dlxr_moodle_session", "")
        if not current_moodle or current_moodle != linked_moodle:
            return None

    token = token or _extract_bearer()
    if not token:
        return None
    try:
        resp = requests.get(
            f"{DLXR_API_BASE}/auth/me",
            headers={"Authorization": f"Bearer {token}"},
            timeout=8,
        )
        if resp.status_code != 200:
            return None
        return resp.json()
    except Exception:
        return None


# URLs — set once from docker-compose environment (controlled by DOMAIN_IP in .env)
MOODLE_URL = os.environ["MOODLE_URL"]
MEDIAMTX_HLS_BASE = os.environ["MEDIAMTX_HLS_BASE"]
MEDIAMTX_API_BASE = os.environ["MEDIAMTX_API_BASE"].rstrip("/")


# =============================
# ROUTES
# =============================
@app.route("/")
def index():
    # Always require users to go through the Moodle LTI flow.
    # Accessing the root URL directly will log them out and show the Moodle redirect button.
    response = make_response(render_template("auth.html", moodle_url=MOODLE_URL))
    response.delete_cookie("dlxr_token")
    return response


@app.route("/api/stream-status/<stream_key>")
def stream_status(stream_key: str):
    """Query MediaMTX API to check if a stream is live and actively publishing."""
    user = _current_user()
    if not user:
        return jsonify({"ready": False, "error": "Unauthorized"}), 401
    
    clean_key = stream_key.strip()
    if not clean_key or "/" in clean_key or "\\" in clean_key or ".." in clean_key:
        return jsonify({"ready": False, "error": "Invalid stream key"}), 400

    try:
        resp = requests.get(f"{MEDIAMTX_API_BASE}/v3/paths/get/{clean_key}", timeout=2)
        if resp.status_code == 200:
            data = resp.json()
            is_ready = bool(data.get("ready", False))
            return jsonify({"ready": is_ready, "name": clean_key})
    except Exception:
        pass
    
    return jsonify({"ready": False, "name": clean_key})


@app.route("/api/check-session")
def check_session():
    user = _current_user()
    if not user:
        return jsonify({"valid": False}), 401
    return jsonify({"valid": True})




@app.get("/api/sessions")
def list_available_sessions():
    """List available gameplay sessions for the professor dashboard."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    token = _extract_bearer()
    include_completed = _as_bool(request.args.get("include_completed"), default=True)

    try:
        limit = int(request.args.get("limit", "100"))
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 200))

    params = {"limit": limit}
    learner_id = request.args.get("learner_id")
    mission_id = request.args.get("mission_id")
    if learner_id:
        params["learner_id"] = learner_id.strip()
    if mission_id:
        params["mission_id"] = mission_id.strip()

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        resp = requests.get(
            f"{DLXR_API_BASE}/api/sessions",
            headers=headers,
            params=params,
            timeout=12,
        )
    except Exception as exc:
        return jsonify({"error": f"sessions service unavailable: {exc}"}), 503

    if resp.status_code >= 400:
        payload = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"error": "Failed to fetch sessions"}
        return jsonify(payload), resp.status_code

    payload = resp.json()
    if not isinstance(payload, list):
        return jsonify({"error": "Invalid sessions response from API"}), 502

    sessions = []
    for item in payload:
        session_id = str(item.get("id") or "").strip()
        if not session_id:
            continue

        active = item.get("ended_at") is None
        if not include_completed and not active:
            continue

        room, stream_key = _session_room_and_stream(session_id)
        sessions.append(
            {
                "id": session_id,
                "learner_id": item.get("learner_id"),
                "mission_id": item.get("mission_id"),
                "user_id": item.get("user_id"),
                "started_at": item.get("started_at"),
                "ended_at": item.get("ended_at"),
                "completed": bool(item.get("completed", False)),
                "score": item.get("score"),
                "active": active,
                "room": room,
                "stream_key": stream_key,
            }
        )

    # Active sessions first, then latest by start time.
    sessions.sort(key=lambda x: x.get("started_at") or "", reverse=True)
    sessions.sort(key=lambda x: not x.get("active", False))

    return jsonify({"count": len(sessions), "sessions": sessions, "fetched_at": time.time()})





@app.get("/sso-login")
def sso_login():
    """SSO bridge from DLXR LTI launch into chat UI."""
    token = request.args.get("token", "").strip()
    course = request.args.get("course", "general").strip() or "general"
    course_title = request.args.get("course_title", "").strip()
    session_id = request.args.get("session_id", "").strip()
    if not token:
        return jsonify({"error": "Missing token"}), 400

    user = _current_user(token)
    if user is None:
        return jsonify({"error": "Invalid SSO token"}), 401

    redirect_payload = {"course": course, "course_title": course_title}
    if session_id:
        redirect_payload["session_id"] = session_id
    redirect_params = urlencode(redirect_payload)

    out = make_response(
        f"""<!doctype html>
<html><head><meta charset='utf-8'><title>DLXR SSO</title></head>
<body>
<script>
localStorage.setItem('dlxr_token', {token!r});
window.location.replace('/dashboard?{redirect_params}');
</script>
</body></html>"""
    )
    out.set_cookie("dlxr_token", token, httponly=True, samesite="Lax", secure=False)
    
    # Save the current MoodleSession ID so we can strictly verify it later
    moodle_session = request.cookies.get("MoodleSession", "")
    if moodle_session:
        out.set_cookie("dlxr_moodle_session", moodle_session, httponly=True, samesite="Lax", secure=False)
        
    return out


@app.route("/dashboard")
def dashboard_home():
    user = _current_user()
    if not user:
        return render_template("auth.html", moodle_url=MOODLE_URL), 401

    return render_template(
        "dashboard.html",
        course_id=request.args.get("course", "general"),
        course_title=request.args.get("course_title", ""),
        user_display_name=user.get("display_name", "user"),
        user_id=user.get("id", ""),
        initial_session_id=request.args.get("session_id", ""),
        moodle_url=MOODLE_URL,
        mediamtx_hls_base=MEDIAMTX_HLS_BASE,
    )





@app.route("/api/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    """Proxy session deletion to the backend API."""
    user = _current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    token = _extract_bearer()
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        resp = requests.delete(
            f"{DLXR_API_BASE}/api/sessions/{session_id}",
            headers=headers,
            timeout=12,
        )
    except Exception as exc:
        return jsonify({"error": f"sessions service unavailable: {exc}"}), 503

    if resp.status_code >= 400:
        payload = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"error": "Failed to delete session"}
        return jsonify(payload), resp.status_code

    return jsonify(resp.json()), 200


# =============================
# SOCKET EVENTS
# =============================
@socketio.on("connect")
def handle_connect(auth=None):
    """Send current boot ID so client can detect restarts."""
    emit("server_boot", {"boot_id": _boot_id})


@socketio.on("join")
def handle_join(data):
    room = data.get("room")
    username = data.get("username") or "user"
    token = data.get("token")

    if not room:
        return

    me = _current_user(token)
    if me is None:
        emit("message", {"msg": "Unauthorized join attempt"})
        return

    username = me.get("display_name") or username

    join_room(room)
    CHAT_JOINS.inc()
    print(f"\n[INFO] User '{username}' joined room '{room}'.")
    emit("message", {"msg": f"{username} joined", "room": room}, room=room)


@socketio.on("switch_room")
def handle_switch_room(data):
    old_room = data.get("old_room")
    new_room = data.get("new_room")
    token = data.get("token")

    if not new_room:
        return

    me = _current_user(token)
    if me is None:
        emit("message", {"msg": "Unauthorized room switch attempt"})
        return

    if old_room and old_room != new_room:
        leave_room(old_room)
    join_room(new_room)
    emit("room_switched", {"room": new_room})


@socketio.on("send_message")
def handle_message(data):
    room = data.get("room")
    msg = (data.get("msg") or "").strip()
    username = data.get("username") or "user"
    token = data.get("token")

    if not room or not msg:
        return

    me = _current_user(token)
    if me is None:
        emit("message", {"msg": "Unauthorized message attempt"})
        return

    username = me.get("display_name") or username

    CHAT_MESSAGES.inc()
    print(f"[CHAT] {username} (in {room}): {msg}")
    emit("message", {"msg": f"{username}: {msg}", "room": room}, room=room)


if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=True, use_reloader=True)
