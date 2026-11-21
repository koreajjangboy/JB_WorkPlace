"""실행 대기열: 동시 실행 한도가 차면 대기열에 넣고, 끝나면 순서대로 시작한다.

실제 DB와 claude 를 쓰지 않는다. SQLite 메모리 DB와 가짜 프로세스로 바꿔서 돌린다.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from jb_workplace import runner
from jb_workplace.config import get_settings
from jb_workplace.models import Project, Run, Task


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
