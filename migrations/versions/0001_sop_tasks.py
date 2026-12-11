"""SOP task tables and the indexes behind the three query endpoints.

Revision ID: 0001_sop_tasks
Revises:
Create Date: 2026-12-11

The indexes are deliberately **partial** (``WHERE deleted_at IS NULL`` and, for
the personal views, ``status IN ('pending','in_progress')``):

* soft-deleted rows never enter a query, so they do not belong in the index;
* the default personal list only ever looks at open work, so the hot index is
  the smallest possible one and stays cached;
* a second pair of indexes without the status predicate covers explicit
  ``status=done`` / ``status=cancelled`` lookups.

Every index ends with ``due_at, id`` — the exact ``ORDER BY`` of the API — so an
index scan returns rows already in page order and the planner never sorts 50k
rows for a page.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_sop_tasks"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPEN_WHERE = "deleted_at IS NULL AND status IN ('pending', 'in_progress')"
LIVE_WHERE = "deleted_at IS NULL"


def _platform_columns() -> list[sa.Column[sa.types.TypeEngine[object]]]:
    return [
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "sop_template",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        *_platform_columns(),
        sa.Column("name", sa.String(80), nullable=False),
    )

    op.create_table(
        "sop_instance",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        *_platform_columns(),
        sa.Column(
            "template_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sop_template.id", name="fk_sop_instance_template"),
            nullable=False,
        ),
    )

    op.create_table(
        "sop_todo",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        *_platform_columns(),
        sa.Column(
            "instance_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sop_instance.id", name="fk_sop_todo_instance"),
            nullable=False,
        ),
        sa.Column("template_name", sa.String(80), nullable=False),
        sa.Column("step_name", sa.String(80), nullable=False),
        sa.Column("assignee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("delegated_from_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("escalation_level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("biz_object_type", sa.String(30), nullable=False),
        sa.Column("biz_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("biz_object_name", sa.String(120), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'done', 'cancelled')",
            name="ck_sop_todo_status",
        ),
        sa.CheckConstraint(
            "escalation_level BETWEEN 0 AND 5", name="ck_sop_todo_escalation_level"
        ),
    )

    # Personal view — open work (the default) and all live rows.
    op.create_index(
        "ix_sop_todo_my_open_due",
        "sop_todo",
        ["assignee_id", "due_at", "id"],
        postgresql_where=sa.text(OPEN_WHERE),
    )
    op.create_index(
        "ix_sop_todo_my_due",
        "sop_todo",
        ["assignee_id", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    # Tasks I delegated, which stay in my list with delegated_out=true.
    op.create_index(
        "ix_sop_todo_delegated_open_due",
        "sop_todo",
        ["delegated_from_id", "due_at", "id"],
        postgresql_where=sa.text(OPEN_WHERE),
    )
    op.create_index(
        "ix_sop_todo_delegated_due",
        "sop_todo",
        ["delegated_from_id", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    # Supervisor (own site) and group (whole tenant) views, plus their filters.
    op.create_index(
        "ix_sop_todo_site_due",
        "sop_todo",
        ["site_id", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    op.create_index(
        "ix_sop_todo_site_assignee_due",
        "sop_todo",
        ["site_id", "assignee_id", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    op.create_index(
        "ix_sop_todo_site_template_due",
        "sop_todo",
        ["site_id", "template_name", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    op.create_index(
        "ix_sop_todo_org_due",
        "sop_todo",
        ["org_id", "due_at", "id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )
    # Business-object summary lookup (e.g. "all tasks of this contract").
    op.create_index(
        "ix_sop_todo_biz_object",
        "sop_todo",
        ["biz_object_type", "biz_object_id"],
        postgresql_where=sa.text(LIVE_WHERE),
    )


def downgrade() -> None:
    op.drop_table("sop_todo")
    op.drop_table("sop_instance")
    op.drop_table("sop_template")
