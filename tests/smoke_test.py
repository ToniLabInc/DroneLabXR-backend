"""End-to-end test of a deployed DroneLabXR stack, acting like the headset and the professor.

Runs on the host network against the public ports of DOMAIN_IP (exactly the
path the headset and browsers use). Everything it creates is flagged
synthetic, so it never counts in KPI reports. Usage: ./scripts/smoke-test.sh

Steps
  1  public endpoints answer
  2  student + professor open the Moodle activity (LTI 1.3 launch, SSO to dashboard)
  3  game login with Moodle credentials, sessions created
  4  telemetry WebSocket with ping/pong (server RTT) for TEST_SECONDS
  5  video: WHIP publish like the headset, WHEP read with a stream token like the dashboard
  6  chat both ways (Socket.IO) + history stored
  7  xAPI via both endpoints reaches Learning Locker
  8  session end -> grade appears in the Moodle gradebook
  9  SUS questionnaire, KPI report with sample counts, synthetic data excluded by default
"""

import asyncio
import fractions
import html.parser
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone

import httpx
import numpy as np
import socketio
import websockets
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"missing environment variable {name} (run through ./scripts/smoke-test.sh)")
    return value


HOST = env("DOMAIN_IP")
MOODLE = f"http://{HOST}:{env('MOODLE_HTTP_PORT')}"
API = f"http://{HOST}:{env('API_PORT')}"
DASH = f"http://{HOST}:{env('CHAT_PORT')}"
WEBRTC = f"http://{HOST}:{env('MEDIAMTX_WEBRTC_PORT')}"
LRS = f"https://{HOST}:{env('LL_HTTPS_PORT')}/data/xAPI"
GRAFANA = f"http://{HOST}:{env('GRAFANA_PORT')}"
ADMIN = {"X-Admin-Token": env("ADMIN_API_TOKEN")}
STUDENT = (env("SEED_STUDENT_1_USERNAME"), env("SEED_STUDENT_1_PASSWORD"))
PROFESSOR = (env("SEED_PROFESSOR_USERNAME"), env("SEED_PROFESSOR_PASSWORD"))
ACTIVITY = env("SEED_LTI_ACTIVITY_NAME")
COURSE = env("SEED_COURSE_SHORTNAME")
TTC_MISSION = int(env("KPI_TTC_MISSION_ID"))
SUCCESS_MISSION = int(env("KPI_SUCCESS_MISSION_ID"))
TOOL = env("LTI_TOOL_NAME")
TEST_SECONDS = int(env("SMOKE_TEST_SECONDS"))
KEEP = env("SMOKE_TEST_KEEP") == "1"

results: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    results.append((ok, label))
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{' - ' + detail if detail else ''}", flush=True)
    return ok


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


# --------------------------------------------------------------------------- #
#  Moodle / LTI browser emulation
# --------------------------------------------------------------------------- #
class FormParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms: list[dict] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.forms.append({"action": attrs.get("action", ""), "method": (attrs.get("method") or "get").lower(), "fields": {}})
        elif tag == "input" and self.forms and attrs.get("name"):
            self.forms[-1]["fields"][attrs["name"]] = attrs.get("value", "")


def first_form(page: str) -> dict | None:
    parser = FormParser()
    parser.feed(page)
    return parser.forms[0] if parser.forms else None


async def moodle_login(client: httpx.AsyncClient, username: str, password: str) -> bool:
    page = await client.get(f"{MOODLE}/login/index.php")
    form = FormParser()
    form.feed(page.text)
    token = next((f["fields"].get("logintoken") for f in form.forms if "logintoken" in f["fields"]), None)
    response = await client.post(f"{MOODLE}/login/index.php",
                                 data={"username": username, "password": password, "logintoken": token or ""})
    return "MoodleSession" in client.cookies and "login/index.php" not in str(response.url)


async def lti_launch(client: httpx.AsyncClient, cmid: int) -> httpx.Response:
    """Open the LTI activity like a browser: auto-submitted forms + redirects."""
    response = await client.get(f"{MOODLE}/mod/lti/launch.php", params={"id": cmid, "triggerview": 0})
    for _ in range(6):
        form = first_form(response.text) if response.headers.get("content-type", "").startswith("text/html") else None
        if not form or not form["action"].startswith("http") or form["action"].startswith(f"{MOODLE}/login"):
            return response
        if form["method"] == "post":
            response = await client.post(form["action"], data=form["fields"])
        else:
            response = await client.get(form["action"], params=form["fields"])
    return response


