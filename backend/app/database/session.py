"""Database engine and session management."""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.database.base import Base

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    future=True,
)

# expire_on_commit=False — documented safety rationale (not a bug workaround):
#   * Sessions are strictly request-scoped: get_db() always closes them in its
#     finally block, and no session outlives the request that opened it.
#   * Cross-request state NEVER relies on ORM instances. The process runtime
#     stores an immutable DeviceSnapshot (plain scalars), so commit/rollback
#     expiration cannot affect status() or any other runtime logic — this is
#     enforced by test_status_lifecycle.py.
#   * Keeping attributes loaded avoids pointless re-SELECTs for rows a single
#     request reads and writes several times (register -> sync -> status).
# Flipping this to True would be safe as well (accessors are session-bound
# within a request), but it would buy nothing while adding reload churn.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables if they do not exist.

    Never drops or alters existing data. Schema evolution beyond first install
    is handled by Alembic (see ``migrations/`` and ``scripts/init_db.py``).
    """
    Base.metadata.create_all(bind=engine)
