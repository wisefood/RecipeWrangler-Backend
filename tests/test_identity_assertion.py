"""Signed identity assertions (RW-2).

Without ``RECIPEWRANGLER_ASSERTION_SECRET`` the service believes the plain
``X-User-Roles`` header, which any pod on the cluster can set: the audit
turned a 403 into a 200 with one header. With the secret set, identity comes
only from an ``X-WiseFood-Identity`` assertion the gateway signed, and these
tests pin the contract the gateway signs to.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from recipe_wrangler.api import assertion
from recipe_wrangler.api.exceptions import AuthenticationError, AuthorizationError
from recipe_wrangler.api.identity import (
    ANONYMOUS,
    Caller,
    caller_from_assertion,
    get_caller,
    identity_mode,
    require_admin,
    require_editor,
    require_privileged,
)

SECRET = "test-secret-not-a-real-one"
NOW = 1_800_000_000


def _payload(header: str) -> dict:
    body = header.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def _resign(payload: dict, secret: str = SECRET, version: str = "v1") -> str:
    body = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    ).rstrip(b"=").decode()
    signed = f"{version}.{body}"
    return f"{signed}.{hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()}"


class TestTheContract:
    def test_the_header_is_exactly_what_the_gateway_agreed_to_sign(self):
        header = assertion.sign("sub-1", ["Expert", "admin", "expert"], SECRET, member="m-1",
                                ttl_seconds=60, now=NOW)
        version, body, sig = header.split(".")
        assert version == "v1"
        assert "=" not in body
        assert _payload(header) == {
            "aud": "recipewrangler", "exp": NOW + 60, "member": "m-1",
            "roles": ["admin", "expert"], "sub": "sub-1",
        }
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
        assert raw == json.dumps(_payload(header), separators=(",", ":"), sort_keys=True)
        expected = hmac.new(SECRET.encode(), f"v1.{body}".encode(), hashlib.sha256).hexdigest()
        assert sig == expected

    def test_a_valid_assertion_names_the_caller(self):
        header = assertion.sign("sub-1", ["expert"], SECRET, member="m-1", now=NOW)
        identity = assertion.verify(header, SECRET, now=NOW + 5)
        assert identity.sub == "sub-1"
        assert identity.member == "m-1"
        assert identity.roles == {"expert"}

    def test_a_null_member_and_no_roles_are_valid(self):
        identity = assertion.verify(assertion.sign("sub-2", [], SECRET, now=NOW), SECRET, now=NOW)
        assert identity.member is None and identity.roles == frozenset()


class TestRefusals:
    def test_bad_signature(self):
        header = assertion.sign("sub-1", ["admin"], "another-secret", now=NOW)
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(header, SECRET, now=NOW)
        assert err.value.reason == "bad_signature"

    def test_expired(self):
        header = assertion.sign("sub-1", ["admin"], SECRET, ttl_seconds=60, now=NOW)
        # Within the 30 s skew allowance it still passes...
        assertion.verify(header, SECRET, now=NOW + 60 + 29)
        # ...past it, it does not.
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(header, SECRET, now=NOW + 60 + 30)
        assert err.value.reason == "expired"

    def test_wrong_audience(self):
        payload = _payload(assertion.sign("sub-1", ["admin"], SECRET, now=NOW))
        payload["aud"] = "foodchat"
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(_resign(payload), SECRET, now=NOW)
        assert err.value.reason == "wrong_audience"

    def test_tampered_payload(self):
        """Promoting yourself to admin breaks the signature."""
        header = assertion.sign("sub-1", ["member"], SECRET, now=NOW)
        version, _body, sig = header.split(".")
        payload = _payload(header)
        payload["roles"] = ["admin"]
        forged_body = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        ).rstrip(b"=").decode()
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(f"{version}.{forged_body}.{sig}", SECRET, now=NOW)
        assert err.value.reason == "bad_signature"

    def test_a_long_lived_assertion_is_refused(self):
        header = assertion.sign("sub-1", ["admin"], SECRET, ttl_seconds=3600, now=NOW)
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(header, SECRET, now=NOW)
        assert err.value.reason == "lifetime_too_long"

    def test_unknown_version(self):
        payload = _payload(assertion.sign("sub-1", ["admin"], SECRET, now=NOW))
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(_resign(payload, version="v2"), SECRET, now=NOW)
        assert err.value.reason == "unsupported_version"

    @pytest.mark.parametrize("value", ["", "v1", "v1.a", "v1.a.b.c", "x" * 5000])
    def test_malformed(self, value):
        with pytest.raises(assertion.AssertionInvalid):
            assertion.verify(value, SECRET, now=NOW)

    def test_a_correctly_signed_body_that_is_not_json(self):
        body = base64.urlsafe_b64encode(b"not json").rstrip(b"=").decode()
        sig = hmac.new(SECRET.encode(), f"v1.{body}".encode(), hashlib.sha256).hexdigest()
        with pytest.raises(assertion.AssertionInvalid) as err:
            assertion.verify(f"v1.{body}.{sig}", SECRET, now=NOW)
        assert err.value.reason == "malformed"

    def test_roles_must_be_strings(self):
        payload = _payload(assertion.sign("sub-1", [], SECRET, now=NOW))
        payload["roles"] = [{"admin": True}]
        with pytest.raises(assertion.AssertionInvalid):
            assertion.verify(_resign(payload), SECRET, now=NOW)


class TestWhereTheCallerComesFrom:
    def test_without_a_secret_the_plain_headers_are_used(self, monkeypatch):
        monkeypatch.delenv(assertion.SECRET_ENV, raising=False)
        assert identity_mode() == "headers"
        caller = get_caller(x_user_sub="s", x_user_roles="expert", x_user_name=None,
                            x_wisefood_identity=None)
        assert caller.is_editor

    def test_with_a_secret_the_plain_headers_are_ignored(self, monkeypatch):
        monkeypatch.setenv(assertion.SECRET_ENV, SECRET)
        assert identity_mode() == "assertion"
        caller = get_caller(x_user_sub="s", x_user_roles="admin", x_user_name="x",
                            x_wisefood_identity=None)
        assert caller == ANONYMOUS

    def test_with_a_secret_a_signed_assertion_names_the_caller(self, monkeypatch):
        monkeypatch.setenv(assertion.SECRET_ENV, SECRET)
        header = assertion.sign("sub-9", ["expert"], SECRET, member="m-9")
        caller = get_caller(x_user_sub="spoofed", x_user_roles="admin", x_user_name=None,
                            x_wisefood_identity=header)
        assert caller.sub == "sub-9" and caller.member == "m-9"
        assert caller.roles == {"expert"} and not caller.is_admin

    def test_an_invalid_assertion_is_anonymous_with_a_reason(self):
        caller = caller_from_assertion("v1.bogus.0000", SECRET)
        assert caller.sub is None and not caller.roles
        assert caller.auth_error == "bad_signature"


class TestRefusingWrites:
    def test_anonymous_gets_401(self):
        with pytest.raises(AuthenticationError):
            require_editor(ANONYMOUS)

    def test_a_member_gets_403(self):
        with pytest.raises(AuthorizationError):
            require_editor(Caller(sub="m", roles=frozenset({"member"})))

    def test_an_agent_reads_but_does_not_write(self):
        agent = Caller(sub="a", roles=frozenset({"agent"}))
        assert require_privileged(agent) is agent
        with pytest.raises(AuthorizationError):
            require_editor(agent)

    def test_an_expert_is_an_editor_but_not_an_admin(self):
        expert = Caller(sub="e", roles=frozenset({"expert"}))
        assert require_editor(expert) is expert
        with pytest.raises(AuthorizationError):
            require_admin(expert)

    def test_a_rejected_assertion_says_so(self):
        with pytest.raises(AuthenticationError) as err:
            require_editor(Caller(auth_error="expired"))
        assert err.value.extra["reason"] == "expired"

    def test_the_depends_marker_is_not_a_caller(self):
        """Handlers called directly get the Depends marker for `caller`."""
        from fastapi import Depends

        with pytest.raises(AuthenticationError):
            require_editor(Depends(lambda: None))
