"""The migration is the schema: it builds the indexes the benchmark relies on."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_INDEXES = {
    "ix_sop_todo_my_open_due": ("assignee_id", "deleted_at IS NULL", "pending"),
    "ix_sop_todo_my_due": ("assignee_id", "deleted_at IS NULL"),
    "ix_sop_todo_delegated_open_due": ("delegated_from_id", "deleted_at IS NULL", "pending"),
    "ix_sop_todo_delegated_due": ("delegated_from_id", "deleted_at IS NULL"),
    "ix_sop_todo_site_due": ("site_id", "deleted_at IS NULL"),
    "ix_sop_todo_site_assignee_due": ("assignee_id", "deleted_at IS NULL"),
    "ix_sop_todo_site_template_due": ("template_name", "deleted_at IS NULL"),
    "ix_sop_todo_org_due": ("org_id", "deleted_at IS NULL"),
    "ix_sop_todo_biz_object": ("biz_object_type", "deleted_at IS NULL"),
}


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def test_migration_is_at_head(engine: Engine) -> None:
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
    assert version == "0001_sop_tasks"
    assert {"sop_template", "sop_instance", "sop_todo"} <= tables


def test_partial_indexes_exist_with_their_predicates(engine: Engine) -> None:
    with engine.connect() as conn:
        rows: dict[str, str] = dict(
            conn.execute(
                text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'sop_todo'")
            ).all()
        )

    for name, fragments in EXPECTED_INDEXES.items():
        assert name in rows, f"{name} was not created by the migration"
        definition = rows[name]
        for fragment in fragments:
            assert fragment in definition, f"{name} is missing {fragment!r} in: {definition}"


def test_query_predicates_have_a_matching_index(engine: Engine) -> None:
    """Every column the API filters on is covered by a composite index prefix."""

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'sop_todo'")
        ).all()
    definitions: dict[str, str] = dict(rows)

    assert "(assignee_id, due_at, id)" in definitions["ix_sop_todo_my_open_due"]
    assert "(site_id, due_at, id)" in definitions["ix_sop_todo_site_due"]
    assert "(org_id, due_at, id)" in definitions["ix_sop_todo_org_due"]


def test_migration_round_trip(engine: Engine) -> None:
    cfg = _config()
    os.environ["DATABASE_URL"] = engine.url.render_as_string(hide_password=False)

    command.downgrade(cfg, "base")
    with engine.connect() as conn:
        remaining = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
    assert "sop_todo" not in remaining

    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        restored = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert {"sop_template", "sop_instance", "sop_todo"} <= restored
    assert version == "0001_sop_tasks"
