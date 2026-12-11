"""SQLAlchemy 2 models for the SOP workbench task queries.

Every business table carries the platform-wide columns
``id, org_id, site_id, created_at, created_by, updated_at, deleted_at``.
``sop_todo`` additionally denormalises ``template_name`` and ``step_name`` so the
list endpoint never has to join, and keeps ``biz_object_*`` as a lightweight
summary of the business object the step is attached to.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_DONE = "done"
STATUS_CANCELLED = "cancelled"

# A task is "open" while it still needs work. Only open tasks can be overdue,
# and the default list (no ``status`` argument) shows open tasks.
OPEN_STATUSES: tuple[str, ...] = (STATUS_PENDING, STATUS_IN_PROGRESS)
ALL_STATUSES: tuple[str, ...] = (*OPEN_STATUSES, STATUS_DONE, STATUS_CANCELLED)

# The literal SQL predicate reused by the partial indexes. Keeping it in one
# place means the migration, the models and the tests cannot drift apart.
OPEN_PREDICATE = "status IN ('pending', 'in_progress')"


class Base(DeclarativeBase):
    pass


class PlatformColumns:
    """The seven columns every business table in this platform carries."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SopTemplate(PlatformColumns, Base):
    __tablename__ = "sop_template"

    name: Mapped[str] = mapped_column(String(80), nullable=False)


class SopInstance(PlatformColumns, Base):
    __tablename__ = "sop_instance"

    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sop_template.id"), nullable=False
    )


class SopTodo(PlatformColumns, Base):
    __tablename__ = "sop_todo"
    __table_args__ = (
        CheckConstraint(f"status IN ({', '.join(repr(s) for s in ALL_STATUSES)})", name="ck_sop_todo_status"),
        CheckConstraint("escalation_level BETWEEN 0 AND 5", name="ck_sop_todo_escalation_level"),
        Index("ix_sop_todo_biz_object", "biz_object_type", "biz_object_id"),
        # Member view: my own tasks, open ones first-class.
        Index(
            "ix_sop_todo_my_open_due",
            "assignee_id",
            "due_at",
            "id",
            postgresql_where=text(f"deleted_at IS NULL AND {OPEN_PREDICATE}"),
        ),
        # Member view when a concrete status is requested (e.g. status=done).
        Index(
            "ix_sop_todo_my_due",
            "assignee_id",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Tasks delegated *by* me stay visible to me (OR branch of the scope).
        Index(
            "ix_sop_todo_delegated_open_due",
            "delegated_from_id",
            "due_at",
            "id",
            postgresql_where=text(f"deleted_at IS NULL AND {OPEN_PREDICATE}"),
        ),
        Index(
            "ix_sop_todo_delegated_due",
            "delegated_from_id",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Supervisor / group views.
        Index(
            "ix_sop_todo_site_due",
            "site_id",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_todo_site_assignee_due",
            "site_id",
            "assignee_id",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_todo_site_template_due",
            "site_id",
            "template_name",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_sop_todo_org_due",
            "org_id",
            "due_at",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    instance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sop_instance.id"), nullable=False
    )
    template_name: Mapped[str] = mapped_column(String(80), nullable=False)
    step_name: Mapped[str] = mapped_column(String(80), nullable=False)
    assignee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    delegated_from_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_PENDING)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    escalation_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    biz_object_type: Mapped[str] = mapped_column(String(30), nullable=False)
    biz_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    biz_object_name: Mapped[str] = mapped_column(String(120), nullable=False)
