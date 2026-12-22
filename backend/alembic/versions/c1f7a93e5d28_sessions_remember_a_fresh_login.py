"""sessions remember a fresh login

A session minted by signing in again at the identity provider records when, and
only that confirms what a password would (Q33). A nullable column and nothing
else, so the outgoing container keeps serving through a start-first rollout: it
never reads it. Sessions made before this simply confirm nothing.

Revision ID: c1f7a93e5d28
Revises: 807a17bc37c9
Create Date: 2026-12-22 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1f7a93e5d28"
down_revision: str | Sequence[str] | None = "807a17bc37c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_tokens", schema=None) as batch_op:
        batch_op.add_column(sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("auth_tokens", schema=None) as batch_op:
        batch_op.drop_column("confirmed_at")
