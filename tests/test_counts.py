"""Badge counts must agree with the list they summarise."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from tests.conftest import FIXED_NOW, ORG_OTHER, STAFF_BOSS, STAFF_ME, STAFF_OTHER, headers, make_todo


def test_counts_split_today_and_overdue(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=2))  # today, already late
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=2))  # today, still ahead
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=3))  # later this week
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(days=2))  # overdue, previous day

    body = client.get("/api/sop/tasks/my/counts", headers=headers()).json()

    assert body == {"due_today": 2, "overdue": 2, "open": 4}


def test_counts_include_delegated_and_exclude_finished_or_deleted(client: TestClient, session, instance) -> None:
    make_todo(session, instance, assignee=STAFF_ME, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(
        session, instance, assignee=STAFF_ME, delegated_from=STAFF_BOSS,
        due_at=FIXED_NOW + timedelta(hours=1),
    )
    make_todo(session, instance, assignee=STAFF_ME, status="done", due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, assignee=STAFF_ME, deleted=True, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, assignee=STAFF_OTHER, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, assignee=STAFF_ME, org=ORG_OTHER, due_at=FIXED_NOW + timedelta(hours=1))

    body = client.get("/api/sop/tasks/my/counts", headers=headers()).json()

    assert body == {"due_today": 2, "overdue": 0, "open": 2}


def test_counts_agree_with_the_list_totals(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=4))

    counts = client.get("/api/sop/tasks/my/counts", headers=headers()).json()
    everything = client.get("/api/sop/tasks/my", params={"page_size": 1}, headers=headers()).json()
    today = client.get("/api/sop/tasks/my", params={"due": "today", "page_size": 1}, headers=headers()).json()
    overdue = client.get(
        "/api/sop/tasks/my", params={"due": "overdue", "page_size": 1}, headers=headers()
    ).json()

    assert counts["open"] == everything["total"]
    assert counts["due_today"] == today["total"]
    assert counts["overdue"] == overdue["total"]
