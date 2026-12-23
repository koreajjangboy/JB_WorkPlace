"""price_rule: Claude Opus 5.6, Sonnet 5.6 단가

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Anthropic 공식 단가 (USD / 100만 토큰, 2026-12 기준): 입력, 출력, 5분 캐시 쓰기, 캐시 읽기
CLAUDE_PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 2.50, 0.10),
}
UNITS = ("input_token", "output_token", "cache_write_token", "cache_read_token")
NOTE = "기본값 (Anthropic 공식 단가, 0012)"


def upgrade() -> None:
    # 화면에서 같은 단가를 이미 직접 넣었으면 그대로 둔다.
    stmt = sa.text(
        "INSERT INTO price_rule (provider_id, model, unit, price_per_unit, valid_from, note) "
        "SELECT p.id, :model, :unit, :price, '2020-01-01T00:00:00Z', :note FROM provider p "
        "WHERE p.name = 'claude' AND NOT EXISTS ("
        "SELECT 1 FROM price_rule r WHERE r.provider_id = p.id AND r.model = :model AND r.unit = :unit)"
    )
    for model, prices in CLAUDE_PRICES.items():
        for unit, per_million in zip(UNITS, prices):
            op.execute(stmt.bindparams(model=model, unit=unit, price=per_million / 1_000_000, note=NOTE))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM price_rule WHERE note = :note").bindparams(note=NOTE))
