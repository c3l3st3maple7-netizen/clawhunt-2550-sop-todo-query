"""AC1 (grouping) and AC2 (member scope) — the personal list."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from tests.conftest import (
    FIXED_NOW,
    ORG_OTHER,
    STAFF_BOSS,
    STAFF_ME,
    STAFF_OTHER,
    headers,
    make_todo,
)


def test_group_by_due_puts_overdue_first_then_dates(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=2))

    body = client.get("/api/sop/tasks/my", params={"group_by": "due"}, headers=headers()).json()

    assert body["groups"] == [
        {"key": "overdue", "count": 1},
        {"key": "2026-12-11", "count": 1},
        {"key": "2026-12-13", "count": 1},
    ]
    assert body["items"][0]["overdue"] is True
    assert body["items"][1]["overdue"] is False


def test_group_by_object_counts_every_task_by_type(client: TestClient, session, instance) -> None:
    for _ in range(3):
        make_todo(session, instance, biz_type="lead")
    for _ in range(2):
        make_todo(session, instance, biz_type="contract")
    make_todo(session, instance, biz_type="invoice")

    body = client.get("/api/sop/tasks/my", params={"group_by": "object"}, headers=headers()).json()

    assert body["group_by"] == "object"
    assert body["groups"] == [
        {"key": "lead", "count": 3},
        {"key": "contract", "count": 2},
        {"key": "invoice", "count": 1},
    ]


def test_group_counts_cover_the_whole_result_not_the_page(client: TestClient, session, instance) -> None:
    for day in range(10):
        make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=day))
        make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=day), biz_type="contract")

    body = client.get(
        "/api/sop/tasks/my",
        params={"group_by": "due", "page": 1, "page_size": 3},
        headers=headers(),
    ).json()

    assert len(body["items"]) == 3
    assert body["total"] == 20
    assert sum(group["count"] for group in body["groups"]) == 20


def test_member_sees_only_own_and_delegated_tasks(client: TestClient, session, instance) -> None:
    make_todo(session, instance, assignee=STAFF_ME)
    make_todo(session, instance, assignee=STAFF_ME, delegated_from=STAFF_BOSS)
    make_todo(session, instance, assignee=STAFF_OTHER)

    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["total"] == 2
    assert {item["relation"] for item in body["items"]} == {"owner", "delegatee"}


def test_delegated_and_outgoing_flags_match_the_viewer(client: TestClient, session, instance) -> None:
    # Boss delegated to me: I see it as delegatee.
    make_todo(session, instance, assignee=STAFF_ME, delegated_from=STAFF_BOSS)
    # I delegated to someone else: it stays in my list, marked as delegated out.
    make_todo(session, instance, assignee=STAFF_OTHER, delegated_from=STAFF_ME)

    body = client.get("/api/sop/tasks/my", headers=headers()).json()
    by_relation = {item["relation"]: item for item in body["items"]}

    assert by_relation["delegatee"]["delegated"] is True
    assert by_relation["delegatee"]["delegated_out"] is False
    assert by_relation["delegator"]["delegated"] is False
    assert by_relation["delegator"]["delegated_out"] is True


def test_soft_deleted_tasks_disappear_from_list_and_groups(client: TestClient, session, instance) -> None:
    make_todo(session, instance)
    make_todo(session, instance, deleted=True)

    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["total"] == 1
    assert sum(group["count"] for group in body["groups"]) == 1


def test_other_tenant_is_invisible_even_with_the_same_staff_id(client: TestClient, session, instance) -> None:
    make_todo(session, instance)
    make_todo(session, instance, org=ORG_OTHER)

    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["total"] == 1


def test_default_status_returns_open_work_only(client: TestClient, session, instance) -> None:
    make_todo(session, instance, status="pending")
    make_todo(session, instance, status="in_progress")
    make_todo(session, instance, status="done")
    make_todo(session, instance, status="cancelled")

    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["total"] == 2
    assert {item["status"] for item in body["items"]} == {"pending", "in_progress"}


def test_status_filter_returns_finished_work(client: TestClient, session, instance) -> None:
    make_todo(session, instance, status="done", due_at=FIXED_NOW - timedelta(days=5))

    body = client.get("/api/sop/tasks/my", params={"status": "done"}, headers=headers()).json()

    assert body["total"] == 1
    # A finished task is never "overdue", even though its due date passed.
    assert body["items"][0]["overdue"] is False
    assert body["groups"] == [{"key": "2026-12-06", "count": 1}]


def test_due_today_uses_the_local_day_boundary(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=12))  # today 00:00 exactly
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=6))  # today 18:00
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=12))  # tomorrow 00:00
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=13))  # yesterday

    body = client.get("/api/sop/tasks/my", params={"due": "today"}, headers=headers()).json()

    assert body["total"] == 2
    assert {item["due_date"] for item in body["items"]} == {"2026-12-11"}


def test_due_overdue_excludes_finished_tasks(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(days=1))
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(days=1), status="done")
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=1))

    body = client.get("/api/sop/tasks/my", params={"due": "overdue"}, headers=headers()).json()

    assert body["total"] == 1
    assert body["items"][0]["overdue"] is True


def test_due_week_is_seven_days_from_today(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=13))  # yesterday: excluded
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=6))  # day 6: included
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(days=7))  # day 7: excluded

    body = client.get("/api/sop/tasks/my", params={"due": "week"}, headers=headers()).json()

    assert body["total"] == 1
    assert body["items"][0]["due_date"] == "2026-12-17"


def test_unknown_status_value_is_rejected(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/my", params={"status": "someday"}, headers=headers())

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_page_size_above_limit_is_rejected(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/my", params={"page_size": 101}, headers=headers())

    assert response.status_code == 422


def test_missing_identity_header_is_rejected(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/my")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
