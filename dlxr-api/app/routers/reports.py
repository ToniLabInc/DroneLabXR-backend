"""KPI report and raw-data exports.

The KPI values come from the SQL function kpi_summary() (one definition, also
used by Grafana). Every value is reported with its sample count; a KPI without
measurements is null, never a placeholder.
"""

import csv
import hashlib
import hmac
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Staff, require_staff
from app.config import get_settings
from app.database import SessionLocal, get_db

router = APIRouter(prefix="/api/reports", tags=["reports"])

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
FAR_FUTURE = datetime(9999, 1, 1, tzinfo=timezone.utc)

# Raw exports: one row per stored measurement, joined with the session's run.
RAW_QUERIES = {
    "sessions": """
        SELECT s.id AS session_id, s.learner_id AS learner, s.mission_id, r.name AS run, r.network_profile,
               s.is_synthetic, s.started_at, s.ended_at, s.end_reason, s.outcome, s.score,
               extract(epoch FROM (s.ended_at - s.started_at)) AS duration_seconds, s.grade_status
        FROM sessions s LEFT JOIN runs r ON r.id = s.run_id
        WHERE {scope} ORDER BY s.started_at""",
    "network_probes": """
        SELECT p.session_id, s.learner_id AS learner, r.name AS run, p.sent_at, p.rtt_ms, p.lost, p.method
        FROM network_probes p JOIN sessions s ON s.id = p.session_id LEFT JOIN runs r ON r.id = s.run_id
        WHERE {scope} ORDER BY p.session_id, p.sent_at""",
    "video_samples": """
        SELECT v.session_id, s.learner_id AS learner, r.name AS run, v.sampled_at, v.jitter_ms, v.bitrate_kbps,
               v.loss_pct, v.rtp_packets, v.rtp_packets_lost, v.inbound_bytes
        FROM video_samples v JOIN sessions s ON s.id = v.session_id LEFT JOIN runs r ON r.id = s.run_id
        WHERE {scope} ORDER BY v.session_id, v.sampled_at""",
    "telemetry": """
        SELECT t.session_id, s.learner_id AS learner, r.name AS run, t.received_at, t.client_ts,
               t.pos_x, t.pos_y, t.pos_z, t.rot_x, t.rot_y, t.rot_z, t.rot_w, t.frame_rate, t.battery_level,
               t.mtp_ms, t.mtp_source, t.client_rtt_ms, t.client_jitter_ms, t.client_net_source,
               t.event_type, t.event_data::text AS event_data
        FROM telemetry t JOIN sessions s ON s.id = t.session_id LEFT JOIN runs r ON r.id = s.run_id
        WHERE {scope} ORDER BY t.session_id, t.received_at""",
    "xapi": """
        SELECT x.id AS statement_id, x.session_id, x.actor_mbox AS learner, r.name AS run, x.stored_at,
               x.verb_id, x.object_id, x.lrs_forwarded, x.lrs_rejected, x.statement::text AS statement
        FROM xapi_statements x JOIN sessions s ON s.id = x.session_id LEFT JOIN runs r ON r.id = s.run_id
        WHERE {scope} ORDER BY x.stored_at""",
    "sus": """
        SELECT u.email AS learner, r.name AS run, x.submitted_at, x.score, x.answers::text AS answers, x.is_synthetic
        FROM sus_responses x LEFT JOIN users u ON u.id = x.user_id LEFT JOIN runs r ON r.id = x.run_id
        WHERE (:include_synthetic OR NOT x.is_synthetic) AND (CAST(:run AS text) IS NULL OR r.name = :run)
          AND x.submitted_at >= :from_ AND x.submitted_at < :to ORDER BY x.submitted_at""",
}
SESSION_SCOPE = ("(:include_synthetic OR NOT s.is_synthetic) AND (CAST(:run AS text) IS NULL OR r.name = :run) "
                 "AND s.started_at >= :from_ AND s.started_at < :to")


def _params(run, from_, to, include_synthetic):
    return {"run": run or None, "from_": from_ or EPOCH, "to": to or FAR_FUTURE,
            "include_synthetic": include_synthetic}


@router.get("/kpis")
async def kpi_report(
    run: str | None = None,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    include_synthetic: bool = False,
    db: AsyncSession = Depends(get_db),
    staff: Staff = Depends(require_staff),
):
    """KPI1-KPI6 for a run and/or time window (sessions by start time)."""
    params = _params(run, from_, to, include_synthetic)
    rows = (await db.execute(
        text("SELECT * FROM kpi_summary(CAST(:run AS text), :from_, :to, :include_synthetic)"), params
    )).mappings().all()
    return {
        "scope": {"run": params["run"], "from": params["from_"], "to": params["to"],
                  "include_synthetic": include_synthetic},
        "generated_at": datetime.now(timezone.utc),
        "kpis": [dict(row) for row in rows],
    }


def _pseudonym(value: str | None) -> str | None:
    if not value:
        return value
    digest = hmac.new(get_settings().jwt_secret.encode(), value.lower().encode(), hashlib.sha256).hexdigest()
    return f"learner-{digest[:12]}"


@router.get("/{kind}.csv")
async def raw_export(
    kind: str,
    run: str | None = None,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    include_synthetic: bool = False,
    pseudonymize: bool = True,
    staff: Staff = Depends(require_staff),
):
    """CSV export of stored data. Learner e-mails are replaced by stable pseudonyms unless pseudonymize=false."""
    if kind not in RAW_QUERIES:
        raise HTTPException(404, f"Unknown export '{kind}'. Available: {', '.join(RAW_QUERIES)}")
    query = text(RAW_QUERIES[kind].replace("{scope}", SESSION_SCOPE))
    params = _params(run, from_, to, include_synthetic)

    async def rows():
        async with SessionLocal() as db:
            result = await db.stream(query, params)
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(result.keys())
            async for row in result:
                values = list(row)
                if pseudonymize:
                    values = [_pseudonym(v) if k == "learner" else v for k, v in zip(result.keys(), values)]
                    if kind == "xapi":
                        values[-1] = None  # the raw statement contains the e-mail
                writer.writerow(values)
                if buffer.tell() > 64_000:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()
            yield buffer.getvalue()

    filename = f"dlxr-{kind}-{run or 'all'}.csv"
    return StreamingResponse(rows(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
