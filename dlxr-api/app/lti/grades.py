"""Grade passback to Moodle (LTI Assignment and Grade Services).

Each mission gets its own gradebook column ("<tool> - Mission N"), created by
the tool on first use (Moodle grants AGS column management to the tool, see
moodle/configure.php). The learner must have opened the Moodle activity at
least once: that launch provides the course's line-item endpoint and the
learner's LTI user id. The result is stored on the session (grade_status).
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from pylti1p3.assignments_grades import AssignmentsGradesService
from pylti1p3.grade import Grade
from pylti1p3.lineitem import LineItem
from pylti1p3.service_connector import ServiceConnector
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.config import get_settings
from app.database import SessionLocal
from app.lti.tool_config import get_tool_config
from app.models.db import LtiLaunchContext, Session
from app.services.metrics import GRADE_PUSHES

log = logging.getLogger(__name__)

# One push at a time per mission: two learners finishing the same mission at the
# same moment must not both create that mission's gradebook column.
_mission_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

SCOPE_LINEITEM = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"
SCOPE_SCORE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"


def _push(context: LtiLaunchContext, mission_id: int, score: float, outcome: str) -> None:
    settings = get_settings()
    connector = ServiceConnector(get_tool_config().registration)
    ags = AssignmentsGradesService(
        connector, {"scope": context.ags_scopes, "lineitems": context.ags_lineitems_url}
    )
    wanted = (
        LineItem()
        .set_tag(f"dlxr-mission-{mission_id}")
        .set_resource_id(f"dlxr-mission-{mission_id}")
        .set_resource_link_id(context.resource_link_id)
        .set_label(f"{settings.lti_tool_name} - Mission {mission_id}")
        .set_score_maximum(settings.lti_grade_score_maximum)
    )
    lineitem = ags.find_or_create_lineitem(wanted, find_by="tag")
    grade = (
        Grade()
        .set_score_given(score)
        .set_score_maximum(settings.lti_grade_score_maximum)
        .set_timestamp(datetime.now(timezone.utc).isoformat())
        .set_activity_progress("Completed" if outcome == "completed" else "Submitted")
        .set_grading_progress("FullyGraded")
        .set_user_id(context.lti_user_sub)
    )
    ags.put_grade(grade, lineitem)


async def push_session_grade(session_id: uuid.UUID) -> None:
    async with SessionLocal() as db:
        session = await db.get(Session, session_id)
        if session is None:
            return
        if session.score is None or session.ended_at is None:
            session.grade_status, session.grade_detail = "not_applicable", "session has no final score"
            await db.commit()
            return
        context = (
            await db.execute(
                select(LtiLaunchContext)
                .where(LtiLaunchContext.user_id == session.user_id)
                .order_by(LtiLaunchContext.last_launch_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if context is None:
            session.grade_status = "no_lti_context"
            session.grade_detail = "the learner has not opened the DroneLabXR activity in Moodle yet"
            GRADE_PUSHES.labels(result="no_lti_context").inc()
        elif not context.ags_lineitems_url or not {SCOPE_LINEITEM, SCOPE_SCORE} <= set(context.ags_scopes or []):
            session.grade_status = "failed"
            session.grade_detail = "Moodle did not grant AGS line-item management to the tool"
            GRADE_PUSHES.labels(result="failed").inc()
        else:
            try:
                async with _mission_locks[session.mission_id]:
                    await run_in_threadpool(_push, context, session.mission_id, session.score, session.outcome)
                session.grade_status, session.grade_detail = "sent", None
                GRADE_PUSHES.labels(result="sent").inc()
                log.info("Grade sent to Moodle: session=%s mission=%s score=%s",
                         session.id, session.mission_id, session.score)
            except Exception as exc:  # pylti1p3 raises plain exceptions for HTTP errors
                session.grade_status, session.grade_detail = "failed", str(exc)[:2000]
                GRADE_PUSHES.labels(result="failed").inc()
                log.exception("Grade push failed for session %s", session.id)
        await db.commit()
