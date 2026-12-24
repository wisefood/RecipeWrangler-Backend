"""Caller identity, authorization of writes, and field-level redaction.

RecipeWrangler is a ClusterIP service behind wisefood-api, which owns Keycloak,
validates the token and decides who may call what. This module reads the
identity wisefood-api established, attributes writes to it, refuses writes and
console reads to anyone who is not an editor, and hides the fields a member
should not see.

Where the identity comes from:

* ``RECIPEWRANGLER_ASSERTION_SECRET`` set: only from a valid signed
  ``X-WiseFood-Identity`` assertion (``api/assertion.py``). ``X-User-*`` headers
  are ignored. No assertion means anonymous: reads work, writes are refused.
* unset: from the plain ``X-User-*`` headers, as before. Those are spoofable by
  any pod that can reach this one, so the service logs a warning at startup.
  The authorization checks below still run; they are only as strong as the
  headers.

Two things are expert-only:

``creator``
    A Keycloak subject id identifies a person. Returning it to every caller
    leaks who authored a recipe to anyone who can list recipes, which is a
    privacy question rather than a product one.

inactive recipes
    A disabled recipe is one someone decided to withdraw. Members see the
    corpus as curated; experts and admins need to find withdrawn items to
    review or restore them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import logging

from fastapi import Depends, Header

from recipe_wrangler.api import assertion
from recipe_wrangler.api.exceptions import AuthenticationError, AuthorizationError

logger = logging.getLogger(__name__)

# Headers wisefood-api forwards once it has verified the token. Trusted only
# while no assertion secret is configured.
SUB_HEADER = "X-User-Sub"
ROLES_HEADER = "X-User-Roles"
USERNAME_HEADER = "X-User-Name"

# Roles allowed to see creator attribution and withdrawn recipes.
#
# These are Keycloak role names exactly as wisefood-api resolves them in
# `auth._extract_roles` — realm_access.roles merged with
# resource_access[client].roles, lowercased. Its recipewrangler routes are
# guarded with `auth("admin,expert")`, so those two are the vocabulary that
# actually exists; `agent` is included because wisefood-data-api uses it for
# machine callers and the same token would reach here.
#
# Deliberately not a new vocabulary: inventing one would mean two systems
# disagreeing about who an expert is.
PRIVILEGED_ROLES: frozenset[str] = frozenset({"admin", "expert", "agent"})

# Roles allowed to change the corpus: create, edit, withdraw, restore, import,
# and save a profile over a catalogue recipe. Exactly what wisefood-api's own
# guard on those routes is (`auth("admin,expert")`); `agent` reads, it does
# not write.
EDITOR_ROLES: frozenset[str] = frozenset({"admin", "expert"})

# The one role allowed to withdraw the whole corpus in one request.
ADMIN_ROLES: frozenset[str] = frozenset({"admin"})

# Fields stripped from responses for unprivileged callers.
REDACTED_FIELDS: tuple[str, ...] = ("creator",)


@dataclass(frozen=True)
class Caller:
    """Who is asking, as established upstream."""

    sub: str | None = None
    username: str | None = None
    roles: frozenset[str] = field(default_factory=frozenset)
    member: str | None = None
    #: Why a presented assertion was not trusted (logged, never shown in full).
    auth_error: str | None = None

    @property
    def is_privileged(self) -> bool:
        return bool(self.roles & PRIVILEGED_ROLES)

    @property
    def is_editor(self) -> bool:
        return bool(self.roles & EDITOR_ROLES)

    @property
    def is_admin(self) -> bool:
        return bool(self.roles & ADMIN_ROLES)

    @property
    def creator_id(self) -> str | None:
        """The value written to ``creator`` on a recipe this caller creates.

        The Keycloak subject, not the username: a username can be changed or
        reused, a subject cannot, and attribution has to survive that.
        """
        return self.sub


ANONYMOUS = Caller()


def _parse_roles(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(
        part.strip().lower() for part in str(raw).replace(",", " ").split() if part.strip()
    )


def build_caller(
    sub: str | None = None,
    roles: str | None = None,
    username: str | None = None,
) -> Caller:
    """Construct a Caller from raw header values.

    Kept separate from the FastAPI dependency below because that function's
    defaults are ``Header`` objects, not ``None`` — calling it outside dependency
    injection silently yields a Caller whose ``sub`` is a ``Header`` instance.
    The logic belongs somewhere it can be called and tested directly.

    Absent values mean an anonymous caller, which is a valid state: reads are
    open, and an unattributed write simply records no creator rather than being
    rejected. Rejecting here would duplicate an authorization decision that
    wisefood-api has already made.
    """
    return Caller(
        sub=(sub or "").strip() or None,
        username=(username or "").strip() or None,
        roles=_parse_roles(roles),
    )


def caller_from_assertion(header_value: str | None, secret: str) -> Caller:
    """The caller a signed assertion names; anonymous when absent or invalid.

    An invalid assertion is not an error on its own: anonymous is the least a
    caller can be, so reads keep working through a secret mismatch while every
    write is refused. The reason is kept so the refusal can say why.
    """
    if not isinstance(header_value, str) or not header_value:
        return ANONYMOUS
    try:
        identity = assertion.verify(header_value, secret)
    except assertion.AssertionInvalid as exc:
        logger.warning("identity assertion rejected: %s", exc.reason)
        return Caller(auth_error=exc.reason)
    return Caller(sub=identity.sub, roles=identity.roles, member=identity.member)


def get_caller(
    x_user_sub: str | None = Header(None, alias=SUB_HEADER),
    x_user_roles: str | None = Header(None, alias=ROLES_HEADER),
    x_user_name: str | None = Header(None, alias=USERNAME_HEADER),
    x_wisefood_identity: str | None = Header(None, alias=assertion.HEADER),
) -> Caller:
    """FastAPI dependency resolving the caller.

    With an assertion secret configured, only the signed assertion counts and
    the plain headers are ignored; without one, the plain headers are used.
    """
    secret = assertion.configured_secret()
    if secret:
        return caller_from_assertion(x_wisefood_identity, secret)
    return build_caller(sub=x_user_sub, roles=x_user_roles, username=x_user_name)


def as_caller(value: object) -> Caller:
    """``value`` when it is a Caller, else anonymous.

    For handlers that are also called directly (tests, the ingest pipeline):
    outside dependency injection an omitted ``caller`` is the ``Depends``
    marker, never a Caller, and must not be mistaken for one.
    """
    return value if isinstance(value, Caller) else ANONYMOUS


def _refuse(caller: Caller, detail: str) -> None:
    if caller.auth_error:
        raise AuthenticationError(
            detail="The identity assertion was not accepted.",
            extra={"title": "InvalidIdentityAssertion", "reason": caller.auth_error},
        )
    if not caller.sub and not caller.roles:
        raise AuthenticationError(detail=detail)
    raise AuthorizationError(detail=detail)


def require_editor(caller: Caller, detail: str = "This action needs an admin or expert.") -> Caller:
    """Refuse anyone but an admin or expert: 401 when anonymous, 403 otherwise."""
    caller = as_caller(caller)
    if not caller.is_editor:
        _refuse(caller, detail)
    return caller


def require_privileged(caller: Caller, detail: str = "This needs a console role.") -> Caller:
    """Refuse anyone without a console role (admin, expert, agent)."""
    caller = as_caller(caller)
    if not caller.is_privileged:
        _refuse(caller, detail)
    return caller


def require_admin(caller: Caller, detail: str = "This action needs an admin.") -> Caller:
    caller = as_caller(caller)
    if not caller.is_admin:
        _refuse(caller, detail)
    return caller


def get_editor(caller: Caller = Depends(get_caller)) -> Caller:
    """Dependency form of :func:`require_editor`."""
    return require_editor(caller)


def identity_mode() -> str:
    """``assertion`` or ``headers``: where callers' identity is read from."""
    return "assertion" if assertion.configured_secret() else "headers"


