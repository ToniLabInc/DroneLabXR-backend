"""Server-measured video quality of every live headset stream (KPI2 and video QoS).

Every VIDEO_STATS_POLL_INTERVAL_SECONDS the API reads MediaMTX's WebRTC
sessions (GET /v3/webrtcsessions/list). For each publisher on a
session_<uuid> path it stores one sample:
  jitter_ms     RTP interarrival jitter (RFC 3550) measured by MediaMTX on the
                incoming stream, converted from RTP clock units to ms with
                KPI_VIDEO_RTP_CLOCK_RATE (90000 for video)
  bitrate_kbps  inbound bytes since the previous sample / elapsed time
  loss_pct      RTP packets lost / (received + lost) since the previous sample
"""

import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone
from time import monotonic

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models.db import Session, VideoSample
from app.services.metrics import VIDEO_BITRATE_KBPS, VIDEO_JITTER_MS
from app.services.sessions import touch_sessions

log = logging.getLogger(__name__)

SESSION_PATH = re.compile(r"session_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


async def _list_webrtc_sessions(client: httpx.AsyncClient) -> list[dict]:
    items, page = [], 0
    while True:
        response = await client.get("/v3/webrtcsessions/list", params={"page": page, "itemsPerPage": 100})
        response.raise_for_status()
        data = response.json()
        items.extend(data.get("items") or [])
        page += 1
        if page >= int(data.get("pageCount") or 0):
            return items


async def sample_once(client: httpx.AsyncClient, previous: dict) -> int:
    settings = get_settings()
    items = await _list_webrtc_sessions(client)
    now, now_mono = datetime.now(timezone.utc), monotonic()
    samples: list[VideoSample] = []
    seen: set[str] = set()
    for item in items:
        match = SESSION_PATH.fullmatch(item.get("path") or "")
        if item.get("state") != "publish" or match is None:
            continue
        mediamtx_id = str(item["id"])
        seen.add(mediamtx_id)
        inbound_bytes = int(item.get("inboundBytes") or 0)
        packets = int(item.get("inboundRTPPackets") or 0)
        lost = int(item.get("inboundRTPPacketsLost") or 0)
        bitrate = loss = None
        prev = previous.get(mediamtx_id)
        if prev is not None:
            elapsed = now_mono - prev[0]
            if elapsed > 0:
                bitrate = (inbound_bytes - prev[1]) * 8 / elapsed / 1000.0
            window = (packets - prev[2]) + (lost - prev[3])
            if window > 0:
                loss = 100.0 * (lost - prev[3]) / window
        previous[mediamtx_id] = (now_mono, inbound_bytes, packets, lost)
        if packets == 0:
            continue  # no media received yet: nothing has been measured
        session_id = uuid.UUID(match.group(1))
        jitter_ms = float(item.get("inboundRTPPacketsJitter") or 0.0) / settings.kpi_video_rtp_clock_rate * 1000.0
        samples.append(VideoSample(
            session_id=session_id, sampled_at=now, mediamtx_session_id=mediamtx_id,
            inbound_bytes=inbound_bytes, rtp_packets=packets, rtp_packets_lost=lost,
            jitter_ms=jitter_ms, bitrate_kbps=bitrate, loss_pct=loss,
        ))
    for mediamtx_id in set(previous) - seen:
        del previous[mediamtx_id]

    VIDEO_JITTER_MS.clear()
    VIDEO_BITRATE_KBPS.clear()
    if not samples:
        return 0
    async with SessionLocal() as db:
        known = set((await db.execute(
            select(Session.id).where(Session.id.in_({s.session_id for s in samples}))
        )).scalars())
        stored = [s for s in samples if s.session_id in known]
        db.add_all(stored)
        await touch_sessions(db, known)
        await db.commit()
    for sample in stored:
        VIDEO_JITTER_MS.labels(session_id=str(sample.session_id)).set(sample.jitter_ms)
        if sample.bitrate_kbps is not None:
            VIDEO_BITRATE_KBPS.labels(session_id=str(sample.session_id)).set(sample.bitrate_kbps)
    return len(stored)


async def run_video_sampler(stop: asyncio.Event) -> None:
    settings = get_settings()
    previous: dict[str, tuple[float, int, int, int]] = {}
    async with httpx.AsyncClient(base_url=settings.mediamtx_api_url, timeout=5.0) as client:
        while not stop.is_set():
            try:
                await sample_once(client, previous)
            except httpx.HTTPError as exc:
                log.warning("MediaMTX API not reachable: %s", exc)
            except Exception:
                log.exception("Video sampling failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.video_stats_poll_interval_seconds)
            except asyncio.TimeoutError:
                pass
