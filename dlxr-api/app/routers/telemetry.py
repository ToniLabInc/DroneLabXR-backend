"""Telemetry from the headset.

WebSocket  /ws/telemetry?session_id=<uuid>&token=<access token>
  client -> server  telemetry frames (TelemetryPayload JSON), ~1 per second
  server -> client  {"type": "ping", "seq": n, "server_time": "..."} every TELEMETRY_PING_INTERVAL_SECONDS
  client -> server  {"type": "pong", "seq": n}   (answer immediately)
The API measures the round-trip time of every ping with its own clock
(KPI1). Frames are stored with the server receive time; client_ts is kept too.

HTTP  POST /api/telemetry  (same data, for clients that cannot keep a WebSocket)
"""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import bearer_token, current_user, user_from_access_token
from app.config import get_settings
from app.database import SessionLocal, get_db
from app.models.db import NetworkProbe, Session, TelemetryEvent, User
from app.models.schemas import LegacyTelemetryIn, TelemetryPayload
from app.services.metrics import FRAME_RATE, MTP_MS, RTT_MS, RTT_PROBES_LOST, TELEMETRY_FRAMES, WS_CONNECTIONS
from app.services.sessions import session_for_user, touch_sessions

router = APIRouter(tags=["telemetry"])
log = logging.getLogger(__name__)

PROBE_METHOD = "ws_app_ping"

# Keys older clients put in event_data; mapped to typed columns with an explicit source label.
LEGACY_KEYS = {"rtt": "client_rtt_ms", "network_rtt": "client_rtt_ms",
               "jitter": "client_jitter_ms", "network_jitter": "client_jitter_ms",
               "mtp": "mtp_ms", "motion_to_photon": "mtp_ms"}
LEGACY_SOURCE = "client_reported_legacy"


def _to_event(payload: TelemetryPayload, received_at: datetime) -> TelemetryEvent:
    values = payload.model_dump(exclude={"session_id"})
    data = dict(payload.event_data or {})
    for key, column in LEGACY_KEYS.items():
        if values.get(column) is None and isinstance(data.get(key), (int, float)):
            values[column] = float(data.pop(key))
            if column == "mtp_ms":
                values["mtp_source"] = values.get("mtp_source") or LEGACY_SOURCE
            else:
                values["client_net_source"] = values.get("client_net_source") or LEGACY_SOURCE
    values["event_data"] = data or None
    if payload.frame_rate is not None:
        FRAME_RATE.observe(payload.frame_rate)
    if values.get("mtp_ms") is not None:
        MTP_MS.observe(values["mtp_ms"])
    return TelemetryEvent(session_id=payload.session_id, received_at=received_at, **values)


async def _store(events: list[TelemetryEvent], probes: list[NetworkProbe], session_id: uuid.UUID) -> bool:
    """Persist a batch; return False if the session has been ended meanwhile."""
    async with SessionLocal() as db:
        session = await db.get(Session, session_id)
        if session is None or session.ended_at is not None:
            return False
        db.add_all(events)
        db.add_all(probes)
        await touch_sessions(db, {session_id})
        await db.commit()
    return True