def log_identity_mode() -> None:
    """Say at startup how far caller identity can be trusted."""
    if identity_mode() == "assertion":
        logger.info("caller identity: signed %s assertions only", assertion.HEADER)
        return
    logger.warning(
        "caller identity: %s is not set, so roles are read from the plain X-User-* "
        "headers, which any pod that can reach this service can set. Set it (shared "
        "with wisefood-api) to accept only signed %s assertions.",
        assertion.SECRET_ENV,
        assertion.HEADER,
    )


def redact(payload: Any, caller: Caller) -> Any:
    """Strip expert-only fields from a response for unprivileged callers.

    Walks lists and dicts so it can be applied once to a whole search envelope
    rather than at every construction site — a field is missed by forgetting,
    and forgetting is what leaks it.
    """
    if caller.is_privileged:
        return payload
    if isinstance(payload, list):
        return [redact(item, caller) for item in payload]
    if isinstance(payload, dict):
        return {
            key: redact(value, caller)
            for key, value in payload.items()
            if key not in REDACTED_FIELDS
        }
    return payload


def status_filter(caller: Caller, *, include_inactive: bool = False) -> list[dict[str, Any]]:
    """Elasticsearch filter restricting a caller to what they may see.

    Unprivileged callers never see withdrawn recipes, whatever they ask for —
    ``include_inactive`` is a privileged capability, not a query parameter.
    """
    if caller.is_privileged and include_inactive:
        return []
    return [
        {"bool": {"must_not": [{"terms": {"status": ["disabled", "deleted", "archived"]}}]}}
    ]


def visible_to(document: dict[str, Any], caller: Caller) -> bool:
    """Whether a single fetched document may be returned to this caller."""
    if caller.is_privileged:
        return True
    return str(document.get("status") or "active") == "active"
