from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


# PostgreSQL uses a bounded connection pool. SQLite (used by the
# isolated test suite) does not accept pool_size/max_overflow with its
# default pool implementation.
_engine_options = {
    "echo": False,
    "pool_pre_ping": True,
}
if not settings.database_url.startswith("sqlite"):
    _engine_options.update({"pool_size": 5, "max_overflow": 10})

engine = create_engine(settings.database_url, **_engine_options)


# Create a reusable database session factory.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """
    Provide a database session to API endpoints.

    The session is always closed after the request.
    """

    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
