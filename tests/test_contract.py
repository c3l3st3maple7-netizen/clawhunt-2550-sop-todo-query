"""HTTP contract: paths, envelope, field names, clock/time-zone handling."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import headers, make_todo


def test_health(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_openapi_exposes_the_three_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    for path in ("/api/sop/tasks/my", "/api/sop/tasks/my/counts", "/api/sop/tasks/team"):
        assert path in paths


def test_item_carries_the_fields_the_workbench_renders(client: TestClient, session, instance) -> None:
    make_todo(session, instance, escalation=2)

    item = client.get("/api/sop/tasks/my", headers=headers()).json()["items"][0]

    assert item["instance_id"] == str(instance.id)
    assert item["template"] == {"name": "招商跟进 SOP", "step": "初次联系"}
    assert item["biz_object"]["type"] == "lead"
    assert item["biz_object"]["name"] == "虚构客户 A"
    assert item["escalation_level"] == 2
    assert item["delegated"] is False
    assert set(item) >= {"id", "status", "due_at", "due_date", "overdue", "relation"}


def test_as_of_is_rendered_in_the_business_time_zone(client: TestClient) -> None:
    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["as_of"] == "2026-12-11T12:00:00+08:00"


def test_error_envelope_is_uniform(client: TestClient) -> None:
    response = client.get("/api/sop/tasks/team", headers=headers(role="member"))
    payload = response.json()

    assert list(payload) == ["error"]
    assert payload["error"]["code"] == "SUPERVISOR_REQUIRED"
    assert payload["error"]["message"]
