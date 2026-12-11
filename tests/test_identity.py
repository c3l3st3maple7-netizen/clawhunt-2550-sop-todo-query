"""The service must not trust bare identity headers (privilege-escalation guard)."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from sop.config import Settings
from sop.errors import ApiError
from sop.identity import Principal
from sop.main import create_app
from sop.security import sign
from tests.conftest import FIXED_NOW, ORG, SITE_A, STAFF_BOSS, STAFF_ME

SECRET = "poc_gateway_secret_for_tests"
TS = int(FIXED_NOW.timestamp())


def _app(engine, *, secret: str | None, allow_unsigned: bool = False):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(
        database_url="unused",
        timezone=ZoneInfo("Asia/Shanghai"),
        gateway_secret=secret,
        allow_unsigned_identity=allow_unsigned,
    )
    return create_app(factory, settings=settings, clock=lambda: FIXED_NOW)


def _principal(role: str = "member", staff=STAFF_ME) -> Principal:
    return Principal(org_id=ORG, staff_id=staff, site_id=SITE_A, role=role)  # type: ignore[arg-type]


def _headers(principal: Principal, timestamp: int = TS, signature: str | None = None) -> dict[str, str]:
    return {
        "X-Org-Id": str(principal.org_id),
        "X-Staff-Id": str(principal.staff_id),
        "X-Site-Id": str(principal.site_id),
        "X-Role": principal.role,
        "X-Identity-Timestamp": str(timestamp),
        "X-Identity-Signature": signature or sign(SECRET, principal, timestamp),
    }


def test_signed_identity_is_accepted(engine) -> None:
    with TestClient(_app(engine, secret=SECRET)) as client:
        response = client.get("/api/sop/tasks/my", headers=_headers(_principal()))

    assert response.status_code == 200


def test_role_tampering_breaks_the_signature(engine) -> None:
    signed_for_member = _headers(_principal("member"))
    forged = {**signed_for_member, "X-Role": "group"}

    with TestClient(_app(engine, secret=SECRET)) as client:
        response = client.get("/api/sop/tasks/team", headers=forged)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "IDENTITY_SIGNATURE_INVALID"


def test_unsigned_request_is_refused_when_a_secret_is_configured(engine) -> None:
    headers = _headers(_principal())
    headers.pop("X-Identity-Signature")

    with TestClient(_app(engine, secret=SECRET)) as client:
        response = client.get("/api/sop/tasks/my", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "IDENTITY_SIGNATURE_REQUIRED"


def test_stale_signature_is_refused(engine) -> None:
    old = TS - 3600

    with TestClient(_app(engine, secret=SECRET)) as client:
        response = client.get("/api/sop/tasks/my", headers=_headers(_principal(), timestamp=old))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "IDENTITY_SIGNATURE_EXPIRED"


def test_expiring_signature_accepts_clock_skew_at_the_boundary() -> None:
    from sop.security import verify_identity

    principal = _principal()
    verify_identity(
        principal,
        signature=sign(SECRET, principal, TS - 299),
        timestamp=TS - 299,
        secret=SECRET,
        now_epoch=TS,
    )


def test_app_refuses_to_start_without_a_secret_or_dev_flag(engine) -> None:
    with pytest.raises(RuntimeError, match="SOP_GATEWAY_SECRET"):
        _app(engine, secret=None)

    with TestClient(_app(engine, secret=None, allow_unsigned=True)) as client:
        assert client.get("/api/sop/tasks/my", headers=_headers(_principal())).status_code == 200


def test_signature_is_bound_to_every_identity_field() -> None:
    from sop.security import verify_identity

    principal = _principal()
    other_site = Principal(org_id=ORG, staff_id=STAFF_BOSS, site_id=SITE_A, role="supervisor")
    signature = sign(SECRET, principal, TS)

    with pytest.raises(ApiError):
        verify_identity(other_site, signature=signature, timestamp=TS, secret=SECRET, now_epoch=TS)
