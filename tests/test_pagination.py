"""Pagination must be deterministic: ``ORDER BY due_at, id``. / AC1 support."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import FIXED_NOW, headers, make_todo


def test_pages_partition_the_result_without_gaps_or_repeats(client: TestClient, session, instance) -> None:
    for _ in range(23):
        make_todo(session, instance, due_at=FIXED_NOW)

    collected: list[str] = []
    for page in range(1, 6):
        body = client.get(
            "/api/sop/tasks/my", params={"page": page, "page_size": 5}, headers=headers()
        ).json()
        collected.extend(item["id"] for item in body["items"])

    assert len(collected) == 23
    assert len(set(collected)) == 23


def test_equal_due_at_rows_are_ordered_by_id(client: TestClient, session, instance) -> None:
    rows = [make_todo(session, instance, due_at=FIXED_NOW) for _ in range(9)]
    expected = [str(row.id) for row in sorted(rows, key=lambda row: str(row.id))]

    first = client.get("/api/sop/tasks/my", params={"page_size": 4}, headers=headers()).json()
    second = client.get(
        "/api/sop/tasks/my", params={"page_size": 4, "page": 2}, headers=headers()
    ).json()
    third = client.get(
        "/api/sop/tasks/my", params={"page_size": 4, "page": 3}, headers=headers()
    ).json()

    actual = [item["id"] for item in first["items"] + second["items"] + third["items"]]
    assert actual == expected


def test_has_more_and_total_pages_are_reported(client: TestClient, session, instance) -> None:
    for _ in range(7):
        make_todo(session, instance)

    body = client.get("/api/sop/tasks/my", params={"page_size": 3}, headers=headers()).json()

    assert body["total"] == 7
    assert body["total_pages"] == 3
    assert body["has_more"] is True

    last = client.get(
        "/api/sop/tasks/my", params={"page_size": 3, "page": 3}, headers=headers()
    ).json()
    assert last["has_more"] is False
    assert len(last["items"]) == 1


def test_empty_result_is_a_valid_page(client: TestClient) -> None:
    body = client.get("/api/sop/tasks/my", headers=headers()).json()

    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0
    assert body["groups"] == []
