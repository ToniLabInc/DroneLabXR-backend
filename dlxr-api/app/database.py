from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_settings = get_settings()

engine = create_async_engine(
    _settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    pool_size=_settings.db_pool_size,
    max_overflow=_settings.db_pool_max_overflow,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncSession:
    """Request-scoped database session (never held for the life of a WebSocket)."""
    async with SessionLocal() as session:
        yield session
