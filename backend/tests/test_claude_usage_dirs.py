"""여러 세션 기록 폴더: 같은 세션의 사본은 합쳐서 한 번만 세고, 사본이 지워져도 집계가 줄지 않는다."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import BigInteger
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from jb_workplace import sync, usage
from jb_workplace.config import get_settings
from jb_workplace.models import ClaudeSession, Provider, UsageRecord


@compiles(BigInteger, "sqlite")
def _bigint_sqlite(*_args, **_kw) -> str:
    return "INTEGER"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(*_args, **_kw) -> str:
    return "JSON"


def _write(path, ids):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({
        "type": "assistant", "sessionId": path.stem, "cwd": "C:\\x", "timestamp": "2026-11-30T03:00:00Z",
        "message": {"id": i, "role": "assistant", "model": "claude-opus-5-5", "content": [],
                    "usage": {"input_tokens": 1, "output_tokens": 9}},
    }) + "\n" for i in ids), encoding="utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    main, extra = tmp_path / "main", tmp_path / "personal"
    settings = get_settings().model_copy(
        update={"claude_projects_dir": main, "claude_extra_projects_dirs": str(extra)}
    )
    for module in (sync, usage):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(sync, "_copy_mtimes", {})
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Provider(id=1, name="claude", created_at=datetime.now(UTC)))
        db.commit()
        yield db, main / "p", extra / "p"


def _scan(db):
    """세션을 색인하고 바뀐 세션만 다시 센다. {세션: 토큰}을 돌려준다."""
    sync._sync_sessions(db, [])
    provider = db.get(Provider, 1)
    for sid in sorted(sync._changed_sessions):
        usage.sync_session_usage(db, db.get(ClaudeSession, sid), provider)
    db.commit()
    return {r.source_ref.split(":")[1]: r.quantity for r in db.exec(select(UsageRecord)).all()}


def test_diverged_copies_are_merged_without_double_counting(env):
    db, main, extra = env
    _write(main / "s1.jsonl", ["a", "b", "c"])
    _write(extra / "s1.jsonl", ["b", "c", "d"])
    _write(extra / "s2.jsonl", ["x"])
    assert _scan(db) == {"s1": 40, "s2": 10}
    assert db.get(ClaudeSession, "s1").file_path == str(main / "s1.jsonl")


def test_copy_added_later_updates_an_already_counted_session(env):
    db, main, extra = env
    _write(main / "s1.jsonl", ["a"])
    assert _scan(db) == {"s1": 10}
    _write(extra / "s1.jsonl", ["a", "b"])
    assert _scan(db) == {"s1": 20}
    _scan(db)
    assert not sync._changed_sessions  # 바뀐 것이 없으면 다시 세지 않는다


def test_usage_does_not_shrink_when_the_main_file_is_cleaned_up(env):
    db, main, extra = env
    _write(main / "s1.jsonl", ["a", "b", "c"])
    _write(extra / "s1.jsonl", ["a", "b"])
    assert _scan(db) == {"s1": 30}
    (main / "s1.jsonl").unlink()
    assert _scan(db) == {"s1": 30}
    assert db.get(ClaudeSession, "s1").file_path == str(extra / "s1.jsonl")
