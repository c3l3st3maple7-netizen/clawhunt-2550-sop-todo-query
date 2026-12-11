"""Gateway identity verification.

The service must never *trust* bare ``X-Role`` / ``X-Staff-Id`` headers: anything
that can reach the port could claim to be a group-level user. S2-IAM is not
delivered yet, so the stub is a shared-secret signature instead of a JWT:

* the gateway signs ``org|staff|site|role|timestamp`` with HMAC-SHA256 and sends
  the hex digest in ``X-Identity-Signature`` plus the Unix timestamp in
  ``X-Identity-Timestamp``;
* this service re-computes the digest, compares it in constant time, and rejects
  a timestamp older/newer than ``SOP_IDENTITY_MAX_SKEW`` seconds;
* without ``SOP_GATEWAY_SECRET`` the app refuses to start unless it is explicitly
  put in development mode (``SOP_ALLOW_UNSIGNED_IDENTITY=1``), so a production
  deployment cannot silently fall back to header trust.

When S2-IAM lands, replace :func:`verify_identity` with JWT/JWKS validation; the
endpoints and the data-scope rules stay unchanged.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sys
import time
import uuid

from sop.errors import ApiError
from sop.identity import Principal

DEFAULT_MAX_SKEW_SECONDS = 300


def canonical(principal: Principal, timestamp: int) -> str:
    return "|".join(
        [
            str(principal.org_id),
            str(principal.staff_id),
            str(principal.site_id),
            principal.role,
            str(timestamp),
        ]
    )


def sign(secret: str, principal: Principal, timestamp: int) -> str:
    return hmac.new(secret.encode(), canonical(principal, timestamp).encode(), hashlib.sha256).hexdigest()


def verify_identity(
    principal: Principal,
    *,
    signature: str | None,
    timestamp: int | None,
    secret: str,
    now_epoch: int,
    max_skew: int = DEFAULT_MAX_SKEW_SECONDS,
) -> None:
    if not signature or timestamp is None:
        raise ApiError(401, "IDENTITY_SIGNATURE_REQUIRED", "gateway identity signature is required")
    if abs(now_epoch - timestamp) > max_skew:
        raise ApiError(401, "IDENTITY_SIGNATURE_EXPIRED", "gateway identity signature is stale")
    expected = sign(secret, principal, timestamp)
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise ApiError(401, "IDENTITY_SIGNATURE_INVALID", "gateway identity signature does not match")


def dev_signature(principal: Principal, timestamp: int, secret: str) -> dict[str, str]:
    return {"X-Identity-Timestamp": str(timestamp), "X-Identity-Signature": sign(secret, principal, timestamp)}


def main(argv: list[str]) -> int:
    """``python -m sop.security ORG STAFF SITE ROLE`` prints the two headers."""

    if len(argv) != 5:
        print("usage: python -m sop.security ORG STAFF SITE ROLE", file=sys.stderr)
        return 2
    secret = os.environ.get("SOP_GATEWAY_SECRET")
    if not secret:
        print("SOP_GATEWAY_SECRET is not set", file=sys.stderr)
        return 2
    principal = Principal(
        org_id=uuid.UUID(argv[1]),
        staff_id=uuid.UUID(argv[2]),
        site_id=uuid.UUID(argv[3]),
        role=argv[4],  # type: ignore[arg-type]
    )
    timestamp = int(time.time())
    for name, value in dev_signature(principal, timestamp, secret).items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI convenience
    raise SystemExit(main(sys.argv))
