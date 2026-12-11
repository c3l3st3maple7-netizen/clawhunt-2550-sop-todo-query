"""Query construction, grouping and serialisation.

Rules encoded here (each one has a test in ``tests/``):

* **Scope** — ``member`` sees rows where they are the assignee *or* the person
  who delegated the task; ``supervisor`` sees their own site; ``group`` sees the
  whole tenant. Every statement also carries ``org_id``, so a forged or stale
  site id can never cross a tenant boundary.
* **Soft delete** — ``deleted_at IS NULL`` in every statement and in every
  partial index predicate.
* **Ordering** — ``ORDER BY due_at, id``. Ordering by ``due_at`` alone leaves
  rows with equal timestamps in an undefined order, which makes page 2 repeat
  or skip rows; ``id`` is the deterministic tie-breaker.
* **Group counts** — computed with one aggregate over the *whole* filtered set,
  not over the current page, so a page never shows a wrong badge.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import Select, and_, case, func, literal, or_, select
from sqlalchemy.orm import Session

from sop.identity import Principal
from sop.models import OPEN_STATUSES, SopTodo

DueFilter = Literal["today", "overdue", "week"]
GroupBy = Literal["due", "object"]
StatusFilter = Literal["open", "pending", "in_progress", "done", "cancelled"]

OVERDUE_KEY = "overdue"
FIXED_KEYS = (OVERDUE_KEY,)


@dataclass(frozen=True)
class Page:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        return self.page_size


def local_now(now: datetime, tz: ZoneInfo) -> datetime:
    return now.astimezone(tz)


def today_bounds(now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """[00:00, next 00:00) of the tenant's business day, in its own time zone."""

    start = local_now(now, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def apply_status(stmt: Select[Any], status: StatusFilter | None) -> Select[Any]:
    if status is None or status == "open":
        return stmt.where(SopTodo.status.in_(OPEN_STATUSES))
    return stmt.where(SopTodo.status == status)


def apply_due(stmt: Select[Any], due: DueFilter | None, now: datetime, tz: ZoneInfo) -> Select[Any]:
    if due is None:
        return stmt
    start, end = today_bounds(now, tz)
    if due == "today":
        return stmt.where(SopTodo.due_at >= start, SopTodo.due_at < end)
    if due == "overdue":
        # Overdue is defined on open work only; a finished task is never late.
        return stmt.where(SopTodo.due_at < now, SopTodo.status.in_(OPEN_STATUSES))
    return stmt.where(SopTodo.due_at >= start, SopTodo.due_at < start + timedelta(days=7))


def my_scope(stmt: Select[Any], principal: Principal) -> Select[Any]:
    return stmt.where(
        SopTodo.org_id == principal.org_id,
        SopTodo.deleted_at.is_(None),
        or_(
            SopTodo.assignee_id == principal.staff_id,
            SopTodo.delegated_from_id == principal.staff_id,
        ),
    )


def team_scope(stmt: Select[Any], principal: Principal, site_id: uuid.UUID | None) -> Select[Any]:
    stmt = stmt.where(SopTodo.org_id == principal.org_id, SopTodo.deleted_at.is_(None))
    if principal.scope == "site":
        return stmt.where(SopTodo.site_id == principal.site_id)
    if site_id is not None:
        return stmt.where(SopTodo.site_id == site_id)
    return stmt


def relation_of(row: SopTodo, principal: Principal) -> str:
    if row.assignee_id == principal.staff_id and row.delegated_from_id is not None:
        return "delegatee"
    if row.assignee_id == principal.staff_id:
        return "owner"
    return "delegator"


def is_overdue(row: SopTodo, now: datetime) -> bool:
    return row.due_at < now and row.status in OPEN_STATUSES


def item_payload(row: SopTodo, principal: Principal, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    relation = relation_of(row, principal)
    return {
        "id": str(row.id),
        "instance_id": str(row.instance_id),
        "template": {"name": row.template_name, "step": row.step_name},
        "status": row.status,
        "due_at": row.due_at.astimezone(tz).isoformat(),
        "due_date": row.due_at.astimezone(tz).date().isoformat(),
        "overdue": is_overdue(row, now),
        "escalation_level": row.escalation_level,
        "delegated": relation == "delegatee",
        "delegated_out": relation == "delegator",
        "relation": relation,
        "biz_object": {
            "type": row.biz_object_type,
            "id": str(row.biz_object_id),
            "name": row.biz_object_name,
        },
    }


def total_of(session: Session, stmt: Select[Any]) -> int:
    sub = stmt.order_by(None).subquery("filtered")
    value = session.execute(select(func.count()).select_from(sub)).scalar_one()
    return int(value)


def _group_key_expression(
    sub: Any, group_by: GroupBy, now: datetime, tz: ZoneInfo
) -> Any:
    if group_by == "object":
        return sub.c.biz_object_type
    return case(
        (and_(sub.c.due_at < now, sub.c.status.in_(OPEN_STATUSES)), literal(OVERDUE_KEY)),
        else_=func.to_char(func.timezone(tz.key, sub.c.due_at), literal("YYYY-MM-DD")),
    )


def group_counts(
    session: Session, stmt: Select[Any], group_by: GroupBy, now: datetime, tz: ZoneInfo
) -> list[dict[str, Any]]:
    """Counts per group over the whole filtered set (ignores LIMIT/OFFSET)."""

    sub = stmt.order_by(None).subquery("filtered")
    key = _group_key_expression(sub, group_by, now, tz)
    rows = session.execute(
        select(key.label("group_key"), func.count().label("n")).select_from(sub).group_by(key)
    ).all()
    groups: list[dict[str, Any]] = [
        {"key": str(group_key), "count": int(count)} for group_key, count in rows
    ]
    if group_by == "due":
        groups.sort(key=lambda g: (g["key"] != OVERDUE_KEY, g["key"]))
    else:
        groups.sort(key=lambda g: (-g["count"], g["key"]))
    return groups


def fetch_page(session: Session, stmt: Select[Any], page: Page) -> list[SopTodo]:
    rows = session.execute(
        stmt.order_by(SopTodo.due_at.asc(), SopTodo.id.asc())
        .offset(page.offset)
        .limit(page.limit)
    ).scalars()
    return list(rows)


def envelope(
    items: list[dict[str, Any]],
    groups: list[dict[str, Any]] | None,
    page: Page,
    total: int,
    now: datetime,
    tz: ZoneInfo,
    **extra: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "items": items,
        "page": page.page,
        "page_size": page.page_size,
        "total": total,
        "total_pages": (total + page.page_size - 1) // page.page_size,
        "has_more": page.offset + len(items) < total,
        "as_of": now.astimezone(tz).isoformat(),
    }
    if groups is not None:
        body["groups"] = groups
    body.update(extra)
    return body


def counts_for(session: Session, principal: Principal, now: datetime, tz: ZoneInfo) -> dict[str, int]:
    start, end = today_bounds(now, tz)
    counts = select(
        func.count()
        .filter(
            and_(
                SopTodo.due_at >= start,
                SopTodo.due_at < end,
                SopTodo.status.in_(OPEN_STATUSES),
            )
        )
        .label("due_today"),
        func.count().filter(and_(SopTodo.due_at < now, SopTodo.status.in_(OPEN_STATUSES))).label("overdue"),
        func.count().filter(SopTodo.status.in_(OPEN_STATUSES)).label("open"),
    ).select_from(SopTodo)
    stmt = my_scope(cast("Select[Any]", counts), principal)
    row = session.execute(stmt).one()
    return {"due_today": int(row.due_today), "overdue": int(row.overdue), "open": int(row.open)}
