"""System Usability Scale (KPI6).

Learners get a personal link on the Moodle launch page (GET /sus?t=...). The
score is computed by the server from the 10 raw answers (Brooke, 1996):
odd items contribute (answer - 1), even items (5 - answer); sum x 2.5.
"""

import html
import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import TOKEN_SUS, current_user, decode_token
from app.database import get_db
from app.models.db import Session, SusResponse, User
from app.models.schemas import SusIn
from app.services.sessions import active_run

router = APIRouter(tags=["sus"])

ITEMS = [
    "I think that I would like to use this system frequently.",
    "I found the system unnecessarily complex.",
    "I thought the system was easy to use.",
    "I think that I would need the support of a technical person to be able to use this system.",
    "I found the various functions in this system were well integrated.",
    "I thought there was too much inconsistency in this system.",
    "I would imagine that most people would learn to use this system very quickly.",
    "I found the system very cumbersome to use.",
    "I felt very confident using the system.",
    "I needed to learn a lot of things before I could get going with this system.",
]


def sus_score(answers: list[int]) -> float:
    total = sum((a - 1) if i % 2 == 0 else (5 - a) for i, a in enumerate(answers))
    return total * 2.5


async def _store(db: AsyncSession, user: User, answers: list[int], synthetic: bool) -> SusResponse:
    # Attach the response to the run of the learner's latest session (or the active run).
    latest = (await db.execute(
        select(Session).where(Session.user_id == user.id).order_by(Session.started_at.desc()).limit(1)
    )).scalar_one_or_none()
    run_id = latest.run_id if latest and latest.run_id else getattr(await active_run(db), "id", None)
    response = SusResponse(user_id=user.id, run_id=run_id, is_synthetic=synthetic,
                           answers=answers, score=sus_score(answers))
    db.add(response)
    await db.commit()
    await db.refresh(response)
    return response


def _page(body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>DroneLabXR usability questionnaire</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f3f4f6;color:#1f2937;margin:0;padding:1.5rem}}
main{{max-width:46rem;margin:auto;background:#fff;border-radius:1rem;padding:1.5rem;box-shadow:0 10px 15px -3px rgba(0,0,0,.1)}}
fieldset{{border:1px solid #e5e7eb;border-radius:.6rem;margin:0 0 1rem;padding:.8rem}}
legend{{font-weight:600;padding:0 .3rem}} .scale{{display:flex;gap:1rem;flex-wrap:wrap;margin-top:.4rem}}
.hint{{color:#6b7280;font-size:.9rem}} button{{background:#4f46e5;color:#fff;border:0;border-radius:.5rem;padding:.7rem 1.2rem;font-size:1rem}}
</style></head><body><main>{body}</main></body></html>""")


def _user_id_from(token: str) -> uuid.UUID:
    try:
        return uuid.UUID(decode_token(token, TOKEN_SUS)["sub"])
    except (ValueError, KeyError):
        raise HTTPException(401, "This questionnaire link is invalid or has expired. Open the activity in Moodle again.")


@router.get("/sus", response_class=HTMLResponse, include_in_schema=False)
async def sus_form(t: str = Query(...)):
    _user_id_from(t)
    questions = "".join(
        f"""<fieldset><legend>{i}. {html.escape(item)}</legend><div class="scale">
<span class="hint">Strongly disagree</span>
{''.join(f'<label><input type="radio" name="q{i}" value="{v}" required> {v}</label>' for v in range(1, 6))}
<span class="hint">Strongly agree</span></div></fieldset>"""
        for i, item in enumerate(ITEMS, start=1)
    )
    return _page(f"""<h1>DroneLabXR usability questionnaire</h1>
<p class="hint">System Usability Scale. Answer every statement about the DroneLabXR training you just used.</p>
<form method="post" action="/sus"><input type="hidden" name="t" value="{html.escape(t)}">{questions}
<button type="submit">Submit</button></form>""")


@router.post("/sus", response_class=HTMLResponse, include_in_schema=False)
async def sus_submit(
    t: str = Form(...),
    q1: int = Form(...), q2: int = Form(...), q3: int = Form(...), q4: int = Form(...), q5: int = Form(...),
    q6: int = Form(...), q7: int = Form(...), q8: int = Form(...), q9: int = Form(...), q10: int = Form(...),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, _user_id_from(t))
    if user is None:
        raise HTTPException(401, "Unknown user")
    answers = SusIn(answers=[q1, q2, q3, q4, q5, q6, q7, q8, q9, q10]).answers
    response = await _store(db, user, answers, synthetic=False)
    return _page(f"<h1>Thank you!</h1><p>Your answers were recorded (SUS score {response.score:g}).</p>")


@router.post("/api/sus", status_code=201)
async def sus_api(body: SusIn, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    """Submit SUS answers from the game (10 integers 1-5, in questionnaire order)."""
    response = await _store(db, user, body.answers, synthetic=body.synthetic)
    return {"id": str(response.id), "score": response.score}
