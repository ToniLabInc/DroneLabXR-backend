"""Start-up database preparation (after Alembic migrations).

- read-only PostgreSQL role for Grafana (DB_READONLY_USER / DB_READONLY_PASSWORD)
- kpi_settings: KPI mission ids and targets from .env, read by kpi_summary()
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.config import get_settings


def kpi_settings_from_env() -> dict[str, float]:
    s = get_settings()
    return {
        "success_mission_id": s.kpi_success_mission_id,
        "ttc_mission_id": s.kpi_ttc_mission_id,
        "kpi1_rtt_target_ms": s.kpi1_rtt_target_ms,
        "kpi2_jitter_target_ms": s.kpi2_jitter_target_ms,
        "kpi3_mtp_median_target_ms": s.kpi3_mtp_median_target_ms,
        "kpi3_mtp_p95_target_ms": s.kpi3_mtp_p95_target_ms,
        "kpi4_success_rate_target_pct": s.kpi4_success_rate_target_pct,
        "kpi5_ttc_target_minutes": s.kpi5_ttc_target_minutes,
        "kpi6_sus_target": s.kpi6_sus_target,
    }


async def _execute_formatted(conn: AsyncConnection, template: str, *values: str) -> None:
    """Build a DDL statement with PostgreSQL's format() (%I identifiers, %L literals) and run it."""
    args = ", ".join(f"CAST(:v{i} AS text)" for i in range(len(values)))
    sql = await conn.scalar(
        text(f"SELECT format(CAST(:template AS text), {args})"),
        {"template": template, **{f"v{i}": value for i, value in enumerate(values)}},
    )
    await conn.exec_driver_sql(sql)


async def prepare_database(engine: AsyncEngine) -> None:
    s = get_settings()
    role = s.db_readonly_user
    async with engine.begin() as conn:
        exists = await conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role})
        verb = "ALTER" if exists else "CREATE"
        await _execute_formatted(conn, f"{verb} ROLE %I LOGIN PASSWORD %L", role, s.db_readonly_password)
        await _execute_formatted(conn, "GRANT CONNECT ON DATABASE %I TO %I", s.db_name, role)
        await _execute_formatted(conn, "GRANT USAGE ON SCHEMA public TO %I", role)
        await _execute_formatted(conn, "GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I", role)
        await _execute_formatted(conn, "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO %I", role)

        await conn.execute(text("DELETE FROM kpi_settings"))
        for key, value in kpi_settings_from_env().items():
            await conn.execute(text("INSERT INTO kpi_settings (key, value) VALUES (:k, :v)"),
                               {"k": key, "v": float(value)})
