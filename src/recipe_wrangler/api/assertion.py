"""Signed identity assertions from wisefood-api.

RecipeWrangler used to believe ``X-User-Sub`` / ``X-User-Roles`` because only
the gateway was supposed to be able to reach it. Nothing enforced that: any pod
on the cluster could set ``X-User-Roles: admin``. With
``RECIPEWRANGLER_ASSERTION_SECRET`` set, the caller's identity comes only from
an assertion the gateway signed with that shared secret, and the plain headers
are ignored.

The contract (agreed with wisefood-api; it signs with the same code)::

    X-WiseFood-Identity: v1.<payload_b64>.<sig_hex>

    payload_b64 = base64url(compact sorted JSON, UTF-8), no padding, of
                  {"aud": "recipewrangler", "exp": <unix seconds>,
                   "member": "<member_id>" | null,
                   "roles": [<lowercased, sorted>], "sub": "<user sub>"}
    sig_hex     = hex(HMAC-SHA256(secret, "v1." + payload_b64))

Verification accepts ``v1`` only, compares the signature in constant time,
requires ``aud == "recipewrangler"`` and ``now - 30 s < exp <= now + 600 s``.

Stdlib only, so the gateway can copy :func:`sign` verbatim.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

HEADER = "X-WiseFood-Identity"
SECRET_ENV = "RECIPEWRANGLER_ASSERTION_SECRET"
VERSION = "v1"
AUDIENCE = "recipewrangler"
#: An assertion that expired this long ago still passes: clock skew between pods.
CLOCK_SKEW_SECONDS = 30
#: Refuse assertions that claim to stay valid for longer than this. The gateway
#: signs one per request; a long-lived one is a token somebody is keeping.
MAX_LIFETIME_SECONDS = 600
#: A header longer than this is not one the gateway wrote.
MAX_HEADER_LENGTH = 4096


class AssertionInvalid(ValueError):
    """The assertion is present but cannot be trusted. ``reason`` is safe to log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Identity:
    sub: str | None
    member: str | None
    roles: frozenset[str] = field(default_factory=frozenset)


def configured_secret() -> str | None:
    """The shared secret, or None when assertions are not in use."""
    value = (os.getenv(SECRET_ENV) or "").strip()
    return value or None


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _signature(secret: str, signed_part: str) -> str:
    return hmac.new(secret.encode("utf-8"), signed_part.encode("utf-8"), hashlib.sha256).hexdigest()


def sign(
    sub: str | None,
    roles: Iterable[str],
    secret: str,
    *,
    member: str | None = None,
    ttl_seconds: int = 120,
    now: float | None = None,
) -> str:
    """The header value for one request. The gateway's half of the contract."""
    issued = int(time.time() if now is None else now)
    payload = {
        "aud": AUDIENCE,
        "exp": issued + int(ttl_seconds),
        "member": member or None,
        "roles": sorted({str(r).strip().lower() for r in roles if str(r).strip()}),
        "sub": sub or None,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signed_part = f"{VERSION}.{body}"
    return f"{signed_part}.{_signature(secret, signed_part)}"


def verify(header_value: str, secret: str, *, now: float | None = None) -> Identity:
    """The identity in a valid assertion; raises :class:`AssertionInvalid` otherwise."""
    if not secret:
        raise AssertionInvalid("no_secret")
    value = (header_value or "").strip()
    if not value or len(value) > MAX_HEADER_LENGTH:
        raise AssertionInvalid("malformed")
    parts = value.split(".")
    if len(parts) != 3:
        raise AssertionInvalid("malformed")
    version, body, signature = parts
    if version != VERSION:
        raise AssertionInvalid("unsupported_version")
    expected = _signature(secret, f"{version}.{body}")
    # Signature first, before the payload is even decoded: nothing an
    # unauthenticated party wrote is parsed.
    if not hmac.compare_digest(expected.encode("ascii"), signature.strip().lower().encode("ascii", "replace")):
        raise AssertionInvalid("bad_signature")
    try:
        payload: Any = json.loads(_b64decode(body).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise AssertionInvalid("malformed") from None
    if not isinstance(payload, dict):
        raise AssertionInvalid("malformed")
    if payload.get("aud") != AUDIENCE:
        raise AssertionInvalid("wrong_audience")
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise AssertionInvalid("malformed")
    current = time.time() if now is None else now
    if exp <= current - CLOCK_SKEW_SECONDS:
        raise AssertionInvalid("expired")
    if exp > current + MAX_LIFETIME_SECONDS:
        raise AssertionInvalid("lifetime_too_long")
    roles = payload.get("roles") or []
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise AssertionInvalid("malformed")
    sub = payload.get("sub")
    member = payload.get("member")
    if sub is not None and not isinstance(sub, str):
        raise AssertionInvalid("malformed")
    if member is not None and not isinstance(member, str):
        raise AssertionInvalid("malformed")
    return Identity(
        sub=(sub or "").strip() or None,
        member=(member or "").strip() or None,
        roles=frozenset(r.strip().lower() for r in roles if r.strip()),
    )
