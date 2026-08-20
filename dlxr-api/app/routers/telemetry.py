"""WebSocket endpoint for real-time telemetry from XR headsets.

Unity sends JSON frames every 1-2 seconds with position, rotation,
frame rate, battery level, and custom events.
"""

import json
import logging
import uuid
import asyncio
from time import monotonic

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.db import TelemetryEvent, Session
from app.models.schemas import TelemetryPayload
from app.config import get_settings
from app.services.metrics import (
    TELEMETRY_EVENTS,
    FRAME_RATE,
    WS_CONNECTIONS,
    NETWORK_RTT,
    NETWORK_JITTER,
    MOTION_TO_PHOTON,
    BATTERY_LEVEL,
)

router = APIRouter(tags=["telemetry"])
log = logging.getLogger(__name__)


@router.websocket("/ws/telemetry")
async def telemetry_ws(ws: WebSocket, db: AsyncSession = Depends(get_db)):
    """Persistent WebSocket connection from the XR headset.

    Protocol:
        1. Client connects to ws://<host>/ws/telemetry
        2. Client sends JSON messages matching TelemetryPayload
        3. Server stores each frame in the database
        4. On disconnect, connection is cleaned up
    """
    settings = get_settings()

    session_param = ws.query_params.get("session_id")
    if settings.telemetry_require_session_query and not session_param:
        await ws.close(code=1008, reason="Missing required session_id query parameter")
        return

    validated_session_id: uuid.UUID | None = None
    if session_param:
        try:
            validated_session_id = uuid.UUID(session_param)
        except ValueError:
            await ws.close(code=1008, reason="Invalid session_id format")
            return

        session = await db.get(Session, validated_session_id)
        if not session:
            await ws.close(code=1008, reason="Unknown session_id")
            return

    await ws.accept()
    WS_CONNECTIONS.inc()
    log.info("WebSocket connected: %s", ws.client)

    batch_size = max(1, settings.telemetry_batch_size)
    flush_interval = max(0.1, settings.telemetry_flush_interval_seconds)
    pending_events: list[TelemetryEvent] = []
    last_flush = monotonic()

    async def flush_pending() -> None:
        nonlocal pending_events, last_flush
        if not pending_events:
            return
        db.add_all(pending_events)
        await db.commit()
        pending_events = []
        last_flush = monotonic()

    try:
        while True:
            try:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=flush_interval)
            except asyncio.TimeoutError:
                if pending_events and (monotonic() - last_flush) >= flush_interval:
                    await flush_pending()
                continue

            data = json.loads(raw)
            payload = TelemetryPayload(**data)

            if validated_session_id and payload.session_id != validated_session_id:
                await ws.close(code=1008, reason="session_id mismatch")
                return

            event = TelemetryEvent(
                session_id=payload.session_id,
                pos_x=payload.pos_x,
                pos_y=payload.pos_y,
                pos_z=payload.pos_z,
                rot_x=payload.rot_x,
                rot_y=payload.rot_y,
                rot_z=payload.rot_z,
                rot_w=payload.rot_w,
                frame_rate=payload.frame_rate,
                battery_level=payload.battery_level,
                event_type=payload.event_type,
                event_data=payload.event_data,
            )
            pending_events.append(event)

            TELEMETRY_EVENTS.inc()
            if payload.frame_rate is not None:
                FRAME_RATE.observe(payload.frame_rate)
            if payload.battery_level is not None:
                BATTERY_LEVEL.labels(session_id=str(payload.session_id)).set(payload.battery_level)

            if payload.event_data:
                rtt = payload.event_data.get("rtt") or payload.event_data.get("network_rtt")
                if rtt is not None:
                    try:
                        NETWORK_RTT.observe(float(rtt))
                    except (ValueError, TypeError):
                        pass
                jitter = payload.event_data.get("jitter") or payload.event_data.get("network_jitter")
                if jitter is not None:
                    try:
                        NETWORK_JITTER.observe(float(jitter))
                    except (ValueError, TypeError):
                        pass
                mtp = payload.event_data.get("mtp") or payload.event_data.get("motion_to_photon")
                if mtp is not None:
                    try:
                        MOTION_TO_PHOTON.observe(float(mtp))
                    except (ValueError, TypeError):
                        pass

            if len(pending_events) >= batch_size:
                await flush_pending()

    except WebSocketDisconnect:
        log.info("WebSocket disconnected: %s", ws.client)
    except json.JSONDecodeError as exc:
        log.warning("Bad JSON from WebSocket: %s", exc)
        await ws.close(code=1003, reason="Invalid JSON")
    except Exception:
        log.exception("Telemetry WebSocket error")
        await ws.close(code=1011, reason="Internal telemetry error")
    finally:
        try:
            await flush_pending()
        except Exception:
            log.exception("Failed flushing buffered telemetry events")
        WS_CONNECTIONS.dec()
        if validated_session_id:
            try:
                BATTERY_LEVEL.remove(str(validated_session_id))
            except KeyError:
                pass
