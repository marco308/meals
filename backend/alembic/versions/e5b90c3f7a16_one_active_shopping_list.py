"""one active shopping list per household, kept by an index

Two requests that both found no active list each made one. The app showed the
older and hid the other, along with whatever had been added to it, until
"Finish shop" archived the older and the other took its place.

So before the index can go on, a household with more than one keeps the list it
has been looking at (the oldest) and the lines of the others are moved onto it.
Moved, not copied or merged: a line keeps its id, which is what a phone's queued
tick is addressed to (Q11), and its contributions. The lists left empty are
deleted. They were never shown, and archiving them would put empty shops in the
history.

Safe under a start-first rollout: the outgoing container reads and writes the
same columns, archives a list and inserts its replacement in that order, and at
worst gets a unique violation (a 500, retried by the app) where it used to make
a second list. The lock is so that it cannot make one between the tidying and
the index, which would fail this migration and the boot with it.

Revision ID: e5b90c3f7a16
Revises: c1f7a93e5d28
Create Date: 2026-12-31 07:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b90c3f7a16"
down_revision: str | Sequence[str] | None = "c1f7a93e5d28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "uq_shopping_lists_one_active"
ACTIVE = "status = 'active'"

LISTS = sa.table(
    "shopping_lists",
    sa.column("id", sa.Uuid()),
    sa.column("household_id", sa.Uuid()),
    sa.column("status", sa.String()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
ITEMS = sa.table("list_items", sa.column("list_id", sa.Uuid()))


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Writers wait, readers don't. Held until this migration commits.
        op.execute("LOCK TABLE shopping_lists IN SHARE ROW EXCLUSIVE MODE")

    kept: dict = {}
    active = bind.execute(
        sa.select(LISTS.c.id, LISTS.c.household_id)
        .where(LISTS.c.status == "active")
        .order_by(LISTS.c.created_at, LISTS.c.id)
    ).all()
    for list_id, household_id in active:
        keeper = kept.setdefault(household_id, list_id)
        if keeper != list_id:
            bind.execute(ITEMS.update().where(ITEMS.c.list_id == list_id).values(list_id=keeper))
            bind.execute(LISTS.delete().where(LISTS.c.id == list_id))

    op.create_index(
        INDEX,
        "shopping_lists",
        ["household_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE),
        sqlite_where=sa.text(ACTIVE),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name="shopping_lists")