@router.websocket("/ws/telemetry")
async def telemetry_ws(ws: WebSocket):
    settings = get_settings()
    try:
        session_id = uuid.UUID(ws.query_params.get("session_id", ""))
    except ValueError:
        await ws.close(code=1008, reason="session_id query parameter missing or invalid")
        return
    token = ws.query_params.get("token") or bearer_token(ws.headers)
    async with SessionLocal() as db:
        user = await user_from_access_token(token, db)
        session = await db.get(Session, session_id)
    if user is None:
        await ws.close(code=1008, reason="valid access token required (token query parameter)")
        return
    if session is None or session.user_id != user.id:
        await ws.close(code=1008, reason="unknown session or session of another user")
        return
    if session.ended_at is not None:
        await ws.close(code=1008, reason="session already ended")
        return

    await ws.accept()
    WS_CONNECTIONS.inc()
    log.info("Telemetry connected: session=%s user=%s", session_id, user.email)

    events: list[TelemetryEvent] = []
    probes: list[NetworkProbe] = []
    pending_pings: dict[int, tuple[float, datetime]] = {}
    last_flush = monotonic()
    # Database writes run as background tasks: the receive loop never waits for
    # the database, so a pong is timestamped as soon as it arrives (KPI1).
    store_tasks: set[asyncio.Task] = set()
    session_ended = asyncio.Event()

    async def store_batch(batch_events: list[TelemetryEvent], batch_probes: list[NetworkProbe]) -> None:
        try:
            if not await _store(batch_events, batch_probes, session_id):
                session_ended.set()
        except Exception:
            log.exception("Could not store telemetry of session %s", session_id)

    def flush() -> None:
        nonlocal events, probes
        task = asyncio.create_task(store_batch(events, probes))
        store_tasks.add(task)
        task.add_done_callback(store_tasks.discard)
        events, probes = [], []

    async def pinger():
        seq = 0
        while True:
            await asyncio.sleep(settings.telemetry_ping_interval_seconds)
            now_mono = monotonic()
            for old_seq, (sent_mono, sent_at) in list(pending_pings.items()):
                if now_mono - sent_mono > settings.telemetry_ping_timeout_seconds:
                    del pending_pings[old_seq]
                    probes.append(NetworkProbe(session_id=session_id, sent_at=sent_at, rtt_ms=None,
                                               lost=True, method=PROBE_METHOD))
                    RTT_PROBES_LOST.inc()
            seq += 1
            sent_at = datetime.now(timezone.utc)
            pending_pings[seq] = (monotonic(), sent_at)
            try:
                await ws.send_text(json.dumps({"type": "ping", "seq": seq, "server_time": sent_at.isoformat()}))
            except Exception:
                return  # connection gone: the receive loop ends the session handling

    ping_task = asyncio.create_task(pinger())
    close_reason = None
    try:
        while not session_ended.is_set():
            try:
                frame = await asyncio.wait_for(ws.receive(), timeout=settings.telemetry_flush_interval_seconds)
            except asyncio.TimeoutError:
                frame = None
            if frame is not None and frame["type"] == "websocket.disconnect":
                break
            # JSON may arrive as a text or a binary (UTF-8) WebSocket message.
            raw = None if frame is None else (frame.get("text") or (frame.get("bytes") or b"").decode("utf-8", "replace"))
            received_mono, received_at = monotonic(), datetime.now(timezone.utc)

            if raw is not None:
                try:
                    message = json.loads(raw)
                    if not isinstance(message, dict):
                        raise ValueError("not a JSON object")
                except ValueError:
                    TELEMETRY_FRAMES.labels(result="invalid_json").inc()
                    message = None
                if message is not None and message.get("type") == "pong":
                    sent = pending_pings.pop(message.get("seq"), None)
                    if sent is not None:
                        rtt = (received_mono - sent[0]) * 1000.0
                        probes.append(NetworkProbe(session_id=session_id, sent_at=sent[1], rtt_ms=rtt,
                                                   lost=False, method=PROBE_METHOD))
                        RTT_MS.observe(rtt)
                elif message is not None:
                    try:
                        payload = TelemetryPayload.model_validate(message)
                        if payload.session_id != session_id:
                            raise ValueError("session_id differs from the connection's session")
                        events.append(_to_event(payload, received_at))
                        TELEMETRY_FRAMES.labels(result="stored").inc()
                    except (ValidationError, ValueError) as exc:
                        TELEMETRY_FRAMES.labels(result="rejected").inc()
                        log.debug("Rejected telemetry frame: %s", exc)

            if (events or probes) and (
                len(events) >= settings.telemetry_batch_size
                or received_mono - last_flush >= settings.telemetry_flush_interval_seconds
            ):
                last_flush = received_mono
                flush()
        if session_ended.is_set():
            close_reason = "session ended"
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("Telemetry WebSocket error (session %s)", session_id)
    finally:
        ping_task.cancel()
        if events or probes:
            flush()
        if store_tasks:
            await asyncio.gather(*store_tasks, return_exceptions=True)
        WS_CONNECTIONS.dec()
        log.info("Telemetry disconnected: session=%s", session_id)
    if close_reason:
        await ws.close(code=1000, reason=close_reason)


@router.post("/api/telemetry", status_code=202)
async def telemetry_http(body: dict, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """Store one telemetry frame over HTTP (TelemetryPayload, or {sessionId, data} from older builds)."""
    received_at = datetime.now(timezone.utc)
    try:
        if "data" in body and ("sessionId" in body or "session_id" in body) and "event_data" not in body:
            legacy = LegacyTelemetryIn.model_validate(body)
            payload = TelemetryPayload(session_id=legacy.session_id, client_ts=legacy.timestamp,
                                       event_type="telemetry", event_data=legacy.data)
        else:
            payload = TelemetryPayload.model_validate(body)
    except ValidationError as exc:
        TELEMETRY_FRAMES.labels(result="rejected").inc()
        raise HTTPException(422, exc.errors(include_url=False, include_context=False))
    session = await session_for_user(db, payload.session_id, user, staff_allowed=False)
    if session.ended_at is not None:
        raise HTTPException(409, "Session already ended")
    db.add(_to_event(payload, received_at))
    await touch_sessions(db, {session.id})
    await db.commit()
    TELEMETRY_FRAMES.labels(result="stored").inc()
    return {"status": "stored"}
