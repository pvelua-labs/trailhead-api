"""Database engine, session factory, and the declarative base.

SQLite, per the working agreement: Trailhead is a single-writer service and a
database server would be ceremony.
"""

import os
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.environ.get("TRAILHEAD_DATABASE_URL", "sqlite:///./trailhead.db")

engine = create_engine(
    DATABASE_URL,
    # check_same_thread is a SQLite-only guard that FastAPI's threadpool trips.
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
