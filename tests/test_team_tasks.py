"""AC3 — supervisor sees their own site; only the group role crosses sites."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from tests.conftest import (
    FIXED_NOW,
    ORG_OTHER,
    SITE_A,
    SITE_B,
    STAFF_BOSS,
    STAFF_ME,
    STAFF_OTHER,
    STAFF_SITE_B,
    headers,
    make_todo,
)


def test_supervisor_sees_every_task_of_their_site_only(client: TestClient, session, instance) -> None:
    make_todo(session, instance, assignee=STAFF_ME, site=SITE_A, biz_name="A1")
    make_todo(
        session, instance, assignee=STAFF_OTHER, site=SITE_A, biz_name="A2",
        due_at=FIXED_NOW + timedelta(days=1),
    )
    make_todo(session, instance, assignee=STAFF_SITE_B, site=SITE_B, biz_name="B1")

    body = client.get(
        "/api/sop/tasks/team", headers=headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A)
    ).json()

    assert body["scope"] == "site"
    assert body["total"] == 2
    assert {item["biz_object"]["name"] for item in body["items"]} == {"A1", "A2"}


def test_supervisor_cannot_read_another_site(client: TestClient, session, instance) -> None:
    make_todo(session, instance, site=SITE_B, assignee=STAFF_SITE_B)

    response = client.get(
        "/api/sop/tasks/team",
        params={"site_id": str(SITE_B)},
        headers=headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A),
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CROSS_SITE_FORBIDDEN"


def test_supervisor_may_pass_their_own_site_explicitly(client: TestClient, session, instance) -> None:
    make_todo(session, instance, site=SITE_A)

    response = client.get(
        "/api/sop/tasks/team",
        params={"site_id": str(SITE_A)},
        headers=headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A),
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1


def test_group_role_sees_all_sites_in_the_tenant(client: TestClient, session, instance) -> None:
    make_todo(session, instance, site=SITE_A)
    make_todo(session, instance, site=SITE_B, assignee=STAFF_SITE_B)

    body = client.get(
        "/api/sop/tasks/team", headers=headers(staff=STAFF_BOSS, role="group", site=SITE_A)
    ).json()

    assert body["scope"] == "org"
    assert body["total"] == 2


def test_group_can_narrow_to_one_site(client: TestClient, session, instance) -> None:
    make_todo(session, instance, site=SITE_A)
    make_todo(session, instance, site=SITE_B, assignee=STAFF_SITE_B)

    body = client.get(
        "/api/sop/tasks/team",
        params={"site_id": str(SITE_B)},
        headers=headers(staff=STAFF_BOSS, role="group", site=SITE_A),
    ).json()

    assert body["total"] == 1
    assert body["site_id"] == str(SITE_B)


def test_group_role_stays_inside_its_tenant(client: TestClient, session, instance) -> None:
    make_todo(session, instance, site=SITE_A)
    make_todo(session, instance, site=SITE_B, org=ORG_OTHER)

    body = client.get(
        "/api/sop/tasks/team", headers=headers(staff=STAFF_BOSS, role="group", site=SITE_A)
    ).json()

    assert body["total"] == 1


def test_member_cannot_open_the_team_view(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/team", headers=headers(role="member"))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "SUPERVISOR_REQUIRED"


def test_unknown_role_is_refused(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/team", headers=headers(role="admin"))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "UNKNOWN_ROLE"


def test_team_filters_by_assignee_template_and_overdue(client: TestClient, session, instance) -> None:
    late = FIXED_NOW - timedelta(days=2)
    make_todo(session, instance, assignee=STAFF_OTHER, due_at=late, template_name="招商跟进 SOP")
    make_todo(session, instance, assignee=STAFF_ME, template_name="续约 SOP")
    make_todo(session, instance, assignee=STAFF_ME, status="done", due_at=late)

    boss = headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A)
    overdue = client.get(
        "/api/sop/tasks/team", params={"overdue": "true"}, headers=boss
    ).json()
    assert overdue["total"] == 1
    assert overdue["items"][0]["overdue"] is True

    not_overdue = client.get(
        "/api/sop/tasks/team", params={"overdue": "false"}, headers=boss
    ).json()
    # The default team list is open work only, so the finished task is not here.
    assert not_overdue["total"] == 1

    finished = client.get(
        "/api/sop/tasks/team", params={"status": "done"}, headers=boss
    ).json()
    assert finished["total"] == 1
    assert finished["items"][0]["overdue"] is False

    by_assignee = client.get(
        "/api/sop/tasks/team", params={"assignee": str(STAFF_ME)}, headers=boss
    ).json()
    assert by_assignee["total"] == 1
    assert by_assignee["items"][0]["template"]["name"] == "续约 SOP"

    by_template = client.get(
        "/api/sop/tasks/team", params={"template": "续约 SOP"}, headers=boss
    ).json()
    assert by_template["total"] == 1
    assert by_template["items"][0]["template"]["name"] == "续约 SOP"


def test_team_list_is_paginated_and_stable(client: TestClient, session, instance) -> None:
    for _ in range(6):
        make_todo(session, instance, due_at=FIXED_NOW)

    boss = headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A)
    page1 = client.get("/api/sop/tasks/team", params={"page_size": 4}, headers=boss).json()
    page2 = client.get("/api/sop/tasks/team", params={"page_size": 4, "page": 2}, headers=boss).json()

    ids = [item["id"] for item in page1["items"] + page2["items"]]
    assert len(ids) == 6
    assert len(set(ids)) == 6
    assert page1["total_pages"] == 2


def test_team_counts_follow_the_same_scope(client: TestClient, session, instance) -> None:
    make_todo(session, instance, due_at=FIXED_NOW - timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=1))
    make_todo(session, instance, due_at=FIXED_NOW + timedelta(hours=1), site=SITE_B)

    body = client.get(
        "/api/sop/tasks/team/counts",
        headers=headers(staff=STAFF_BOSS, role="supervisor", site=SITE_A),
    ).json()

    assert body == {"due_today": 2, "overdue": 1, "open": 2}
