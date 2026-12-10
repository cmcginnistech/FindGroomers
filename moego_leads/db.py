"""Database engine, JSON helpers, and run rows."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, SQLModel, create_engine, select

from moego_leads.config import Config
from moego_leads.models import Run

_ENGINE = None
_ENGINE_URL = ""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def is_fresh(when: datetime | None, days: int) -> bool:
    checked = as_utc(when)
    if checked is None:
        return False
    return checked >= utcnow() - timedelta(days=days)


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: str | None, default: object) -> object:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def get_engine(config: Config):
    global _ENGINE, _ENGINE_URL
    path = config.database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path.as_posix()}"
    if _ENGINE is None or _ENGINE_URL != url:
        _ENGINE = create_engine(url, connect_args={"check_same_thread": False})
        _ENGINE_URL = url
        SQLModel.metadata.create_all(_ENGINE)
    return _ENGINE


def reset_engine() -> None:
    """Drop the cached engine. Tests use this between temporary databases."""
    global _ENGINE, _ENGINE_URL
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _ENGINE_URL = ""


@contextmanager
def session_scope(config: Config) -> Iterator[Session]:
    with Session(get_engine(config)) as session:
        yield session


def start_run(session: Session, command: str) -> Run:
    row = Run(command=command, started_at=utcnow(), stats_json="{}")
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def finish_run(session: Session, run: Run, stats: dict) -> None:
    run.finished_at = utcnow()
    run.stats_json = dumps(stats)
    session.add(run)
    session.commit()


def latest_run(session: Session, command: str) -> Run | None:
    return session.exec(select(Run).where(Run.command == command).order_by(Run.id.desc())).first()
