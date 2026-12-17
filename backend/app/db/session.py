import logging
import time
from collections.abc import Generator
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


@dataclass(frozen=True)
class DatabaseHealthStatus:
    """Result of a database connectivity check."""

    connected: bool
    latency_ms: float | None = None
    error: str | None = None


def get_engine() -> Engine:
    """Return the lazily initialized SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        is_sqlite = settings.database_url.startswith("sqlite")
        engine_kwargs: dict[str, object] = {
            "pool_pre_ping": True,
            "future": True,
        }
        if not is_sqlite:
            engine_kwargs.update(
                {
                    "pool_size": 10,
                    "max_overflow": 20,
                    "pool_timeout": 30,
                    "pool_recycle": 1800,
                }
            )
        _engine = create_engine(settings.database_url, **engine_kwargs)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the lazily initialized SQLAlchemy session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session and closes it safely."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def check_database_health() -> DatabaseHealthStatus:
    """Execute a lightweight query to verify PostgreSQL connectivity."""
    start = time.perf_counter()
    try:
        engine = get_engine()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return DatabaseHealthStatus(connected=True, latency_ms=latency_ms)
    except SQLAlchemyError as exc:
        logger.error("PostgreSQL health check failed: %s", exc)
        return DatabaseHealthStatus(connected=False, error=str(exc))
    except Exception as exc:
        logger.exception("Unexpected error during PostgreSQL health check")
        return DatabaseHealthStatus(connected=False, error=str(exc))
