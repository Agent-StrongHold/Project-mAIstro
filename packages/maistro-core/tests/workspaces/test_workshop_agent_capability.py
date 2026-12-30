"""Pure verification tests for the signed Workshop Agent capability chain.

ADR-121426-c8e1 s1-2: the in-process primitive is a signed ``{iss}.{sub}.{cap}.{exp}``
chain walking ``iss`` to a trusted user root, with expiry and revocation, and
``cap`` attenuating at every link. These tests exercise the verifier directly
(``maistro.workspaces.agent_delegation.capability``) so the contract is
independently testable of the Run admission seam — the seam's own composition
tests live in ``test_workshop_agent_delegation.py``.

Canonical custody throughout: user-root keys are Ed25519 derivations from a
conductor seed on the identity path ``m/44'/9000'/<user-index>'`` (ADR-021 /
ADR-028); agent keys are the agents' own keypairs, authenticated only by the
parent's signature — never by registration in the trust resolver.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from typing import Any

import pytest
from nacl.signing import SigningKey, VerifyKey

from maistro.identity import ConductorSeed
from maistro.workspaces.agent_delegation.capability import (
    ACTION_ADMIT_RUN,
    ACTION_RESUME_RUN,
    CAP_RUN,
    POSSESSION_MAX_AGE_SECONDS,
    ROOT_CAPABILITIES,
    CapabilityChainRefused,
    CapabilityProof,
    InMemoryTrustedUserRoots,
    SignedCapabilityLink,
    build_capability_proof,
    chain_provenance,
    issue_capability_link,
    possession_message,
    verify_capability_chain,
    verify_capability_possession,
    verify_recorded_chain,
)

_ROOT_PATH = "m/44'/9000'/0'"
_CHILD_PATH = "m/44'/9000'/1'"

GRANT = "grant-1"
WORKSPACE = "ws-1"
DIGEST = "digest-1"
PROJECT = "proj-1"
AGENT = "agent-1"
OWNER = "owner-1"
NOW = 2_000_000_000
EXP = NOW + 3600


pytestmark = [pytest.mark.contract("behavioral")]


def _hex(key: SigningKey | VerifyKey | bytes) -> str:
    raw = bytes(key)
    return raw.hex()


def _agent_signer(key: SigningKey):
    def signer(message: bytes) -> bytes:
        return bytes(key.sign(message).signature)

    return signer


class _Chain:
    """Canonical test custody: seed-derived roots, agent-held keys."""

    def __init__(self) -> None:
        self.seed = ConductorSeed.generate()
        self.trusted = InMemoryTrustedUserRoots()
        self.trusted.register(OWNER, [self.seed.public_key(_ROOT_PATH).hex()])
        self.agent_key = SigningKey.generate()
        self.subagent_key = SigningKey.generate()

    def root_hex(self, path: str = _ROOT_PATH) -> str:
        return self.seed.public_key(path).hex()

    def link(
        self,
        *,
        iss: str,
        sub: str,
        agent_principal_id: str = AGENT,
        cap: set[str] | None = None,
        exp: int = EXP,
        workspace_id: str = WORKSPACE,
        grant_id: str = GRANT,
    ) -> SignedCapabilityLink:
        if iss == self.root_hex():
            path = _ROOT_PATH
        elif iss == self.root_hex(_CHILD_PATH):
            path = _CHILD_PATH
        else:
            raise ValueError("no custody for issuer key")
        return issue_capability_link(
            lambda message: self.seed.sign(path, message),
            iss=iss,
            sub=sub,
            cap=cap if cap is not None else {CAP_RUN},
            grant_id=grant_id,
            workspace_id=workspace_id,
            agent_principal_id=agent_principal_id,
            exp=exp,
        )

    def root_link(
        self,
        *,
        cap: set[str] | None = None,
        exp: int = EXP,
        workspace_id: str = WORKSPACE,
        agent_principal_id: str = AGENT,
    ) -> SignedCapabilityLink:
        return self.link(
            iss=self.root_hex(),
            sub=_hex(self.agent_key.verify_key),
            cap=cap,
            exp=exp,
            workspace_id=workspace_id,
            agent_principal_id=agent_principal_id,
        )

    def proof(
        self,
        *,
        action: str = ACTION_ADMIT_RUN,
        run_id: str | None = None,
        chain: tuple[SignedCapabilityLink, ...] | None = None,
        now: int = NOW,
    ) -> CapabilityProof:
        return build_capability_proof(
            _agent_signer(self.agent_key),
            chain if chain is not None else (self.root_link(),),
            action=action,
            project_id=PROJECT,
            run_id=run_id,
            request_digest=DIGEST,
            now=now,
        )


def _verify(chain: tuple[SignedCapabilityLink, ...], chain_obj: _Chain, **overrides: Any) -> None:
    kwargs: dict[str, Any] = {
        "trusted_root_keys": chain_obj.trusted.trusted_root_keys(OWNER),
        "grant_id": GRANT,
        "workspace_id": WORKSPACE,
        "agent_principal_id": AGENT,
        "now": NOW,
    }
    kwargs.update(overrides)
    verify_capability_chain(chain, **kwargs)


class TestChainVerification:
    def test_valid_single_link_walks_to_trusted_root(self) -> None:
        chain = _Chain()
        _verify((chain.root_link(),), chain)
        terminal = verify_capability_chain(
            (chain.root_link(),),
            trusted_root_keys=chain.trusted.trusted_root_keys(OWNER),
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            now=NOW,
        )
        assert terminal == bytes(chain.agent_key.verify_key)

    def test_valid_two_link_chain_attenuates_to_the_subagent_key(self) -> None:
        # subagent ⊆ agent ⊆ user (ADR-121426 s1): the agent delegates inside
        # its own grant to a subagent key; every link is signed by its parent.
        chain = _Chain()
        root = chain.root_link(cap={CAP_RUN})
        sub = issue_capability_link(
            _agent_signer(chain.agent_key),
            iss=_hex(chain.agent_key.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=EXP,
        )
        _verify((root, sub), chain)

    def test_empty_chain_refused(self) -> None:
        chain = _Chain()
        with pytest.raises(CapabilityChainRefused, match="no capability chain"):
            _verify((), chain)

    def test_untrusted_root_refused_regardless_of_signature(self) -> None:
        chain = _Chain()
        forged = _Chain()  # different seed, never registered
        link = forged.root_link()
        with pytest.raises(CapabilityChainRefused, match="trusted user root"):
            _verify((link,), chain)

    def test_broken_signature_refused(self) -> None:
        chain = _Chain()
        link = chain.root_link()
        tampered = replace(link, signature=b"\x00" * 64)
        with pytest.raises(CapabilityChainRefused, match="signature did not verify"):
            _verify((tampered,), chain)

    def test_expired_link_refused_expiry_checked_on_every_link(self) -> None:
        chain = _Chain()
        expired = chain.root_link(exp=NOW)
        with pytest.raises(CapabilityChainRefused, match="expired"):
            _verify((expired,), chain)
        # A live root link with an expired child link is refused too.
        root = chain.root_link()
        expired_child = issue_capability_link(
            _agent_signer(chain.agent_key),
            iss=_hex(chain.agent_key.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=NOW,
        )
        with pytest.raises(CapabilityChainRefused, match="expired"):
            _verify((root, expired_child), chain)

    def test_root_link_exceeding_the_seams_delegable_authority_refused(self) -> None:
        chain = _Chain()
        broad = chain.root_link(cap={CAP_RUN, "administer"})
        with pytest.raises(CapabilityChainRefused, match="exceed what this seam"):
            _verify((broad,), chain)

    @pytest.mark.ac("ADR-121426-c8e1/AC-2")
    def test_child_link_exceeding_parent_refused(self) -> None:
        chain = _Chain()
        root = chain.root_link(cap={CAP_RUN})
        broad_child = issue_capability_link(
            _agent_signer(chain.agent_key),
            iss=_hex(chain.agent_key.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN, "read"},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=EXP,
        )
        with pytest.raises(CapabilityChainRefused, match="exceed its parent"):
            _verify((root, broad_child), chain)

    def test_attenuated_child_within_parent_passes_strict_subset(self) -> None:
        # The parent holds run+read; the child asks only for run: a strict
        # subset attenuates correctly (direction proven both ways above).
        # The seam's default root vocabulary is run-only (the previous test);
        # the pure verifier accepts a wider delegable vocabulary so the
        # general attenuation math is testable independent of this slice's
        # vocabulary.
        chain = _Chain()
        root = chain.root_link(cap={CAP_RUN, "read"})
        child = issue_capability_link(
            _agent_signer(chain.agent_key),
            iss=_hex(chain.agent_key.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=EXP,
        )
        _verify(
            (root, child),
            chain,
            allowed_root_cap=frozenset({CAP_RUN, "read"}),
        )

    def test_chain_continuity_break_refused(self) -> None:
        chain = _Chain()
        other_agent = SigningKey.generate()
        orphan = issue_capability_link(
            _agent_signer(other_agent),
            iss=_hex(other_agent.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=EXP,
        )
        with pytest.raises(CapabilityChainRefused, match="previous link's subject"):
            _verify((chain.root_link(), orphan), chain)

    def test_foreign_workspace_binding_refused_on_every_link(self) -> None:
        chain = _Chain()
        foreign = chain.root_link(workspace_id="ws-other")
        with pytest.raises(CapabilityChainRefused, match="not bound to Workspace"):
            _verify((foreign,), chain)

    def test_terminal_principal_mismatch_refused(self) -> None:
        chain = _Chain()
        wrong_agent = chain.root_link(agent_principal_id="agent-other")
        with pytest.raises(CapabilityChainRefused, match="does not name the delegated"):
            _verify((wrong_agent,), chain)

    def test_malformed_keys_refused(self) -> None:
        chain = _Chain()
        not_hex = replace(chain.root_link(), iss="not-hex-at-all")
        with pytest.raises(CapabilityChainRefused, match="hex-encoded"):
            _verify((not_hex,), chain)
        short_key = replace(chain.root_link(), sub="abcd")
        with pytest.raises(CapabilityChainRefused, match="32-byte"):
            _verify((short_key,), chain)

    def test_empty_capability_set_refused(self) -> None:
        chain = _Chain()
        empty_cap = chain.root_link(cap=set())
        with pytest.raises(CapabilityChainRefused, match="empty capability set"):
            _verify((empty_cap,), chain)

    @pytest.mark.ac("ADR-121426-c8e1/AC-3")
    def test_link_for_another_grant_refused(self) -> None:
        chain = _Chain()
        other = chain.link(
            iss=chain.root_hex(), sub=_hex(chain.agent_key.verify_key), grant_id="grant-0"
        )
        with pytest.raises(CapabilityChainRefused, match="not bound to the live grant"):
            _verify((other,), chain)

    @pytest.mark.ac("ADR-121426-c8e1/AC-2")
    def test_child_outliving_parent_refused(self) -> None:
        chain = _Chain()
        child = issue_capability_link(
            _agent_signer(chain.agent_key),
            iss=_hex(chain.agent_key.verify_key),
            sub=_hex(chain.subagent_key.verify_key),
            cap={CAP_RUN},
            grant_id=GRANT,
            workspace_id=WORKSPACE,
            agent_principal_id=AGENT,
            exp=EXP + 1,
        )
        with pytest.raises(CapabilityChainRefused, match="outlives its parent"):
            _verify((chain.root_link(), child), chain)


class TestPossessionVerification:
    def test_valid_possession_verifies_and_binds_the_request(self) -> None:
        chain = _Chain()
        proof = chain.proof(run_id="run-1", action=ACTION_RESUME_RUN)
        verify_capability_possession(
            proof,
            terminal_public_key=bytes(chain.agent_key.verify_key),
            action=ACTION_RESUME_RUN,
            grant_id=GRANT,
            request_digest=DIGEST,
            workspace_id=WORKSPACE,
            project_id=PROJECT,
            agent_principal_id=AGENT,
            run_id="run-1",
            now=NOW,
        )

    def test_possession_for_another_action_or_run_refused(self) -> None:
        chain = _Chain()
        proof = chain.proof(run_id="run-1", action=ACTION_RESUME_RUN)
        base = {
            "terminal_public_key": bytes(chain.agent_key.verify_key),
            "grant_id": GRANT,
            "request_digest": DIGEST,
            "workspace_id": WORKSPACE,
            "project_id": PROJECT,
            "agent_principal_id": AGENT,
            "now": NOW,
        }
        # An admission proof cannot be replayed as a resumption proof.
        with pytest.raises(CapabilityChainRefused, match="possession signature"):
            verify_capability_possession(proof, action=ACTION_ADMIT_RUN, run_id="run-1", **base)
        # A proof bound to another Run cannot resume this one.
        with pytest.raises(CapabilityChainRefused, match="possession signature"):
            verify_capability_possession(proof, action=ACTION_RESUME_RUN, run_id="run-2", **base)

    def test_possession_by_the_wrong_key_refused(self) -> None:
        chain = _Chain()
        proof = chain.proof()
        other = SigningKey.generate()
        with pytest.raises(CapabilityChainRefused, match="possession signature"):
            verify_capability_possession(
                proof,
                terminal_public_key=bytes(other.verify_key),
                action=ACTION_ADMIT_RUN,
                grant_id=GRANT,
                request_digest=DIGEST,
                workspace_id=WORKSPACE,
                project_id=PROJECT,
                agent_principal_id=AGENT,
                now=NOW,
            )

    def test_stale_and_future_dated_possession_refused(self) -> None:
        chain = _Chain()
        stale = chain.proof(now=NOW - POSSESSION_MAX_AGE_SECONDS - 1)
        with pytest.raises(CapabilityChainRefused, match="older than"):
            verify_capability_possession(
                stale,
                terminal_public_key=bytes(chain.agent_key.verify_key),
                action=ACTION_ADMIT_RUN,
                grant_id=GRANT,
                request_digest=DIGEST,
                workspace_id=WORKSPACE,
                project_id=PROJECT,
                agent_principal_id=AGENT,
                now=NOW,
            )
        future = chain.proof(now=NOW + 60)
        with pytest.raises(CapabilityChainRefused, match="future-dated"):
            verify_capability_possession(
                future,
                terminal_public_key=bytes(chain.agent_key.verify_key),
                action=ACTION_ADMIT_RUN,
                grant_id=GRANT,
                request_digest=DIGEST,
                workspace_id=WORKSPACE,
                project_id=PROJECT,
                agent_principal_id=AGENT,
                now=NOW,
            )

    def test_possession_for_another_request_or_without_nonce_refused(self) -> None:
        chain = _Chain()
        proof = chain.proof()
        base: dict[str, Any] = {
            "terminal_public_key": bytes(chain.agent_key.verify_key),
            "action": ACTION_ADMIT_RUN,
            "grant_id": GRANT,
            "workspace_id": WORKSPACE,
            "project_id": PROJECT,
            "agent_principal_id": AGENT,
            "request_digest": DIGEST,
            "now": NOW,
        }
        with pytest.raises(CapabilityChainRefused, match="possession signature"):
            verify_capability_possession(proof, **{**base, "request_digest": "digest-2"})
        with pytest.raises(CapabilityChainRefused, match="no nonce"):
            verify_capability_possession(replace(proof, nonce=""), **base)
        first = verify_capability_possession(proof, **base)
        assert verify_capability_possession(proof, **base) == first
        assert verify_capability_possession(chain.proof(), **base) != first


class TestRecordedChain:
    def _check(self, chain: _Chain, record: object, **overrides: Any) -> None:
        kwargs: dict[str, Any] = {
            "trusted_root_keys": chain.trusted.trusted_root_keys(OWNER),
            "grant_id": GRANT,
            "workspace_id": WORKSPACE,
            "agent_principal_id": AGENT,
            "now": NOW,
        }
        kwargs.update(overrides)
        verify_recorded_chain(record, **kwargs)

    @pytest.mark.ac("ADR-122826-8b40/AC-3")
    def test_recorded_chain_rechecks_root_grant_and_expiry(self) -> None:
        chain = _Chain()
        record = chain_provenance((chain.root_link(),))
        self._check(chain, record)
        with pytest.raises(CapabilityChainRefused, match="does not grant"):
            self._check(chain, chain_provenance((chain.root_link(cap={"hook.inspect"}),)))
        with pytest.raises(CapabilityChainRefused, match="trusted user root"):
            self._check(chain, record, trusted_root_keys=frozenset())
        with pytest.raises(CapabilityChainRefused, match="live grant"):
            self._check(chain, record, grant_id="grant-2")
        with pytest.raises(CapabilityChainRefused, match="expired"):
            self._check(chain, record, now=EXP)
        with pytest.raises(CapabilityChainRefused, match="no capability chain"):
            self._check(chain, [])

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda e: None,
            lambda e: "entry",
            lambda e: {**e, "iss": 1},
            lambda e: {**e, "cap": "run"},
            lambda e: {**e, "cap": [1]},
            lambda e: {**e, "exp": "soon"},
            lambda e: {**e, "exp": True},
        ],
    )
    def test_malformed_recorded_link_refused(self, mutate: Any) -> None:
        chain = _Chain()
        entry = chain.root_link().public_dict()
        with pytest.raises(CapabilityChainRefused, match="malformed"):
            self._check(chain, [mutate(entry)])

    def test_missing_recorded_chain_refused(self) -> None:
        with pytest.raises(CapabilityChainRefused, match="malformed"):
            self._check(_Chain(), None)


class TestProvenanceAndIssuance:
    def test_provenance_records_public_identity_only_never_a_secret(self) -> None:
        chain = _Chain()
        record = chain_provenance((chain.root_link(),))
        assert len(record) == 1
        entry = record[0]
        assert entry["iss"] == chain.root_hex()
        assert entry["sub"] == _hex(chain.agent_key.verify_key)
        assert entry["cap"] == [CAP_RUN]
        assert entry["grant_id"] == GRANT
        assert entry["workspace_id"] == WORKSPACE
        assert entry["agent_principal_id"] == AGENT
        assert entry["exp"] == EXP
        # No signature, no key material beyond public keys: a recorded chain
        # is provenance, never a re-presentable bearer credential.
        assert "signature" not in entry

    def test_possession_message_is_exact_and_deterministic(self) -> None:
        fields: dict[str, Any] = {
            "action": ACTION_ADMIT_RUN,
            "grant_id": GRANT,
            "workspace_id": WORKSPACE,
            "project_id": PROJECT,
            "agent_principal_id": AGENT,
            "run_id": None,
            "request_digest": DIGEST,
            "issued_at": NOW,
            "nonce": "n1",
        }
        message = possession_message(**fields)
        assert json.loads(message) == {
            "domain": "maistro.capability.v2",
            "kind": "possession",
            **fields,
        }
        assert possession_message(**fields) == message
        # Delimiters inside values cannot shift one field into the next.
        left = possession_message(**{**fields, "workspace_id": "a:b", "project_id": "c"})
        right = possession_message(**{**fields, "workspace_id": "a", "project_id": "b:c"})
        assert left != right

    def test_root_capabilities_vocabulary(self) -> None:
        assert frozenset({CAP_RUN, "hook.inspect", "hook.propose"}) == ROOT_CAPABILITIES

    def test_conductor_seed_roots_are_deterministic_per_path(self) -> None:
        # ADR-021: same seed + same path -> same key: trusted roots resolve
        # stably across processes, so registration in the resolver is not
        # per-invocation state.
        seed = ConductorSeed.from_mnemonic(
            "abandon abandon abandon abandon abandon abandon abandon abandon "
            "abandon abandon abandon abandon abandon abandon abandon abandon "
            "abandon abandon abandon abandon abandon abandon abandon art"
        )
        assert seed.public_key(_ROOT_PATH) == seed.public_key(_ROOT_PATH)
        assert seed.public_key(_ROOT_PATH) != seed.public_key(_CHILD_PATH)


def test_in_memory_resolver_resolves_only_registered_roots() -> None:
    resolver = InMemoryTrustedUserRoots()
    key = SigningKey.generate()
    assert resolver.trusted_root_keys("nobody") == frozenset()
    resolver.register("owner-1", [_hex(key.verify_key)])
    assert resolver.trusted_root_keys("owner-1") == frozenset({bytes(key.verify_key)})
    # Unknown principals resolve nothing: no caller-supplied trust.
    assert resolver.trusted_root_keys("owner-2") == frozenset()


def test_time_of_test_fixture_is_not_the_real_clock() -> None:
    # Guard the fixture: NOW is a synthetic moment far from wall clock so the
    # expiry and freshness math above cannot silently pass on real time.
    assert abs(NOW - int(time.time())) > 10_000_000
