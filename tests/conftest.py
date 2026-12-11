"""Shared fixtures: a real PostgreSQL 16 database built by the Alembic migration.

Set ``PIC_TEST_DSN`` (or ``DATABASE_URL``) to a scratch database; the suite
drops and recreates the schema in it, so never point it at real data.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from sop.config import Settings
from sop.main import create_app
from sop.models import SopInstance, SopTemplate, SopTodo

ROOT = Path(__file__).resolve().parent.parent

ORG = uuid.UUID("00000000-0000-0000-0000-0000000a0001")
ORG_OTHER = uuid.UUID("00000000-0000-0000-0000-0000000a0002")
SITE_A = uuid.UUID("00000000-0000-0000-0000-0000000b0001")
SITE_B = uuid.UUID("00000000-0000-0000-0000-0000000b0002")
STAFF_ME = uuid.UUID("00000000-0000-0000-0000-0000000c0001")
STAFF_OTHER = uuid.UUID("00000000-0000-0000-0000-0000000c0002")
STAFF_BOSS = uuid.UUID("00000000-0000-0000-0000-0000000c0003")
STAFF_SITE_B = uuid.UUID("00000000-0000-0000-0000-0000000c0004")

# 2026-12-11 12:00 in Asia/Shanghai (04:00 UTC) — fixed so every boundary
# assertion is reproducible regardless of when the suite runs.
FIXED_NOW = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)
TODAY_START = datetime(2026, 12, 10, 16, 0, tzinfo=UTC)
WEEK_END = TODAY_START + timedelta(days=7)


def _dsn() -> str:
    dsn = os.environ.get("PIC_TEST_DSN") or os.environ.get("DATABASE_URL")
    if not dsn:
        pytest.exit("PIC_TEST_DSN (or DATABASE_URL) must point at a scratch PostgreSQL 16 database")
    return dsn


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    dsn = _dsn()
    eng = create_engine(dsn, future=True, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    os.environ["DATABASE_URL"] = dsn
    alembic_cfg = Config(str(ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(alembic_cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE sop_todo, sop_instance, sop_template CASCADE"))


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        yield s


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = create_app(
        factory,
        settings=Settings(database_url="unused", timezone=_tz(), allow_unsigned_identity=True),
        clock=lambda: FIXED_NOW,
    )
    with TestClient(app) as test_client:
        yield test_client


def _tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo("Asia/Shanghai")


@pytest.fixture
def template(session: Session) -> SopTemplate:
    row = SopTemplate(org_id=ORG, site_id=SITE_A, name="招商跟进 SOP")
    session.add(row)
    session.commit()
    return row


@pytest.fixture
def instance(session: Session, template: SopTemplate) -> SopInstance:
    row = SopInstance(org_id=ORG, site_id=SITE_A, template_id=template.id)
    session.add(row)
    session.commit()
    return row


def make_todo(
    session: Session,
    instance: SopInstance,
    *,
    due_at: datetime = FIXED_NOW,
    assignee: uuid.UUID = STAFF_ME,
    status: str = "pending",
    delegated_from: uuid.UUID | None = None,
    site: uuid.UUID = SITE_A,
    org: uuid.UUID = ORG,
    template_name: str = "招商跟进 SOP",
    step_name: str = "初次联系",
    biz_type: str = "lead",
    biz_name: str = "虚构客户 A",
    escalation: int = 0,
    deleted: bool = False,
) -> SopTodo:
    todo = SopTodo(
        org_id=org,
        site_id=site,
        instance_id=instance.id,
        template_name=template_name,
        step_name=step_name,
        assignee_id=assignee,
        delegated_from_id=delegated_from,
        status=status,
        due_at=due_at,
        escalation_level=escalation,
        biz_object_type=biz_type,
        biz_object_id=uuid.uuid4(),
        biz_object_name=biz_name,
        deleted_at=FIXED_NOW if deleted else None,
    )
    session.add(todo)
    session.commit()
    return todo


def headers(
    staff: uuid.UUID = STAFF_ME,
    role: str = "member",
    site: uuid.UUID = SITE_A,
    org: uuid.UUID = ORG,
) -> dict[str, str]:
    return {
        "X-Staff-Id": str(staff),
        "X-Role": role,
        "X-Site-Id": str(site),
        "X-Org-Id": str(org),
    }
