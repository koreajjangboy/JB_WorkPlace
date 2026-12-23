"""WorkPlace가 claude 를 실행할 때 쓸 계정.

- cli: 이 PC의 Claude Code 로그인을 그대로 따른다 (VS Code·터미널에서 바꾸면 같이 바뀐다).
- personal / team: 저장해 둔 토큰(`claude setup-token`)을 CLAUDE_CODE_OAUTH_TOKEN 으로 넘긴다.

설정은 실행을 시작할 때마다 읽으므로 화면에서 바꾸면 다음 실행부터 바로 적용된다.
"""

import json
import os
import subprocess
from datetime import UTC, datetime

from sqlmodel import Session

from .db import engine
from .models import AppSetting

MODES = ("cli", "personal", "team")
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
MODE_KEY = "claude_account_mode"
TOKEN_KEYS = {"personal": "claude_token_personal", "team": "claude_token_team"}
LABELS = {"cli": "CLI 로그인 따라가기", "personal": "개인 계정", "team": "Team 계정"}


class AccountError(Exception):
    pass


def _get(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _put(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key) or AppSetting(key=key)
    row.value = value
    row.updated_at = datetime.now(UTC)
    db.add(row)


def _hint(token: str | None) -> str | None:
    """화면에 보여 줄 토큰 끝 4자리. 토큰 자체는 밖으로 내보내지 않는다."""
    return f"…{token[-4:]}" if token else None


def account_status(db: Session) -> dict:
    mode = _get(db, MODE_KEY) or "cli"
    tokens = {name: _get(db, key) for name, key in TOKEN_KEYS.items()}
    return {
        "mode": mode,
        "label": LABELS.get(mode, mode),
        "tokens": {name: {"saved": bool(t), "hint": _hint(t)} for name, t in tokens.items()},
    }


def update_account(db: Session, mode: str | None = None, tokens: dict[str, str | None] | None = None) -> dict:
    """mode 를 바꾸거나 토큰을 저장·삭제한다 (빈 문자열·None 이면 삭제)."""
    for name, token in (tokens or {}).items():
        if name not in TOKEN_KEYS:
            raise AccountError(f"알 수 없는 계정: {name}")
        token = (token or "").strip() or None
        if token and not token.startswith("sk-ant-"):
            raise AccountError("토큰 형식이 아닙니다. `claude setup-token` 이 마지막에 보여 주는 sk-ant-… 값을 붙여 넣으세요.")
        _put(db, TOKEN_KEYS[name], token)
    db.flush()
    if mode is not None:
        if mode not in MODES:
            raise AccountError(f"알 수 없는 계정 방식: {mode}")
        if mode in TOKEN_KEYS and not _get(db, TOKEN_KEYS[mode]):
            raise AccountError(f"{LABELS[mode]} 토큰을 먼저 저장하세요.")
        _put(db, MODE_KEY, mode)
    db.commit()
    return account_status(db)


def claude_env(db: Session | None = None) -> dict[str, str]:
    """claude 를 실행할 환경 변수. 고른 계정의 토큰을 넣고, cli 면 남아 있는 토큰을 뺀다."""
    if db is None:
        with Session(engine) as own:
            return claude_env(own)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    env.pop(TOKEN_ENV, None)
    mode = _get(db, MODE_KEY) or "cli"
    if mode in TOKEN_KEYS:
        token = _get(db, TOKEN_KEYS[mode])
        if not token:
            raise AccountError(f"{LABELS[mode]}으로 실행하도록 설정했지만 토큰이 없습니다. 설정 화면에서 토큰을 저장하세요.")
        env[TOKEN_ENV] = token
    return env


def verify_account(exe: str, db: Session) -> dict:
    """지금 설정으로 `claude auth status` 를 실행해 실제로 어느 계정이 쓰이는지 알려 준다 (한도는 쓰지 않는다)."""
    try:
        proc = subprocess.run(
            [exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, env=claude_env(db), creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AccountError(f"계정을 확인하지 못했습니다: {exc}") from exc
    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AccountError((proc.stderr or proc.stdout or "계정을 확인하지 못했습니다").strip()[:300]) from exc
    return {
        "logged_in": bool(info.get("loggedIn")),
        "auth_method": info.get("authMethod"),
        "subscription": info.get("subscriptionType"),
        "org_name": info.get("orgName"),
        "org_id": info.get("orgId"),
    }
