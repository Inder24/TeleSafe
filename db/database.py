"""
Database engine setup and session factory.

Usage:
    from db.database import get_session, init_db

    init_db()                           # call once at startup — creates tables if missing
    with get_session() as session:
        session.add(some_entity)
        session.commit()
"""

from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.models import Base

_engine = None
_SessionLocal = None


def init_db(db_path: str = "telesafe.db") -> None:
    """
    Create the engine and all tables. Safe to call multiple times —
    SQLAlchemy's create_all is idempotent (won't drop existing tables).
    """
    global _engine, _SessionLocal

    db_url = f"sqlite:///{Path(db_path).resolve()}"
    _engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},  # needed for SQLite + multi-threaded use
        echo=False,
    )
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    Base.metadata.create_all(_engine)


@contextmanager
def get_session() -> Session:
    """
    Context manager that yields a SQLAlchemy session and handles
    commit/rollback/close automatically.

        with get_session() as s:
            s.add(entity)
            s.commit()
    """
    if _SessionLocal is None:
        raise RuntimeError("Database not initialised — call init_db() first.")
    session: Session = _SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
