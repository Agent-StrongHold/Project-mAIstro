"""Task admission scope HTTP contract coverage (#234).

The fail-closed guards (#1057) get their own tests: every malformed or
hostile delegation envelope must be refused by the *verification* side, not
merely unsigned by the signing side, because a malicious client crafts
envelopes directly rather than going through `sign_delegation_context`.
"""

import base64
import hashlib
import hmac
import inspect
import json
from dataclasses import FrozenInstanceError

import pytest

from maistro.tasks.http_contract import (
    _DELEGATION_CLOCK_SKEW_SECONDS,
    _DELEGATION_DOMAIN,
    DELEGATION_HEADER,
    DelegationContext,
    _decode_delegation_payload,
    _encode_delegation_payload,
    sign_delegation_context,
    sign_workspace_scope,
    verify_delegation_context,
    verify_workspace_scope_signature,
)


def _forged_token(payload: dict[str, object], key: str = "bridge-key") -> str:
    """Build an envelope the way a hostile client would: encode any claims,
    sign with a known key, never touch the signing helper's validation."""
    encoded = _encode_delegation_payload(payload)
    signature = hmac.new(
        key.encode("utf-8"), f"{_DELEGATION_DOMAIN}.{encoded}".encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{encoded}.{signature}"


def test_delegation_context_preserves_service_and_originating_principals() -> None:
    token = sign_delegation_context(
        service_principal="conductor",
        originating_principal="alice",
        key="bridge-key",
        now=100,
        delegation_id="stable-evidence",
    )

    context = verify_delegation_context(token, "bridge-key", now=120)

    assert context.service_principal == "conductor"
    assert context.originating_principal == "alice"
    assert context.delegation_id == "stable-evidence"
    assert context.expires_at == 400


def test_delegation_context_rejects_tampering_wrong_key_and_expiry() -> None:
    token = sign_delegation_context(
        service_principal="conductor",
        originating_principal="alice",
        key="bridge-key",
        now=100,
    )

    with pytest.raises(ValueError):
        verify_delegation_context(token + "x", "bridge-key", now=100)
    with pytest.raises(ValueError):
        verify_delegation_context(token, "wrong-key", now=100)
    with pytest.raises(ValueError, match="expired"):
        verify_delegation_context(token, "bridge-key", now=401)


def test_an_envelope_that_is_not_two_parts_is_refused() -> None:
    with pytest.raises(ValueError, match="envelope"):
        verify_delegation_context("no-signature-here", "bridge-key", now=100)
    with pytest.raises(ValueError, match="envelope"):
        verify_delegation_context("a.b.c", "bridge-key", now=100)


def _forged_raw(payload_bytes: bytes, key: str = "bridge-key") -> str:
    """A validly signed envelope whose payload is not JSON at all."""
    encoded = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    signature = hmac.new(
        key.encode("utf-8"), f"{_DELEGATION_DOMAIN}.{encoded}".encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{encoded}.{signature}"


def test_an_envelope_with_unreadable_payload_is_refused() -> None:
    with pytest.raises(ValueError, match="envelope"):
        verify_delegation_context(_forged_raw(b"\x00\x01\x02"), "bridge-key", now=100)
    raw = base64.urlsafe_b64encode(b"[not-an-object]").decode("ascii").rstrip("=")
    signature = hmac.new(
        b"bridge-key",
        f"{_DELEGATION_DOMAIN}.{raw}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    with pytest.raises(ValueError, match="envelope"):
        verify_delegation_context(f"{raw}.{signature}", "bridge-key", now=100)


def test_the_signer_refuses_empty_principals_and_missing_key() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        sign_delegation_context(
            service_principal=" ", originating_principal="alice", key="bridge-key"
        )
    with pytest.raises(ValueError, match="non-empty"):
        sign_delegation_context(
            service_principal="conductor", originating_principal="", key="bridge-key"
        )
    with pytest.raises(ValueError, match="key"):
        sign_delegation_context(
            service_principal="conductor", originating_principal="alice", key=""
        )


def test_the_signer_refuses_system_kind_claiming_a_named_user() -> None:
    with pytest.raises(ValueError, match="system"):
        sign_delegation_context(
            service_principal="conductor",
            originating_principal="alice",
            principal_kind="system",
            key="bridge-key",
        )


def test_the_signer_refuses_an_out_of_range_ttl() -> None:
    for ttl in (0, -5, 3601):
        with pytest.raises(ValueError, match="ttl"):
            sign_delegation_context(
                service_principal="conductor",
                originating_principal="alice",
                key="bridge-key",
                ttl_seconds=ttl,
            )


def test_a_claiming_system_kind_for_a_named_user_is_refused_at_verification() -> None:
    """The signer refuses this shape; a forger bypasses the signer, so the
    verifier must refuse it too."""
    token = _forged_token(
        {
            "aud": "maistro-server",
            "exp": 400,
            "iat": 100,
            "jti": "forged-1",
            "kind": "system",
            "service": "conductor",
            "sub": "alice",
            "v": 1,
        }
    )
    with pytest.raises(ValueError, match="system"):
        verify_delegation_context(token, "bridge-key", now=100)


def test_an_unknown_principal_kind_is_refused_at_verification() -> None:
    token = _forged_token(
        {
            "aud": "maistro-server",
            "exp": 400,
            "iat": 100,
            "jti": "forged-1",
            "kind": "admin",
            "service": "conductor",
            "sub": "alice",
            "v": 1,
        }
    )
    with pytest.raises(ValueError, match="kind"):
        verify_delegation_context(token, "bridge-key", now=100)


def test_an_envelope_missing_required_claims_is_refused() -> None:
    base = {
        "aud": "maistro-server",
        "exp": 400,
        "iat": 100,
        "jti": "forged-1",
        "kind": "user",
        "service": "conductor",
        "sub": "alice",
        "v": 1,
    }
    for claim in ("service", "sub", "jti"):
        broken = dict(base)
        del broken[claim]
        with pytest.raises(ValueError, match="claims"):
            verify_delegation_context(_forged_token(broken), "bridge-key", now=100)
    for claim in ("iat", "exp"):
        broken = dict(base)
        broken[claim] = "not-a-number"
        with pytest.raises(ValueError, match="timestamps"):
            verify_delegation_context(_forged_token(broken), "bridge-key", now=100)


def test_an_envelope_with_the_wrong_version_or_audience_is_refused() -> None:
    token = sign_delegation_context(
        service_principal="conductor", originating_principal="alice", key="bridge-key", now=100
    )
    encoded = token.split(".")[0]
    padding = "=" * (-len(encoded) % 4)
    payload = json.loads(base64.urlsafe_b64decode((encoded + padding).encode("ascii")))
    for claim, value in (("v", 2), ("aud", "other-service")):
        broken = dict(payload)
        broken[claim] = value
        with pytest.raises(ValueError, match="audience or version"):
            verify_delegation_context(_forged_token(broken), "bridge-key", now=100)


def test_an_envelope_valid_before_its_skew_window_is_refused() -> None:
    token = sign_delegation_context(
        service_principal="conductor",
        originating_principal="alice",
        key="bridge-key",
        now=1000,
    )
    # 1000 - 100 is far past the 30s clock-skew allowance.
    with pytest.raises(ValueError, match="not yet valid"):
        verify_delegation_context(token, "bridge-key", now=100)


def test_an_envelope_with_an_over_long_lifetime_is_refused_at_verification() -> None:
    """The signer caps ttl at 3600s; a forger mints a longer one directly."""
    token = _forged_token(
        {
            "aud": "maistro-server",
            "exp": 10000,
            "iat": 100,
            "jti": "forged-1",
            "kind": "user",
            "service": "conductor",
            "sub": "alice",
            "v": 1,
        }
    )
    with pytest.raises(ValueError, match="lifetime"):
        verify_delegation_context(token, "bridge-key", now=100)


def test_an_inverted_lifetime_is_refused_at_verification() -> None:
    token = _forged_token(
        {
            "aud": "maistro-server",
            "exp": 100,
            "iat": 100,
            "jti": "forged-1",
            "kind": "user",
            "service": "conductor",
            "sub": "alice",
            "v": 1,
        }
    )
    with pytest.raises(ValueError, match="lifetime"):
        verify_delegation_context(token, "bridge-key", now=100)


def test_the_delegation_header_name_stays_stable() -> None:
    """Conductor and maistro-server must agree on the wire name; this pins it."""
    assert DELEGATION_HEADER == "X-Maistro-Delegation"


def test_system_delegation_has_an_explicit_system_actor() -> None:
    token = sign_delegation_context(
        service_principal="conductor",
        originating_principal="system",
        principal_kind="system",
        key="bridge-key",
        now=100,
    )

    assert verify_delegation_context(token, "bridge-key", now=100).principal_kind == "system"


def test_workspace_scope_signature_is_bound_to_workspace_and_key() -> None:
    signature = sign_workspace_scope("workspace-a", "key-a")

    assert verify_workspace_scope_signature("workspace-a", signature, "key-a")
    assert not verify_workspace_scope_signature("workspace-b", signature, "key-a")
    assert not verify_workspace_scope_signature("workspace-a", signature, "key-b")


def test_http_contract_mutation_contracts() -> None:
    # L35/L38/L154 constant == 30, DelegationContext frozen=True, keyword-only now
    assert _DELEGATION_CLOCK_SKEW_SECONDS == 30
    assert (
        inspect.signature(verify_delegation_context).parameters["now"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    ctx = DelegationContext(
        service_principal="svc",
        originating_principal="alice",
        principal_kind="user",
        delegation_id="d1",
        issued_at=100,
        expires_at=200,
    )
    with pytest.raises(FrozenInstanceError):
        ctx.service_principal = "other"  # type: ignore[misc]

    # L57/L62 canonical sort_keys=True encoding & exact base64 padding for len%4 == 3 (-3%4 == 1 vs +3%4 == 3)
    enc = _encode_delegation_payload({"z": 1, "a": 2})
    raw_dec = base64.urlsafe_b64decode(enc + "=" * (-len(enc) % 4))
    assert raw_dec == b'{"a":2,"z":1}'
    # 2 bytes -> 3 base64url chars (len%4 == 3): -3%4 == 1 '='; +3%4 == 3 '===' would fail decoding
    short_enc = base64.urlsafe_b64encode(b"{}").decode("ascii").rstrip("=")
    assert len(short_enc) % 4 == 3
    assert _decode_delegation_payload(short_enc) == {}

    # L88/L90 sign_delegation_context: non-interned "system", principal_kind="aaa_user" (< "system"),
    # originating_principal="zzz_other" (> "system"), ttl_seconds boundary 1 and 3600 accepted
    sys_dyn1 = "".join(["sys", "tem"])
    sys_dyn2 = "".join(["sys", "tem"])
    tok_sys = sign_delegation_context(
        service_principal="conductor",
        originating_principal=sys_dyn2,
        principal_kind=sys_dyn1,  # type: ignore[arg-type]
        key="bridge-key",
        ttl_seconds=1,
        now=1000,
    )
    assert verify_delegation_context(tok_sys, "bridge-key", now=1000).principal_kind == "system"

    tok_max_ttl = sign_delegation_context(
        service_principal="conductor",
        originating_principal="alice",
        principal_kind="aaa_user",  # type: ignore[arg-type]
        key="bridge-key",
        ttl_seconds=3600,
        now=1000,
    )
    assert (
        tok_max_ttl
    )  # signing succeeded with ttl=3600 and principal_kind < "system" (kills <= "system")

    with pytest.raises(ValueError, match="system principal"):
        sign_delegation_context(
            service_principal="conductor",
            originating_principal="zzz_other",
            principal_kind=sys_dyn1,  # type: ignore[arg-type]
            key="bridge-key",
            now=1000,
        )

    # L127/L133/L135/L139 _delegation_claims: v=0 (< 1), aud="aaa_wrong" (< audience), kind="zzz" (> "user"/"system"),
    # kind="system" with sub="zzz_other" (> "system"), kind="user" with sub="alice"
    def _base_claims(**over: object) -> dict[str, object]:
        d: dict[str, object] = {
            "aud": "maistro-server",
            "exp": 1100,
            "iat": 1000,
            "jti": "j1",
            "kind": "user",
            "service": "conductor",
            "sub": "alice",
            "v": 1,
        }
        d.update(over)
        return d

    with pytest.raises(ValueError, match="audience or version"):
        verify_delegation_context(_forged_token(_base_claims(v=0)), "bridge-key", now=1000)
    with pytest.raises(ValueError, match="audience or version"):
        verify_delegation_context(
            _forged_token(_base_claims(aud="aaa_wrong")), "bridge-key", now=1000
        )
    with pytest.raises(ValueError, match="principal kind"):
        verify_delegation_context(_forged_token(_base_claims(kind="zzz")), "bridge-key", now=1000)
    with pytest.raises(ValueError, match="principal kind"):
        verify_delegation_context(_forged_token(_base_claims(kind="tat")), "bridge-key", now=1000)
    with pytest.raises(ValueError, match="system delegation principal"):
        verify_delegation_context(
            _forged_token(_base_claims(kind="system", sub="zzz_other")), "bridge-key", now=1000
        )

    # L173/L175 verify_delegation_context clock skew & lifetime boundaries at current=1000:
    # 1000 + 30 == 1030 (while 1000 | 30 == 1022 and 1000 ^ 30 == 1014!)
    ok_skew = verify_delegation_context(
        _forged_token(_base_claims(iat=1030, exp=1100)), "bridge-key", now=1000
    )
    assert ok_skew.issued_at == 1030
    with pytest.raises(ValueError, match="expired or not yet valid"):
        verify_delegation_context(
            _forged_token(_base_claims(iat=1031, exp=1100)), "bridge-key", now=1000
        )

    # exp - iat == 3600 accepted at iat=1000, exp=4600 (4600+1000=5600, 4600|1000=4600, 4600^1000=3608 all > 3600!)
    ok_life = verify_delegation_context(
        _forged_token(_base_claims(iat=1000, exp=4600)), "bridge-key", now=1000
    )
    assert ok_life.expires_at == 4600
    with pytest.raises(ValueError, match="lifetime"):
        verify_delegation_context(
            _forged_token(_base_claims(iat=1000, exp=4601)), "bridge-key", now=1000
        )
    # exp < iat (999 < 1000) rejected as invalid lifetime (kills <= -> == and is)
    with pytest.raises(ValueError, match="lifetime"):
        verify_delegation_context(
            _forged_token(_base_claims(iat=1000, exp=999)), "bridge-key", now=990
        )
