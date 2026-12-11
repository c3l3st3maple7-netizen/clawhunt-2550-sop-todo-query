"""Identity and data-scope resolution.

Real deployments get the principal from the S2-IAM gateway, which verifies the
session and injects the headers below. This service never trusts a client-typed
identity: if the headers are absent the request fails, and ``X-Site-Id`` /
``X-Org-Id`` are treated as the caller's *own* site and tenant, never as a
lookup key chosen by the caller.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Header

from sop.errors import ApiError

Role = Literal["member", "supervisor", "group"]

ROLE_SCOPE: dict[str, str] = {"member": "self", "supervisor": "site", "group": "org"}


@dataclass(frozen=True)
class Principal:
    org_id: uuid.UUID
    staff_id: uuid.UUID
    site_id: uuid.UUID
    role: Role

    @property
    def scope(self) -> str:
        return ROLE_SCOPE[self.role]


def principal_from_headers(
    x_org_id: Annotated[uuid.UUID, Header(alias="X-Org-Id")],
    x_staff_id: Annotated[uuid.UUID, Header(alias="X-Staff-Id")],
    x_site_id: Annotated[uuid.UUID, Header(alias="X-Site-Id")],
    x_role: Annotated[str, Header(alias="X-Role")] = "member",
) -> Principal:
    if x_role not in ROLE_SCOPE:
        raise ApiError(403, "UNKNOWN_ROLE", f"unknown role: {x_role!r}")
    role: Role = x_role  # type: ignore[assignment]
    return Principal(org_id=x_org_id, staff_id=x_staff_id, site_id=x_site_id, role=role)