# --------------------------------------------------------------------------- #
#  Video
# --------------------------------------------------------------------------- #
class TestPattern(VideoStreamTrack):
    """640x360 moving colour bars, 30 fps."""

    def __init__(self):
        super().__init__()
        self.counter = 0

    async def recv(self):
        pts, time_base = await self.next_timestamp()
        self.counter += 1
        x = np.arange(640, dtype=np.uint16)[None, :]
        y = np.arange(360, dtype=np.uint16)[:, None]
        shift = (self.counter * 4) % 640
        img = np.zeros((360, 640, 3), dtype=np.uint8)
        img[..., 0] = ((x + shift) % 256).astype(np.uint8)
        img[..., 1] = ((y * 2 + shift) % 256).astype(np.uint8)
        img[..., 2] = (((x + y) // 4 + shift) % 256).astype(np.uint8)
        frame = VideoFrame.from_ndarray(img, format="rgb24")
        frame.pts, frame.time_base = pts, time_base or fractions.Fraction(1, 90000)
        return frame


async def webrtc_exchange(pc: RTCPeerConnection, url: str, token: str | None) -> tuple[int, str | None]:
    await pc.setLocalDescription(await pc.createOffer())
    headers = {"Content-Type": "application/sdp"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(url, content=pc.localDescription.sdp, headers=headers)
    if response.status_code == 201:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=response.text, type="answer"))
        location = response.headers.get("location")
        return 201, str(httpx.URL(url).join(location)) if location else None
    return response.status_code, None


async def delete_resource(url: str | None) -> None:
    if url:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.delete(url)


# --------------------------------------------------------------------------- #
#  Main scenario
# --------------------------------------------------------------------------- #
async def main() -> int:
    started = datetime.now(timezone.utc)
    print(f"DroneLabXR smoke test against {HOST} ({TEST_SECONDS}s of simulated gameplay)")
    async with httpx.AsyncClient(timeout=20) as api, \
            httpx.AsyncClient(timeout=20, follow_redirects=True) as student_browser, \
            httpx.AsyncClient(timeout=20, follow_redirects=True) as professor_browser:

        step("1. Public endpoints")
        for label, url, verify in (("API", f"{API}/health", True), ("dashboard", f"{DASH}/healthz", True),
                                   ("Moodle", f"{MOODLE}/login/index.php", True), ("Learning Locker", f"{LRS}/about", False),
                                   ("Grafana", f"{GRAFANA}/api/health", True)):
            try:
                async with httpx.AsyncClient(timeout=10, verify=verify) as probe:
                    status = (await probe.get(url)).status_code
            except httpx.HTTPError as exc:
                status = repr(exc)
            check(status == 200, f"{label} reachable", f"{url} -> {status}")
        active = (await api.get(f"{API}/api/runs/active", headers=ADMIN)).json()
        if active and active.get("kind") == "pilot":
            print(f"\nA pilot run ('{active['name']}') is active: stop it before running the smoke test.")
            return 2

        step("2. Moodle activity (LTI 1.3) as student and professor")
        login = await api.post(f"{API}/auth/login", json={"username": STUDENT[0], "password": STUDENT[1]})
        if not check(login.status_code == 200, "game login with Moodle credentials", f"HTTP {login.status_code}"):
            return 1
        student_token = login.json()["access_token"]
        student = {"Authorization": f"Bearer {student_token}"}
        ws_token = (await api.post(f"{MOODLE}/login/token.php", data={
            "username": STUDENT[0], "password": STUDENT[1], "service": env("MOODLE_WS_SERVICE")})).json()["token"]

        async def moodle_ws(function: str, **params):
            data = {"wstoken": ws_token, "wsfunction": function, "moodlewsrestformat": "json", **params}
            return (await api.post(f"{MOODLE}/webservice/rest/server.php", data=data)).json()

        course = (await moodle_ws("core_course_get_courses_by_field", field="shortname", value=COURSE))["courses"][0]
        contents = await moodle_ws("core_course_get_contents", courseid=course["id"])
        cmid = next(m["id"] for section in contents for m in section["modules"]
                    if m["modname"] == "lti" and m["name"] == ACTIVITY)
        check(True, f"course {COURSE} has activity '{ACTIVITY}'", f"course id {course['id']}, cmid {cmid}")

        check(await moodle_login(student_browser, *STUDENT), "student logs into Moodle")
        page = await lti_launch(student_browser, cmid)
        check(page.status_code == 200 and "You are registered" in page.text, "student LTI launch -> registered page",
              f"HTTP {page.status_code} at {page.url}")
        sus_link = next((a for a in page.text.split('"') if "/sus?t=" in a), None)
        check(sus_link is not None, "launch page links to the SUS questionnaire")

        check(await moodle_login(professor_browser, *PROFESSOR), "professor logs into Moodle")
        page = await lti_launch(professor_browser, cmid)
        check(page.status_code == 200 and str(page.url).startswith(f"{DASH}/dashboard"),
              "professor LTI launch -> supervisor dashboard (SSO)", f"HTTP {page.status_code} at {page.url}")
        dashboard_sessions = await professor_browser.get(f"{DASH}/api/sessions")
        check(dashboard_sessions.status_code == 200, "dashboard session list as professor", f"HTTP {dashboard_sessions.status_code}")
        check((await student_browser.get(f"{DASH}/dashboard")).status_code == 401, "dashboard refuses a student")

        step("3. Game sessions")
        response = await api.post(f"{API}/api/sessions", headers=student,
                                  json={"mission_id": TTC_MISSION, "synthetic": True, "client_info": {"client": "smoke-test"}})
        check(response.status_code == 201, f"mission {TTC_MISSION} session created", f"HTTP {response.status_code}")
        session_id = response.json()["id"]
        other = await api.post(f"{API}/api/sessions", headers=student, json={"mission_id": SUCCESS_MISSION, "synthetic": True})
        other_id = other.json()["id"]
        check(other.status_code == 201, f"mission {SUCCESS_MISSION} session created")

        step(f"4+5. Telemetry, RTT probes and video for {TEST_SECONDS}s")
        publisher = RTCPeerConnection()
        publisher.addTrack(TestPattern())
        status, publish_resource = await webrtc_exchange(publisher, f"{WEBRTC}/session_{session_id}/whip", None)
        check(status == 201, "WHIP publish accepted (open session)", f"HTTP {status}")
        bad = RTCPeerConnection()
        bad.addTrack(TestPattern())
        bad_status, _ = await webrtc_exchange(bad, f"{WEBRTC}/session_{uuid.uuid4()}/whip", None)
        await bad.close()
        check(bad_status in (400, 401, 403, 404), "WHIP publish refused for an unknown session", f"HTTP {bad_status}")

        telemetry = {"pongs": 0, "frames": 0}
        stop_telemetry = asyncio.Event()
        uri = f"ws://{HOST}:{env('API_PORT')}/ws/telemetry?session_id={session_id}&token={student_token}"

        async def headset_telemetry():
            """1 frame per second; answer every server ping immediately (like the game must)."""
            async with websockets.connect(uri) as ws:
                async def answer_pings():
                    async for raw in ws:
                        message = json.loads(raw)
                        if message.get("type") == "ping":
                            await ws.send(json.dumps({"type": "pong", "seq": message["seq"]}))
                            telemetry["pongs"] += 1
                reader = asyncio.create_task(answer_pings())
                while not stop_telemetry.is_set():
                    telemetry["frames"] += 1
                    n = telemetry["frames"]
                    await ws.send(json.dumps({
                        "session_id": session_id, "client_ts": datetime.now(timezone.utc).isoformat(),
                        "pos_x": n * 0.5, "pos_y": 1.5, "pos_z": -2.0, "rot_w": 1.0,
                        "frame_rate": 72.0, "battery_level": 90.0,
                        "mtp_ms": 20.0 + (n % 5), "mtp_source": "smoke_test_synthetic",
                        "event_type": "status", "event_data": {"waypoints_added": n},
                    }))
                    try:
                        await asyncio.wait_for(stop_telemetry.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
                reader.cancel()

        play_started = time.monotonic()
        telemetry_task = asyncio.create_task(headset_telemetry())
        await asyncio.sleep(3)

        listing = (await professor_browser.get(f"{DASH}/api/sessions?include_synthetic=true")).json()["sessions"]
        entry = next((s for s in listing if s["id"] == session_id), {})
        check(entry.get("video_live") is True, "dashboard shows the video as live")

        token = await professor_browser.post(f"{DASH}/api/sessions/{session_id}/stream-token")
        check(token.status_code == 200, "dashboard obtains a stream token")
        viewer = RTCPeerConnection()
        viewer.addTransceiver("video", direction="recvonly")
        received = asyncio.Event()
        frames_seen = {"n": 0}

        @viewer.on("track")
        def on_track(track):
            async def consume():
                while True:
                    try:
                        await track.recv()
                    except Exception:
                        return
                    frames_seen["n"] += 1
                    if frames_seen["n"] >= 15:
                        received.set()
            asyncio.ensure_future(consume())

        status, read_resource = await webrtc_exchange(viewer, token.json()["whep_url"], token.json()["token"])
        check(status == 201, "WHEP read accepted with stream token", f"HTTP {status}")
        try:
            await asyncio.wait_for(received.wait(), timeout=15)
        except asyncio.TimeoutError:
            pass
        check(frames_seen["n"] >= 15, "dashboard-side viewer receives video frames", f"{frames_seen['n']} frames")
        await delete_resource(read_resource)
        await viewer.close()
        anonymous = RTCPeerConnection()
        anonymous.addTransceiver("video", direction="recvonly")
        status, _ = await webrtc_exchange(anonymous, token.json()["whep_url"], None)
        await anonymous.close()
        check(status == 401, "WHEP read without token refused", f"HTTP {status}")

        await asyncio.sleep(max(0.0, TEST_SECONDS - (time.monotonic() - play_started)))
        stop_telemetry.set()
        await telemetry_task
        frames = telemetry["frames"]
        check(telemetry["pongs"] >= TEST_SECONDS // 3, "server pings answered",
              f"{telemetry['pongs']} pongs, {frames} telemetry frames")

        await delete_resource(publish_resource)
        await publisher.close()
        summary = (await api.get(f"{API}/api/sessions/{session_id}/summary", headers=ADMIN)).json()
        check(summary["rtt_ms"]["samples"] > 0, "server-measured RTT stored", json.dumps(summary["rtt_ms"]))
        check(summary["video"]["samples"] > 0, "MediaMTX video samples stored (jitter, bitrate)", json.dumps(summary["video"]))
        check(summary["telemetry"]["frames"] >= frames - 1, "telemetry frames stored", json.dumps(summary["telemetry"]))

        step("6. Chat (Socket.IO)")
        inbox = {"student": [], "professor": []}
        student_sio, professor_sio = socketio.AsyncClient(), socketio.AsyncClient()
        student_sio.on("message", lambda data: inbox["student"].append(data))
        professor_sio.on("message", lambda data: inbox["professor"].append(data))
        room = f"session_{session_id}"
        await student_sio.connect(DASH)
        await student_sio.emit("join", {"room": room, "token": student_token})
        cookie = "; ".join(f"{k}={v}" for k, v in professor_browser.cookies.items())
        await professor_sio.connect(DASH, headers={"Cookie": cookie})
        await professor_sio.emit("join", {"room": room})
        await asyncio.sleep(1)
        await student_sio.emit("send_message", {"room": room, "msg": "smoke test: hello professor", "token": student_token})
        await professor_sio.emit("send_message", {"room": room, "msg": "smoke test: hello student"})
        await asyncio.sleep(2)
        check(any(m.get("text") == "smoke test: hello professor" for m in inbox["professor"]), "professor receives student message")
        check(any(m.get("text") == "smoke test: hello student" for m in inbox["student"]), "student receives professor message")
        await student_sio.emit("join", {"room": f"session_{uuid.uuid4()}", "token": student_token})
        await asyncio.sleep(1)
        await student_sio.disconnect()
        await professor_sio.disconnect()
        history = (await api.get(f"{API}/api/sessions/{session_id}/chat", headers=student)).json()
        check({m["sender_role"] for m in history} >= {"learner", "instructor"}, "chat history stored", f"{len(history)} messages")

        step("7. xAPI -> Learning Locker")
        actor = {"mbox": f"mailto:{STUDENT[0]}@smoke-test.invalid", "name": "smoke test"}
        statement = {"actor": actor, "verb": {"id": "http://adlnet.gov/expapi/verbs/progressed"},
                     "object": {"id": "https://dronelabxr.eu/activities/smoke-test/checkpoint"}}
        first = await api.post(f"{API}/xapi/statements", headers=student, json={"session_id": session_id, "statement": statement})
        second = await api.post(f"{API}/data/xAPI/statements", auth=(env("LRS_KEY"), env("LRS_SECRET")),
                                headers={"X-Experience-API-Version": "1.0.3"},
                                json={**statement, "context": {"registration": session_id}})
        check(first.status_code == 201 and second.status_code == 200, "statements accepted by the API")
        ids = {first.json()["id"], second.json()[0]}
        found = set()
        async with httpx.AsyncClient(verify=False, timeout=10) as lrs:
            for _ in range(20):
                stored = await lrs.get(f"{LRS}/statements", params={"registration": session_id},
                                       auth=(env("LRS_KEY"), env("LRS_SECRET")), headers={"X-Experience-API-Version": "1.0.3"})
                found = {s["id"] for s in stored.json().get("statements", [])}
                if ids <= found:
                    break
                await asyncio.sleep(2)
        check(ids <= found, "both statements stored in Learning Locker with context.registration = session id")

        step("8. Session end and grade passback")
        response = await api.patch(f"{API}/api/sessions/{session_id}", headers=student, json={"completed": True, "score": 91})
        check(response.status_code == 200 and response.json()["outcome"] == "completed", "session ended (completed, 91)")
        response = await api.patch(f"{API}/api/sessions/{other_id}", headers=student,
                                   json={"completed": False, "outcome": "failed", "score": 40})
        check(response.status_code == 200, "second session ended (failed, 40)")
        grade_status = None
        for _ in range(20):
            grade_status = (await api.get(f"{API}/api/sessions/{session_id}", headers=student)).json()
            if grade_status["grade_status"]:
                break
            await asyncio.sleep(1)
        check(grade_status["grade_status"] == "sent", "grade sent to Moodle", f"{grade_status['grade_status']} {grade_status['grade_detail'] or ''}")
        moodle_user = await moodle_ws("core_webservice_get_site_info")
        report = await moodle_ws("gradereport_user_get_grade_items", courseid=course["id"], userid=moodle_user["userid"])
        items = {i["itemname"]: i.get("graderaw") for i in report["usergrades"][0]["gradeitems"]}
        label = f"{TOOL} - Mission {TTC_MISSION}"
        check(items.get(label) == 91, f"Moodle gradebook column '{label}' shows 91", str(items.get(label)))

        step("9. SUS and KPI report")
        sus = await api.post(f"{API}/api/sus", headers=student, json={"answers": [5, 1, 5, 1, 5, 1, 5, 1, 5, 1], "synthetic": True})
        check(sus.status_code == 201 and sus.json()["score"] == 100, "SUS stored and scored by the server", str(sus.json()))
        await asyncio.sleep(6)  # let the last video sample land
        params = {"from": started.isoformat(), "include_synthetic": "true"}
        kpis = (await api.get(f"{API}/api/reports/kpis", params=params, headers=ADMIN)).json()["kpis"]

        for kpi_id in ("KPI1", "KPI2", "KPI3", "KPI4", "KPI5", "KPI6"):
            first_row = next(k for k in kpis if k["kpi_id"] == kpi_id)
            check(first_row["samples"] > 0 and first_row["measured"] is not None,
                  f"{kpi_id} measured from stored data", f"{first_row['metric']}: {first_row['measured']} {first_row['unit']} (n={first_row['samples']})")
        rate = next(k for k in kpis if k["kpi_id"] == "KPI4")
        check(rate["measured"] == 0, "KPI4 reflects the failed attempt honestly (0%)", str(rate["measured"]))
        clean = (await api.get(f"{API}/api/reports/kpis", params={"from": started.isoformat()}, headers=ADMIN)).json()["kpis"]
        in_scope = next(k for k in clean if k["metric"] == "Sessions in scope")["measured"]
        check(in_scope == 0, "default report excludes synthetic test data", f"sessions in scope: {in_scope}")

        if not KEEP:
            step("Cleanup (synthetic sessions deleted; the test grade stays in Moodle)")
            for sid in (session_id, other_id):
                response = await api.delete(f"{API}/api/sessions/{sid}", headers=ADMIN)
                check(response.status_code == 200, f"deleted session {sid}")

    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("FAILED:\n  - " + "\n  - ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
