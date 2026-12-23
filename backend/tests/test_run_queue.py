"""실행 대기열: 동시 실행 한도가 차면 대기열에 넣고, 끝나면 순서대로 시작한다.

실제 DB와 claude 를 쓰지 않는다. SQLite 메모리 DB와 가짜 프로세스로 바꿔서 돌린다.
"""

import io
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import BigInteger
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from jb_workplace import runner

REAL_WATCH = runner._watch  # 픽스처가 바꾸기 전의 진짜 _watch
from jb_workplace.config import get_settings
from jb_workplace.models import Project, Run, Task


@compiles(BigInteger, "sqlite")
def _bigint_sqlite(*_args, **_kw) -> str:
    return "INTEGER"  # SQLite는 INTEGER 기본 키만 자동으로 번호를 매긴다


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(*_args, **_kw) -> str:
    return "JSON"


class FakeProc:
    _next_pid = 1000

    def __init__(self, *_args, **_kwargs):
        FakeProc._next_pid += 1
        self.pid = FakeProc._next_pid

    def poll(self):
        return None


@pytest.fixture
def env(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    settings = get_settings().model_copy(update={"claude_exe": str(exe), "runner_max_concurrent": 1})
    started: list[int] = []
    monkeypatch.setattr(runner, "engine", engine)
    monkeypatch.setattr(runner, "get_settings", lambda: settings)
    monkeypatch.setattr(runner.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(runner, "_watch", lambda run_id, *a: started.append(run_id))
    monkeypatch.setattr(runner, "_procs", {})

    now = datetime.now(UTC)
    with Session(engine) as db:
        project = Project(name="p", path=str(tmp_path), scanned_at=now)
        db.add(project)
        db.commit()
        for i in range(3):
            db.add(Task(project_id=project.id, title=f"t{i}", prompt=f"do {i}", created_at=now, updated_at=now))
        db.commit()
    return engine, started


def _statuses(engine) -> tuple[list[str], list[str]]:
    with Session(engine) as db:
        tasks = [t.status for t in db.exec(select(Task).order_by(Task.id)).all()]
        runs = [r.status for r in db.exec(select(Run).order_by(Run.id)).all()]
    return tasks, runs


def _finish_running(engine) -> None:
    with Session(engine) as db:
        run_id = db.exec(select(Run.id).where(Run.status == "running")).one()
    runner._finish(run_id, status="succeeded", error=None)
    runner._start_queued()  # _watch 가 끝날 때 하는 일


def test_queues_beyond_limit_and_runs_in_order(env):
    engine, started = env
    first = runner.start_run(1)
    second = runner.start_run(2)
    third = runner.start_run(3)
    assert (first.status, second.status, third.status) == ("running", "queued", "queued")
    assert _statuses(engine) == (["running", "queued", "queued"], ["running", "queued", "queued"])
    assert started == [first.id]

    _finish_running(engine)
    assert _statuses(engine) == (["review", "running", "queued"], ["succeeded", "running", "queued"])
    assert started == [first.id, second.id]

    _finish_running(engine)
    _finish_running(engine)
    assert _statuses(engine) == (["review", "review", "review"], ["succeeded", "succeeded", "succeeded"])
    assert started == [first.id, second.id, third.id]


def test_cannot_queue_same_task_twice(env):
    runner.start_run(1)
    runner.start_run(2)
    with pytest.raises(runner.RunnerError, match="대기 중"):
        runner.start_run(2)


def test_cancel_queued_restores_status_and_skips_it(env):
    engine, started = env
    runner.start_run(1)
    second = runner.start_run(2)
    third = runner.start_run(3)
    assert runner.cancel_queued(second.id)
    assert not runner.cancel_queued(second.id)
    assert _statuses(engine) == (["running", "todo", "queued"], ["running", "stopped", "queued"])

    _finish_running(engine)
    assert started[-1] == third.id
    assert _statuses(engine)[0] == ["review", "todo", "running"]


def test_resumed_run_gets_current_permissions_in_prompt(env, monkeypatch):
    engine, _ = env
    sent: list[str] = []
    monkeypatch.setattr(runner, "_watch", lambda run_id, proc, prompt, *a: sent.append(prompt))
    with Session(engine) as db:
        task = db.get(Task, 1)
        task.session_id = "sess-1"
        db.add(task)
        db.commit()
    run = runner.start_run(1, "지워 주세요")
    assert sent[0].startswith("[WorkPlace: permissions")
    assert sent[0].endswith("지워 주세요")
    with Session(engine) as db:
        assert db.get(Run, run.id).prompt == "지워 주세요"  # 화면에 보이는 지시는 그대로


class LimitProc:
    """사용 한도에 걸려 끝나는 claude 출력을 흉내 낸다."""

    def __init__(self, resets_at: datetime):
        epoch = int(resets_at.timestamp())
        lines = [
            {"type": "system", "subtype": "init", "session_id": "sess-limit", "model": "m", "tools": []},
            {"type": "rate_limit_event", "rate_limit_info": {
                "status": "rejected", "resetsAt": epoch, "rateLimitType": "five_hour",
                "unifiedWindows": {"five_hour": {"utilization": 1.0, "resetsAt": epoch},
                                   "seven_day": {"utilization": 0.5, "resetsAt": epoch + 86400}}}},
            {"type": "result", "subtype": "success", "is_error": True,
             "result": "You've hit your 5-hour limit · resets 1:20pm (Asia/Seoul)", "total_cost_usd": 0.1, "usage": {}},
        ]
        self.stdin = io.StringIO()
        self.stdout = iter(json.dumps(m) + "\n" for m in lines)
        self.stderr = iter([])
        self.pid = 1

    def wait(self):
        return 1


def _runs(engine) -> list[Run]:
    with Session(engine) as db:
        return list(db.exec(select(Run).order_by(Run.id)).all())


def test_limit_reset_time_waits_for_the_full_window():
    now = datetime.now(UTC).replace(microsecond=0)
    at, name = runner.limit_reset_time({"unifiedWindows": {
        "five_hour": {"utilization": 0.4, "resetsAt": (now + timedelta(hours=1)).timestamp()},
        "seven_day": {"utilization": 1.0, "resetsAt": (now + timedelta(days=2)).timestamp()},
    }})
    assert (at, name) == (now + timedelta(days=2), "7일")


def test_usage_limit_pauses_queue_and_resumes_first(env, monkeypatch):
    engine, started = env
    monkeypatch.setattr(runner, "_safe_scan", lambda *_: None)
    first = runner.start_run(1)
    second = runner.start_run(2)
    resets = datetime.now(UTC) + timedelta(hours=1)

    REAL_WATCH(first.id, LimitProc(resets), "do 0", 2.0, 30)
    try:
        runs = _runs(engine)
        assert (runs[0].status, runs[0].stop_reason) == ("failed", "usage_limit")
        resume = runs[2]
        assert (resume.task_id, resume.status, resume.prompt) == (1, "queued", runner.LIMIT_RESUME_PROMPT)
        assert abs(runner._aware(resume.not_before) - (resets + runner.LIMIT_RESUME_MARGIN)) < timedelta(seconds=2)
        assert _statuses(engine)[0] == ["queued", "queued", "todo"]
        assert started == [first.id]  # 초기화 전에는 아무것도 시작하지 않는다
        with Session(engine) as db:
            assert runner.queue_paused_until(db) is not None

        # 초기화 시각이 지나면 이어 가는 실행이 먼저, 그다음 원래 대기열 순서
        with Session(engine) as db:
            row = db.get(Run, resume.id)
            row.not_before = datetime.now(UTC) - timedelta(minutes=1)
            db.add(row)
            db.commit()
        runner._start_queued()
        assert started == [first.id, resume.id]
        _finish_running(engine)
        assert started == [first.id, resume.id, second.id]
    finally:
        if runner._resume_timer:
            runner._resume_timer.cancel()


def test_usage_limit_resume_stops_after_max(env, monkeypatch):
    engine, _ = env
    monkeypatch.setattr(runner, "_safe_scan", lambda *_: None)
    object.__setattr__(runner.get_settings(), "runner_limit_resume_max", 0)
    first = runner.start_run(1)
    REAL_WATCH(first.id, LimitProc(datetime.now(UTC) + timedelta(hours=1)), "do 0", 2.0, 30)
    assert [r.status for r in _runs(engine)] == ["failed"]
    assert _statuses(engine)[0][0] == "failed"


def test_other_projects_run_at_the_same_time(env, monkeypatch, tmp_path):
    """같은 프로젝트는 하나씩, 다른 프로젝트는 동시에 실행한다."""
    engine, started = env
    settings = runner.get_settings().model_copy(update={"runner_max_concurrent": 2})
    monkeypatch.setattr(runner, "get_settings", lambda: settings)
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    now = datetime.now(UTC)
    with Session(engine) as db:
        other = Project(name="q", path=str(other_dir), scanned_at=now)
        db.add(other)
        db.commit()
        db.add(Task(project_id=other.id, title="q0", prompt="do q", created_at=now, updated_at=now))
        db.commit()

    runner.start_run(1)  # 프로젝트 p: 바로 시작
    runner.start_run(2)  # 프로젝트 p: 자리는 있지만 같은 프로젝트가 실행 중이라 대기
    runner.start_run(4)  # 프로젝트 q: 바로 시작
    assert _statuses(engine)[1] == ["running", "queued", "running"]

    runner._finish(1, status="succeeded", error=None)
    runner._start_queued()  # _watch 가 끝날 때 하는 일
    assert _statuses(engine)[1] == ["succeeded", "running", "running"]
    assert started == [1, 3, 2]
