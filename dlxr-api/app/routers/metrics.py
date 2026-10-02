"""Prometheus scrape endpoint."""

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.metrics import refresh_state_gauges

router = APIRouter(tags=["metrics"])


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(db: AsyncSession = Depends(get_db)):
    await refresh_state_gauges(db)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
