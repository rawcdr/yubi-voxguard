"""SQLAlchemy 2.x engine and session management."""

from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker


def create_db_engine(
    database_url: str,
    *,
    echo: bool = False,
    pool_size: int = 10,
    max_overflow: int = 20,
    pool_timeout: float = 30.0,
) -> Engine:
    """Create a configured SQLAlchemy Engine compatible with SQLite and PostgreSQL."""
    url = make_url(database_url)
    is_sqlite = url.drivername.startswith("sqlite")

    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "future": True,
    }
    if is_sqlite:
        engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15.0}
    else:
        engine_kwargs["pool_pre_ping"] = True
        engine_kwargs["pool_size"] = pool_size
        engine_kwargs["max_overflow"] = max_overflow
        engine_kwargs["pool_timeout"] = pool_timeout

    engine = create_engine(database_url, **engine_kwargs)

    if is_sqlite:
        is_memory = url.database in (None, "", ":memory:")

        @event.listens_for(engine, "connect")
        def _configure_sqlite_connection(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy session factory with predictable commit behavior."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
