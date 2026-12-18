"""Claude 실행 계정: 화면에서 고른 계정의 토큰을 실행 환경에 넣는다. 실제 DB 대신 SQLite 메모리 DB를 쓴다."""

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from jb_workplace.claude_account import TOKEN_ENV, AccountError, account_status, claude_env, update_account
from jb_workplace.models import AppSetting

PERSONAL = "sk-ant-oat01-personal-abcd"
TEAM = "sk-ant-oat01-team-wxyz"


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[AppSetting.__table__])
    with Session(engine) as session:
        yield session


def test_default_follows_cli_login_and_drops_inherited_token(db, monkeypatch):
    monkeypatch.setenv(TOKEN_ENV, "sk-ant-inherited")
    assert account_status(db)["mode"] == "cli"
    env = claude_env(db)
    assert TOKEN_ENV not in env
    assert env["PYTHONUTF8"] == "1"


def test_switching_applies_without_restart(db):
    update_account(db, tokens={"personal": PERSONAL, "team": TEAM})
    update_account(db, mode="personal")
    assert claude_env(db)[TOKEN_ENV] == PERSONAL
    update_account(db, mode="team")
    assert claude_env(db)[TOKEN_ENV] == TEAM
    update_account(db, mode="cli")
    assert TOKEN_ENV not in claude_env(db)


def test_status_never_exposes_the_token(db):
    status = update_account(db, mode="personal", tokens={"personal": PERSONAL})
    assert status["tokens"]["personal"] == {"saved": True, "hint": "…abcd"}
    assert status["tokens"]["team"] == {"saved": False, "hint": None}
    assert PERSONAL not in str(status)


def test_cannot_pick_an_account_without_a_token(db):
    with pytest.raises(AccountError):
        update_account(db, mode="team")
    assert account_status(db)["mode"] == "cli"


def test_rejects_values_that_are_not_tokens(db):
    with pytest.raises(AccountError):
        update_account(db, tokens={"personal": "hello"})


def test_deleting_the_active_token_makes_runs_fail_instead_of_using_another_account(db):
    update_account(db, mode="personal", tokens={"personal": PERSONAL})
    update_account(db, tokens={"personal": ""})
    with pytest.raises(AccountError):
        claude_env(db)
