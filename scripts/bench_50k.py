"""50,000-todo benchmark for the three query endpoints (AC4).

The script builds the schema with the real Alembic migration, loads 50,000
fictional todos through ``COPY``, runs ``ANALYZE``, then measures the HTTP
endpoints through the ASGI app (the same code path production uses).

    . ./scripts/env.sh
    python -m scripts.bench_50k --rows 50000 --samples 40

Exit code is non-zero when any scenario's P95 reaches the 200 ms budget.
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import statistics
import time
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from sop.config import Settings
from sop.main import create_app

ROOT = Path(__file__).resolve().parent.parent
ORG = uuid.UUID("00000000-0000-0000-0000-0000000a0001")
SITES = [uuid.UUID(f"00000000-0000-0000-0000-0000000b{i:04d}") for i in range(1, 6)]
STAFF = [uuid.UUID(f"00000000-0000-0000-0000-0000000c{i:04d}") for i in range(1, 61)]
BOSS = STAFF[0]
TEMPLATES = [f"业务 SOP-{i:02d}" for i in range(1, 13)]
BIZ_TYPES = ["lead", "contract", "invoice", "ticket"]
STATUSES = ["pending", "in_progress", "pending", "in_progress", "pending", "in_progress", "pending", "in_progress", "done", "cancelled"]


def reset_schema(engine: Engine, dsn: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    os.environ["DATABASE_URL"] = dsn
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")


def load_rows(engine: Engine, rows: int) -> float:
    """Insert ``rows`` todos with ``COPY ... FROM STDIN (FORMAT csv)``."""

    started = time.perf_counter()
    # Fixture setup, not a measured path: drop the secondary indexes, COPY, and
    # rebuild them — the same order a real data migration would use.
    with engine.begin() as conn:
        index_defs = [
            (name, definition)
            for name, definition in conn.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE tablename = 'sop_todo' AND indexname LIKE 'ix!_%' ESCAPE '!'"
                )
            ).all()
        ]
        for name, _ in index_defs:
            conn.execute(text(f"DROP INDEX {name}"))
    now = datetime.now(tz=UTC).replace(microsecond=0)
    template_ids = [uuid.UUID(int=10_000 + i) for i in range(len(TEMPLATES))]
    instance_ids = [uuid.UUID(int=20_000 + i) for i in range(200)]

    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute("SET synchronous_commit = off")
            _copy_rows(
                cur,
                "COPY sop_template (id, org_id, site_id, name, created_at, updated_at) FROM STDIN "
                "WITH (FORMAT csv)",
                [(template_id, ORG, SITES[0], name, now, now) for template_id, name in zip(template_ids, TEMPLATES, strict=True)],
            )
            _copy_rows(
                cur,
                "COPY sop_instance (id, org_id, site_id, template_id, created_at, updated_at) "
                "FROM STDIN WITH (FORMAT csv)",
                [
                    (instance_id, ORG, SITES[index % len(SITES)], template_ids[index % len(template_ids)], now, now)
                    for index, instance_id in enumerate(instance_ids)
                ],
            )

            def todo_rows() -> Any:
                for i in range(rows):
                    delegated_from = None
                    if i % 12 == 0:  # ~8% delegated
                        delegated_from = STAFF[(i + 7) % len(STAFF)]
                    yield (
                        uuid.UUID(int=100_000 + i),
                        ORG,
                        SITES[i % len(SITES)],
                        now,
                        now,
                        None,
                        instance_ids[i % len(instance_ids)],
                        TEMPLATES[i % len(TEMPLATES)],
                        f"步骤{i % 7 + 1}",
                        STAFF[i % len(STAFF)],
                        delegated_from,
                        STATUSES[i % len(STATUSES)],
                        now + timedelta(minutes=(i * 37) % (150 * 24 * 60) - 60 * 24 * 60),
                        i % 6,
                        BIZ_TYPES[i % len(BIZ_TYPES)],
                        uuid.UUID(int=900_000 + i),
                        f"虚构业务对象 {i:06d}",
                    )

            _copy_rows(
                cur,
                "COPY sop_todo (id, org_id, site_id, created_at, updated_at, deleted_at, "
                "instance_id, template_name, step_name, assignee_id, delegated_from_id, status, "
                "due_at, escalation_level, biz_object_type, biz_object_id, biz_object_name) "
                "FROM STDIN WITH (FORMAT csv)",
                todo_rows(),
            )
        raw.commit()
    finally:
        raw.close()
    with engine.begin() as conn:
        for _, definition in index_defs:
            conn.execute(text(definition))
        conn.execute(text("ANALYZE sop_todo"))
    return time.perf_counter() - started


def _copy_rows(cursor: Any, statement: str, rows: Iterable[tuple[Any, ...]]) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    with cursor.copy(statement) as copy:
        copy.write(buffer.getvalue())


def _day_start() -> datetime:
    local = datetime.now(tz=ZoneInfo("Asia/Shanghai"))
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    index = max(0, min(len(ordered) - 1, round(fraction * len(ordered)) - 1))
    return ordered[index]


def measure(client: TestClient, headers: dict[str, str], path: str, params: dict[str, Any], samples: int) -> list[float]:
    for _ in range(5):  # warm-up: planner, page cache, connection pool
        assert client.get(path, params=params, headers=headers).status_code == 200
    timings: list[float] = []
    for _ in range(samples):
        started = time.perf_counter()
        response = client.get(path, params=params, headers=headers)
        timings.append((time.perf_counter() - started) * 1000)
        assert response.status_code == 200, response.text
    return timings


def explain(engine: Engine, sql: str, params: dict[str, Any]) -> str:
    with engine.connect() as conn:
        rows = conn.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + sql), params).all()
    return "\n".join(row[0] for row in rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--dsn", default=os.environ.get("PIC_TEST_DSN") or os.environ.get("DATABASE_URL"))
    args = parser.parse_args()
    if not args.dsn:
        raise SystemExit("set PIC_TEST_DSN or pass --dsn")

    engine = create_engine(args.dsn, future=True)
    reset_schema(engine, args.dsn)
    load_seconds = load_rows(engine, args.rows)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = create_app(
        factory,
        settings=Settings(
            database_url=args.dsn,
            timezone=ZoneInfo("Asia/Shanghai"),
            allow_unsigned_identity=True,
        ),
    )

    member = {"X-Staff-Id": str(STAFF[3]), "X-Role": "member", "X-Site-Id": str(SITES[0]), "X-Org-Id": str(ORG)}
    # Degenerate case: a member with no tasks at all forces the planner to walk
    # the ordered org index to the end before it can answer "empty page".
    idle_member = {
        "X-Staff-Id": "00000000-0000-0000-0000-00000000dead",
        "X-Role": "member",
        "X-Site-Id": str(SITES[0]),
        "X-Org-Id": str(ORG),
    }
    supervisor = {"X-Staff-Id": str(BOSS), "X-Role": "supervisor", "X-Site-Id": str(SITES[0]), "X-Org-Id": str(ORG)}
    group = {"X-Staff-Id": str(BOSS), "X-Role": "group", "X-Site-Id": str(SITES[0]), "X-Org-Id": str(ORG)}

    scenarios: list[tuple[str, dict[str, str], str, dict[str, Any]]] = [
        ("GET /my (default: open, group_by=due)", member, "/api/sop/tasks/my", {}),
        ("GET /my?due=today", member, "/api/sop/tasks/my", {"due": "today"}),
        ("GET /my?due=week&group_by=due", member, "/api/sop/tasks/my", {"due": "week"}),
        ("GET /my?group_by=object", member, "/api/sop/tasks/my", {"group_by": "object"}),
        ("GET /my (member with no tasks)", idle_member, "/api/sop/tasks/my", {}),
        ("GET /my/counts", member, "/api/sop/tasks/my/counts", {}),
        ("GET /team (supervisor, own site)", supervisor, "/api/sop/tasks/team", {}),
        ("GET /team?overdue=true&assignee=…", supervisor, "/api/sop/tasks/team", {"overdue": "true", "assignee": str(STAFF[7])}),
        ("GET /team (group, whole tenant)", group, "/api/sop/tasks/team", {}),
        ("GET /team/counts (supervisor)", supervisor, "/api/sop/tasks/team/counts", {}),
    ]

    results: list[tuple[str, float, float, float]] = []
    with TestClient(app) as client:
        for label, headers, path, params in scenarios:
            timings = measure(client, headers, path, params, args.samples)
            results.append(
                (
                    label,
                    statistics.median(timings),
                    percentile(timings, 0.95),
                    max(timings),
                )
            )

    worst = max(p95 for _, _, p95, _ in results)
    plans = {
        "my (default)": explain(
            engine,
            "SELECT id FROM sop_todo WHERE org_id = :org AND deleted_at IS NULL "
            "AND (assignee_id = :staff OR delegated_from_id = :staff) "
            "AND status IN ('pending', 'in_progress') ORDER BY due_at, id LIMIT 20 OFFSET 0",
            {"org": ORG, "staff": STAFF[3]},
        ),
        "my?due=today": explain(
            engine,
            "SELECT id FROM sop_todo WHERE org_id = :org AND deleted_at IS NULL "
            "AND (assignee_id = :staff OR delegated_from_id = :staff) "
            "AND status IN ('pending', 'in_progress') AND due_at >= :start AND due_at < :end "
            "ORDER BY due_at, id LIMIT 20 OFFSET 0",
            {
                "org": ORG,
                "staff": STAFF[3],
                "start": _day_start(),
                "end": _day_start() + timedelta(days=1),
            },
        ),
        "team (supervisor site)": explain(
            engine,
            "SELECT id FROM sop_todo WHERE org_id = :org AND deleted_at IS NULL "
            "AND site_id = :site AND status IN ('pending', 'in_progress') "
            "ORDER BY due_at, id LIMIT 20 OFFSET 0",
            {"org": ORG, "site": SITES[0]},
        ),
    }

    version = engine.connect().execute(text("SELECT version()")).scalar_one()
    lines = [
        "S3-SOP-016 · 5 万条待办基准（AC4：P95 < 200 ms）",
        "",
        f"database : {version}",
        f"rows     : sop_todo {args.rows:,} / 5 sites / 60 staff / 12 templates",
        f"load     : {load_seconds:.1f}s (COPY + ANALYZE)",
        f"samples  : {args.samples} requests per scenario after 5 warm-ups",
        "fixture  : ids are derived from a counter (uuid.UUID(int=100000+i)), so a repeated run",
        "           reproduces the same rows, the same ORDER BY due_at, id sequence and the same counts",
        "",
        f"{'scenario':44s} {'P50 (ms)':>9s} {'P95 (ms)':>9s} {'max (ms)':>9s}",
        "-" * 76,
    ]
    for label, p50, p95, maximum in results:
        lines.append(f"{label:44s} {p50:9.1f} {p95:9.1f} {maximum:9.1f}")
    lines += [
        "-" * 76,
        f"{'worst P95':44s} {'':9s} {worst:9.1f}",
        "",
        "EXPLAIN (ANALYZE, BUFFERS)",
        "",
    ]
    for label, plan in plans.items():
        lines += [f"--- {label} ---", plan, ""]

    out = ROOT / "docs" / "benchmark.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"\nworst P95 = {worst:.1f} ms (budget 200 ms) -> {out}")
    return 0 if worst < 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
