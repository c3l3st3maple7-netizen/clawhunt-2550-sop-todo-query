"""FastAPI application for the SOP workbench task queries (S3-SOP-016)."""


import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Annotated, Any, cast

from fastapi import Depends, FastAPI, Header, Query
from sqlalchemy import Select, and_, func, not_, select
from sqlalchemy.orm import Session, sessionmaker

from sop.config import Settings, load_settings
from sop.db import make_engine, make_session_factory, session_scope
from sop.errors import ApiError, install_error_handlers
from sop.identity import Principal, principal_from_headers
from sop.models import OPEN_STATUSES, SopTodo
from sop.queries import (
    DueFilter,
    GroupBy,
    Page,
    StatusFilter,
    apply_due,
    apply_status,
    counts_for,
    envelope,
    fetch_page,
    group_counts,
    item_payload,
    my_scope,
    team_scope,
    today_bounds,
    total_of,
)
from sop.security import verify_identity

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def create_app(
    factory: sessionmaker[Session],
    *,
    settings: Settings | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    tz = cfg.timezone
    now_provider: Clock = clock or utc_now

    if cfg.gateway_secret is None and not cfg.allow_unsigned_identity:
        raise RuntimeError(
            "SOP_GATEWAY_SECRET is required: the service refuses to trust bare identity "
            "headers. Set SOP_ALLOW_UNSIGNED_IDENTITY=1 only for local development."
        )

    app = FastAPI(
        title="会员空间平台 · SOP 待办查询接口",
        version="1.0.0",
        description="S3-SOP-016: 我的待办、角标数与团队待办查询（S2-IAM 以请求头桩接入）。",
    )
    install_error_handlers(app)

    def get_session() -> Iterator[Session]:
        yield from session_scope(factory)

    def identity(
        x_org_id: Annotated[uuid.UUID, Header(alias="X-Org-Id")],
        x_staff_id: Annotated[uuid.UUID, Header(alias="X-Staff-Id")],
        x_site_id: Annotated[uuid.UUID, Header(alias="X-Site-Id")],
        x_role: Annotated[str, Header(alias="X-Role")] = "member",
        x_signature: Annotated[str | None, Header(alias="X-Identity-Signature")] = None,
        x_timestamp: Annotated[int | None, Header(alias="X-Identity-Timestamp")] = None,
    ) -> Principal:
        """Gateway-injected identity; verified with HMAC when a secret is configured."""

        principal = principal_from_headers(x_org_id, x_staff_id, x_site_id, x_role)
        if cfg.gateway_secret is not None:
            verify_identity(
                principal,
                signature=x_signature,
                timestamp=x_timestamp,
                secret=cfg.gateway_secret,
                now_epoch=int(now_provider().timestamp()),
                max_skew=cfg.identity_max_skew,
            )
        return principal

    def page_args(page: int, page_size: int) -> Page:
        if page_size > cfg.page_size_max:
            raise ApiError(422, "PAGE_SIZE_TOO_LARGE", f"page_size must be <= {cfg.page_size_max}")
        return Page(page=page, page_size=page_size)

    def check_team_access(principal: Principal, site_id: uuid.UUID | None) -> None:
        if principal.scope == "self":
            raise ApiError(403, "SUPERVISOR_REQUIRED", "member role cannot read the team view")
        if principal.scope == "site" and site_id is not None and site_id != principal.site_id:
            raise ApiError(403, "CROSS_SITE_FORBIDDEN", "supervisor may only read their own site")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/sop/tasks/my")
    def my_tasks(
        principal: Annotated[Principal, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
        status: Annotated[StatusFilter | None, Query()] = None,
        due: Annotated[DueFilter | None, Query()] = None,
        group_by: Annotated[GroupBy, Query()] = "due",
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = cfg.page_size_default,
    ) -> dict[str, Any]:
        paging = page_args(page, page_size)
        now = now_provider()
        stmt = apply_due(apply_status(my_scope(select(SopTodo), principal), status), due, now, tz)
        total = total_of(session, stmt)
        rows = fetch_page(session, stmt, paging)
        return envelope(
            [item_payload(row, principal, now, tz) for row in rows],
            group_counts(session, stmt, group_by, now, tz),
            paging,
            total,
            now,
            tz,
            group_by=group_by,
        )

    @app.get("/api/sop/tasks/my/counts")
    def my_counts(
        principal: Annotated[Principal, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, int]:
        return counts_for(session, principal, now_provider(), tz)

    @app.get("/api/sop/tasks/team")
    def team_tasks(
        principal: Annotated[Principal, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
        site_id: Annotated[uuid.UUID | None, Query()] = None,
        assignee: Annotated[uuid.UUID | None, Query()] = None,
        template: Annotated[str | None, Query(max_length=80)] = None,
        overdue: Annotated[bool | None, Query()] = None,
        status: Annotated[StatusFilter | None, Query()] = None,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = cfg.page_size_default,
    ) -> dict[str, Any]:
        check_team_access(principal, site_id)
        paging = page_args(page, page_size)
        now = now_provider()
        stmt = apply_status(team_scope(select(SopTodo), principal, site_id), status)
        if assignee is not None:
            stmt = stmt.where(SopTodo.assignee_id == assignee)
        if template:
            stmt = stmt.where(SopTodo.template_name == template)
        if overdue is True:
            stmt = stmt.where(SopTodo.due_at < now, SopTodo.status.in_(OPEN_STATUSES))
        elif overdue is False:
            stmt = stmt.where(not_(and_(SopTodo.due_at < now, SopTodo.status.in_(OPEN_STATUSES))))
        total = total_of(session, stmt)
        rows = fetch_page(session, stmt, paging)
        effective_site = principal.site_id if principal.scope == "site" else site_id
        return envelope(
            [item_payload(row, principal, now, tz) for row in rows],
            None,
            paging,
            total,
            now,
            tz,
            scope=principal.scope,
            site_id=str(effective_site) if effective_site is not None else None,
        )

    @app.get("/api/sop/tasks/team/counts")
    def team_counts(
        principal: Annotated[Principal, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
        site_id: Annotated[uuid.UUID | None, Query()] = None,
    ) -> dict[str, int]:
        """Dashboard badges for the supervisor/group view, same rules as the list."""

        check_team_access(principal, site_id)
        now = now_provider()
        start, end = today_bounds(now, tz)
        scoped: Select[Any] = team_scope(
            cast("Select[Any]", select(SopTodo.id, SopTodo.due_at, SopTodo.status)), principal, site_id
        )
        sub = scoped.order_by(None).subquery("team")
        counts = session.execute(
            select(
                func.count()
                .filter(
                    and_(
                        sub.c.due_at >= start,
                        sub.c.due_at < end,
                        sub.c.status.in_(OPEN_STATUSES),
                    )
                )
                .label("due_today"),
                func.count()
                .filter(and_(sub.c.due_at < now, sub.c.status.in_(OPEN_STATUSES)))
                .label("overdue"),
                func.count().filter(sub.c.status.in_(OPEN_STATUSES)).label("open"),
            ).select_from(sub)
        ).one()
        return {
            "due_today": int(counts.due_today),
            "overdue": int(counts.overdue),
            "open": int(counts.open),
        }

    return app


def build_app() -> FastAPI:
    """``uvicorn --factory sop.main:build_app`` entry point."""

    settings = load_settings()
    engine = make_engine(settings)
    return create_app(make_session_factory(engine), settings=settings)
