"""Experiment runs: every session started while a run is active is tagged with it.

Start a run before a test/pilot (name, kind=pilot|test, network profile such as
wifi-baseline / 5g-embb / 5g-urllc), stop it afterwards, then compare runs with
/api/reports/kpis?run=<name>. Only one run can be active at a time.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Staff, require_staff
from app.database import get_db
from app.models.db import Run
from app.models.schemas import RunCreate, RunOut
from app.services.sessions import active_run, now_utc

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.post("", response_model=RunOut, status_code=201)
async def start_run(body: RunCreate, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    current = await active_run(db)
    if current is not None:
        raise HTTPException(409, f"Run '{current.name}' is still active; stop it first")
    run = Run(name=body.name, kind=body.kind, network_profile=body.network_profile, notes=body.notes)
    db.add(run)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, f"A run named '{body.name}' already exists")
    await db.refresh(run)
    return run


@router.get("", response_model=list[RunOut])
async def list_runs(db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    return (await db.execute(select(Run).order_by(Run.started_at.desc()))).scalars().all()


@router.get("/active", response_model=RunOut | None)
async def get_active_run(db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    return await active_run(db)


@router.post("/{name}/stop", response_model=RunOut)
async def stop_run(name: str, db: AsyncSession = Depends(get_db), staff: Staff = Depends(require_staff)):
    run = (await db.execute(select(Run).where(Run.name == name))).scalar_one_or_none()
    if run is None:
        raise HTTPException(404, f"No run named '{name}'")
    if run.ended_at is not None:
        raise HTTPException(409, f"Run '{name}' already ended at {run.ended_at.isoformat()}")
    run.ended_at = now_utc()
    await db.commit()
    await db.refresh(run)
    return run
