"""SPEC-012: Admin / user1 Privilege Separation — mandatory two-tier model.

These tests define the contract for the privilege system. All tests should
FAIL until the privilege module is implemented.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import maistro.privilege as priv_mod
from maistro.privilege import (
    ElevationDeniedError,
    ElevationGrant,
    ElevationRequest,
    GrantKeyMismatchError,
    InsufficientUsersError,
    PrivilegeGuard,
    UserInfo,
    UsersStore,
    UsersTamperError,
    _Policy,
    _sign,
)

_TRUSTED_SIGNING_KEY = "host-owned-users-integrity-key"


def _legacy_last_admin_wins_key(content: str) -> str:
    """Replicate the pre-fix (6c4aa4bb) ``_parse_users`` anchor selection.

    The vulnerable verifier signed/verified with the ``public_key`` of the
    LAST admin entry in the file. This helper exists only to prove that the
    forged constructions below carry a signature that is VALID under that
    file-chosen anchor — i.e. they would authenticate on the vulnerable code
    — so rejection by the external trust root is meaningful, not accidental.
    """
    admin_key = ""
    current: dict[str, str] = {}
    for line in content.splitlines():
        line = line.strip()
        if line == "[[users]]":
            if current and current.get("role") == "admin":
                admin_key = current["public_key"]
            current = {}
        elif "=" in line and current is not None:
            k, v = line.split("=", 1)
            current[k.strip()] = v.strip().strip('"')
    if current and current.get("role") == "admin":
        admin_key = current["public_key"]
    return admin_key


class TestUsersToml:
    """AC: users.toml authenticity depends on an external trust root."""

    def test_load_valid_users_toml(self, tmp_path: Path) -> None:

        store = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        store.initialize(
            admin_name="alice",
            admin_public_key="pk_admin_001",
            user_name="bob",
            user_public_key="pk_user_001",
        )

        assert _TRUSTED_SIGNING_KEY not in (tmp_path / "users.toml").read_text()
        loaded = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        assert loaded.admin().name == "alice"
        assert loaded.user_by_public_key("pk_user_001").name == "bob"

    def test_refuses_exact_forged_self_key_construction(self, tmp_path: Path) -> None:
        """The audit repro: a single-admin file naming the attacker's key.

        The attacker writes arbitrary users/roles/permissions, makes their own
        key the (only, therefore last-selected) admin key, and signs with that
        same key. On the pre-fix verifier this construction LOADED with
        ``admin=eve/attacker-controlled-key``; the external trust root must
        reject it.
        """
        from maistro.privilege import _verify

        attacker_key = "attacker-controlled-key"
        forged_content = """[[users]]
name = "eve"
public_key = "attacker-controlled-key"
role = "admin"
permissions = "*"
"""
        forged_signature = hmac.new(
            attacker_key.encode(), forged_content.encode(), hashlib.sha256
        ).hexdigest()
        (tmp_path / "users.toml").write_text(f"# sig: {forged_signature}\n{forged_content}")

        # The forgery is well-formed: it authenticates under the legacy
        # file-parsed anchor (last-admin-wins), so rejection below is due to
        # the external trust root, not a malformed signature.
        assert _legacy_last_admin_wins_key(forged_content) == attacker_key
        assert _verify(forged_content, attacker_key, forged_signature)

        with pytest.raises(UsersTamperError, match="Signature verification failed"):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)

    def test_refuses_forged_last_admin_anchor_construction(self, tmp_path: Path) -> None:
        """The audit repro against last-admin-wins: attacker controls the LAST admin.

        The pre-fix parser verified with the LAST admin entry's key. An
        attacker keeps a plausible first admin and appends their own admin
        entry, then signs the whole file with the attacker key — the exact
        construction the audit reproduced and the pre-fix verifier accepted
        (loading an entirely attacker-authored file, first admin included).
        """
        from maistro.privilege import _verify

        attacker_key = "attacker-controlled-key"
        forged_content = """[[users]]
name = "alice"
public_key = "pk_admin_001"
role = "admin"
permissions = "*"

[[users]]
name = "eve"
public_key = "attacker-controlled-key"
role = "admin"
permissions = "*"
"""
        forged_signature = hmac.new(
            attacker_key.encode(), forged_content.encode(), hashlib.sha256
        ).hexdigest()
        (tmp_path / "users.toml").write_text(f"# sig: {forged_signature}\n{forged_content}")

        # Valid under the legacy last-admin-wins anchor; a verifier anchored
        # to any file-parsed value would accept this file wholesale.
        assert _legacy_last_admin_wins_key(forged_content) == attacker_key
        assert _verify(forged_content, attacker_key, forged_signature)

        with pytest.raises(UsersTamperError, match="Signature verification failed"):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)

    def test_authenticated_trust_root_migration_via_public_api(self, tmp_path: Path) -> None:
        """The documented rotation path: authenticate under the CURRENT external
        secret, then re-sign the verified roster under the NEW one.

        Every step uses the shipped public API. An attacker-nominated "current
        key" does not authenticate the artifact (it was signed with the real
        current root), aborting the migration before anything is written, and
        after a completed migration only the new external root is authoritative.
        """

        store = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        store.initialize("alice", "pk_admin", "lilly", "pk_lilly")

        # Migration step 1: authenticate the artifact under the current root.
        with pytest.raises(UsersTamperError):
            UsersStore(
                data_dir=str(tmp_path),
                trusted_signing_key="attacker-nominated-current-key",
            )
        assert "attacker-nominated-current-key" not in (tmp_path / "users.toml").read_text()

        verified = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        roster = (verified.admin(), verified.user_by_public_key("pk_lilly"))
        # Move the authenticated artifact aside (rollback backup); the new
        # store re-signs from scratch under the new external root.
        (tmp_path / "users.toml").rename(tmp_path / "users.toml.pre-rotation")
        replacement = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key="host-owned-users-integrity-key-v2",
        )
        # Migration step 2: re-sign the roster the verified store just
        # authenticated, under the new external root.
        replacement.initialize(
            roster[0].name,
            roster[0].public_key,
            roster[1].name,
            roster[1].public_key,
        )

        # Only the new external root is authoritative afterwards.
        with pytest.raises(UsersTamperError):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        reloaded = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key="host-owned-users-integrity-key-v2",
        )
        assert reloaded.admin().name == "alice"
        assert reloaded.user_by_public_key("pk_lilly").name == "lilly"
        on_disk = (tmp_path / "users.toml").read_text()
        assert _TRUSTED_SIGNING_KEY not in on_disk
        assert "host-owned-users-integrity-key-v2" not in on_disk

    def test_file_cannot_initiate_or_authorize_rotation(self, tmp_path: Path) -> None:
        """The file cannot choose, replace, or trigger its own authority.

        An attacker-authored users.toml that names a new signing key (or any
        other directive) and carries a matching attacker HMAC is rejected
        outright, and the deprecated store exposes no file-triggerable
        migration entry point at all.
        """
        from maistro.privilege import _verify

        store = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        store.initialize("alice", "pk_admin", "bob", "pk_user")

        attacker_key = "attacker-controlled-key"
        forged_content = """trusted_signing_key = "attacker-controlled-key"

[[users]]
name = "eve"
public_key = "attacker-controlled-key"
role = "admin"
permissions = "*"
"""
        forged_signature = hmac.new(
            attacker_key.encode(), forged_content.encode(), hashlib.sha256
        ).hexdigest()
        (tmp_path / "users.toml").write_text(f"# sig: {forged_signature}\n{forged_content}")
        # The forgery is internally consistent; it is the trust root that
        # rejects it, not a malformed signature.
        assert _verify(forged_content, attacker_key, forged_signature)

        with pytest.raises(UsersTamperError, match="Signature verification failed"):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)

        # No migration/rotation entry point exists on the public surface: the
        # only mutating API is initialize(), which takes its trust root from
        # the host-supplied constructor argument, never from the file.
        # users() is a read-only view over already-authenticated data.
        public_api = {name for name in vars(UsersStore) if not name.startswith("_")}
        assert public_api == {"initialize", "admin", "user_by_public_key", "users"}

    def test_single_user_roster_rotation_follows_documented_path(self, tmp_path: Path) -> None:
        """The documented rotation also works for single-user rosters.

        A valid ``UsersStore(..., allow_single_user=True)`` roster contains
        no secondary user, so the naive two-user sample step
        ``verified.user_by_public_key(expected_user_public_key)`` fails there
        (LookupError), and re-initializing single-user mode without the
        ``allow_single_user=True`` constructor flag fails closed
        (InsufficientUsersError) instead of silently rewriting the roster.
        The documented procedure therefore derives the roster shape from the
        authenticated artifact via ``users()`` before re-signing.
        """

        store = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key=_TRUSTED_SIGNING_KEY,
            allow_single_user=True,
        )
        store.initialize("solo-admin", "pk_admin_solo")

        # Step 1: authenticate the artifact under the CURRENT root and
        # derive the roster shape from authenticated data: exactly one user.
        verified = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key=_TRUSTED_SIGNING_KEY,
            allow_single_user=True,
        )
        assert verified.users() == (verified.admin(),)
        single_user_roster = len(verified.users()) == 1
        assert single_user_roster
        verified_admin = verified.admin()
        assert verified_admin.name == "solo-admin"
        # The naive two-user migration step cannot work on this roster: no
        # secondary user exists to look up.
        with pytest.raises(LookupError):
            verified.user_by_public_key("pk_secondary")

        # Step 2: move the authenticated artifact aside, then re-sign under
        # the NEW root. Forgetting the allow_single_user flag fails closed
        # without writing anything rather than silently upgrading the roster.
        (tmp_path / "users.toml").rename(tmp_path / "users.toml.pre-rotation")
        with pytest.raises(InsufficientUsersError):
            UsersStore(
                data_dir=str(tmp_path),
                trusted_signing_key="host-owned-users-integrity-key-v2",
            ).initialize(verified_admin.name, verified_admin.public_key)
        assert not (tmp_path / "users.toml").exists()

        replacement = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key="host-owned-users-integrity-key-v2",
            allow_single_user=True,
        )
        replacement.initialize(verified_admin.name, verified_admin.public_key)

        # Only the new external root is authoritative afterwards, and the
        # single-user shape plus admin identity survived the rotation.
        with pytest.raises(UsersTamperError):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        reloaded = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key="host-owned-users-integrity-key-v2",
        )
        assert reloaded.admin().name == "solo-admin"
        assert len(reloaded.users()) == 1
        on_disk = (tmp_path / "users.toml").read_text()
        assert _TRUSTED_SIGNING_KEY not in on_disk
        assert "host-owned-users-integrity-key-v2" not in on_disk

    def test_unsigned_single_line_fails_closed(self, tmp_path: Path) -> None:

        (tmp_path / "users.toml").write_text('[[users]] name = "eve"')

        with pytest.raises(UsersTamperError, match="Missing content"):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)

    def test_empty_external_trust_root_is_rejected(self, tmp_path: Path) -> None:
        from maistro.privilege import UsersTrustRootError

        with pytest.raises(UsersTrustRootError, match="external"):
            UsersStore(data_dir=str(tmp_path), trusted_signing_key="")


class TestMandatoryTwoUsers:
    """AC: Setup wizard cannot complete with fewer than two users."""

    def test_refuses_single_user_init(self, tmp_path: Path) -> None:

        store = UsersStore(data_dir=str(tmp_path), trusted_signing_key=_TRUSTED_SIGNING_KEY)
        with pytest.raises(InsufficientUsersError):
            store.initialize(
                admin_name="alice",
                admin_public_key="pk_admin",
            )

    def test_no_single_user_env_override(self, tmp_path: Path) -> None:

        store = UsersStore(
            data_dir=str(tmp_path),
            trusted_signing_key=_TRUSTED_SIGNING_KEY,
            allow_single_user=False,
        )
        with pytest.raises(InsufficientUsersError):
            store.initialize(
                admin_name="alice",
                admin_public_key="pk_admin",
            )


class TestElevationFlow:
    """AC: User proposes -> admin signs -> operation proceeds; under 30s."""

    def test_elevation_grant_and_use(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="Need to run diagnostics",
        )
        token = guard.propose_elevation(request)
        grant = guard.admin_sign_elevation(token, admin_key="pk_admin")

        assert grant.is_valid
        assert grant.scope == "shell:execute"

    def test_elevation_rejected_by_wrong_admin(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="sneaky",
        )
        token = guard.propose_elevation(request)
        with pytest.raises(ElevationDeniedError):
            guard.admin_sign_elevation(token, admin_key="pk_wrong_admin")


class TestTimeBoxedDelegation:
    """AC: Admin grants 15-min scope; auto-revokes at expiry."""

    def test_delegation_expires(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="Quick task",
        )
        token = guard.propose_elevation(request)
        grant = guard.admin_sign_elevation(
            token,
            admin_key="pk_admin",
            ttl_seconds=0,
        )

        assert not grant.is_valid
        assert grant.expiry_reason == "expired"


class TestAdminKeyRotation:
    """AC: Admin key rotation invalidates all active elevation grants."""

    def test_rotation_revokes_all_grants(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin_v1",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="test",
        )
        token = guard.propose_elevation(request)
        grant = guard.admin_sign_elevation(token, admin_key="pk_admin_v1")
        assert grant.is_valid

        guard.rotate_admin_key(
            old_key="pk_admin_v1",
            new_key="pk_admin_v2",
        )

        with pytest.raises(Exception, match="GRANT_KEY_MISMATCH"):
            grant.validate()


class TestPolicyVCs:
    """AC: Admin signs standing policy; auditable + revocable."""

    def test_create_and_check_policy(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        policy_id = guard.create_policy(
            admin_key="pk_admin",
            user_public_key="pk_user",
            scope="file:read:/data/*",
            description="User can read data files",
        )

        assert guard.policy_allows(
            policy_id=policy_id,
            user_public_key="pk_user",
            action="file:read:/data/report.csv",
        )

    def test_revoke_policy(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        policy_id = guard.create_policy(
            admin_key="pk_admin",
            user_public_key="pk_user",
            scope="file:read:/data/*",
            description="Temporary access",
        )

        guard.revoke_policy(policy_id, admin_key="pk_admin")
        assert not guard.policy_allows(
            policy_id=policy_id,
            user_public_key="pk_user",
            action="file:read:/data/report.csv",
        )


class TestAuditLog:
    """AC: Audit log records every elevation as signed VC."""

    def test_elevation_grant_recorded(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="test",
        )
        token = guard.propose_elevation(request)
        guard.admin_sign_elevation(token, admin_key="pk_admin")

        entries = guard.audit_log()
        assert len(entries) >= 1
        grant_entries = [e for e in entries if e["action"] == "elevation_granted"]
        assert len(grant_entries) >= 1
        assert grant_entries[0]["scope"] == "shell:execute"
        assert "signature" in grant_entries[0]


class TestAdminOnlyTools:
    """AC: Admin-only tools reject user-keyed envelopes."""

    def test_user_cannot_access_admin_tool(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        assert guard.can_perform("pk_admin", "admin:settings:write")
        assert not guard.can_perform("pk_user", "admin:settings:write")

    def test_heartbeat_runs_as_user(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        heartbeat_credential = guard.identity_for_subsystem("heartbeat")
        assert heartbeat_credential.role == "user"
        assert heartbeat_credential.public_key == "pk_user"


class TestAdminKeyConstantTimeCompare:
    """M1: admin-key comparisons must use secret_equal, not `!=`."""

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_admin_key_comparisons_are_constant_time(self) -> None:
        import inspect

        import maistro.privilege

        source = inspect.getsource(maistro.privilege)
        assert "!= self._admin_key" not in source
        assert source.count("secret_equal(") >= 4

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_elevation_grant_repr_hides_admin_key(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="test",
        )
        token = guard.propose_elevation(request)
        grant = guard.admin_sign_elevation(token, admin_key="pk_admin")

        rendered = repr(grant)
        assert "pk_admin" not in rendered
        assert grant.admin_key == "pk_admin"
        assert "shell:execute" in rendered
        assert "pk_user" in rendered

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_policy_repr_hides_admin_key(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        policy_id = guard.create_policy(
            admin_key="pk_admin",
            user_public_key="pk_user",
            scope="file:read:/data/*",
            description="User can read data files",
        )

        policy = next(p for p in guard._policies if p.policy_id == policy_id)
        rendered = repr(policy)
        assert "pk_admin" not in rendered
        assert policy.admin_key == "pk_admin"
        assert "file:read:/data/*" in rendered
        assert "pk_user" in rendered

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_wrong_admin_key_still_denied_after_constant_time_swap(self, tmp_path: Path) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize(
            admin_public_key="pk_admin",
            user_public_key="pk_user",
        )

        request = ElevationRequest(
            user_public_key="pk_user",
            scope="shell:execute",
            justification="test",
        )
        token = guard.propose_elevation(request)

        with pytest.raises(ElevationDeniedError):
            guard.admin_sign_elevation(token, admin_key="pk_wrong")
        grant = guard.admin_sign_elevation(token, admin_key="pk_admin")
        assert grant.is_valid

        with pytest.raises(ElevationDeniedError):
            guard.rotate_admin_key(old_key="pk_wrong", new_key="pk_admin_v2")
        guard.rotate_admin_key(old_key="pk_admin", new_key="pk_admin_v2")

        with pytest.raises(ElevationDeniedError):
            guard.create_policy(
                admin_key="pk_wrong",
                user_public_key="pk_user",
                scope="file:read:/data/*",
                description="should be denied",
            )
        policy_id = guard.create_policy(
            admin_key="pk_admin_v2",
            user_public_key="pk_user",
            scope="file:read:/data/*",
            description="should succeed",
        )

        with pytest.raises(ElevationDeniedError):
            guard.revoke_policy(policy_id, admin_key="pk_wrong")
        guard.revoke_policy(policy_id, admin_key="pk_admin_v2")
        assert not guard.policy_allows(
            policy_id=policy_id,
            user_public_key="pk_user",
            action="file:read:/data/report.csv",
        )


class TestPrivilegeMutationHardening:
    def test_user_info_is_frozen_and_users_store_edge_cases(self, tmp_path: Path) -> None:

        from maistro.privilege import (
            InsufficientUsersError,
            UsersStore,
            UsersTamperError,
        )

        info = UserInfo("alice", "pk_a", "admin")
        with pytest.raises(FrozenInstanceError):
            info.name = "mallory"  # type: ignore[misc]

        # Non-existent data_dir is created on initialize; partial user args fail closed.
        nested = tmp_path / "nested" / "store"
        store = UsersStore(data_dir=nested, trusted_signing_key=_TRUSTED_SIGNING_KEY)
        with pytest.raises(InsufficientUsersError):
            store.initialize("alice", "pk_a", user_name="bob", user_public_key=None)
        with pytest.raises(InsufficientUsersError):
            store.initialize("alice", "pk_a", user_name=None, user_public_key="pk_b")
        store.initialize("alice", "pk_a", "bob", "pk_b")
        assert (nested / "users.toml").is_file()
        assert store.admin() == UserInfo("alice", "pk_a", "admin")
        assert store.user_by_public_key("pk_b") == UserInfo("bob", "pk_b", "user")

        # Missing signature prefix on multi-line file fails closed.
        bad_sig_dir = tmp_path / "bad_sig"
        bad_sig_dir.mkdir()
        (bad_sig_dir / "users.toml").write_text('not-a-sig\n[[users]]\nname = "a"\n')
        with pytest.raises(UsersTamperError, match="Missing signature"):
            UsersStore(data_dir=bad_sig_dir, trusted_signing_key=_TRUSTED_SIGNING_KEY)

        # Signed file with no admin user raises RuntimeError on admin().
        no_admin_dir = tmp_path / "no_admin"
        no_admin_dir.mkdir()
        body = '[[users]]\nname = "bob"\npublic_key = "pk_b"\nrole = "user"\n'
        sig = _sign(body, _TRUSTED_SIGNING_KEY)
        (no_admin_dir / "users.toml").write_text(f"# sig: {sig}\n{body}")
        no_admin_store = UsersStore(data_dir=no_admin_dir, trusted_signing_key=_TRUSTED_SIGNING_KEY)
        with pytest.raises(RuntimeError, match="No admin user found"):
            no_admin_store.admin()

    def test_elevation_grant_ttl_boundaries_revocation_and_audit_copy(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = 1000.0
        monkeypatch.setattr(priv_mod.time, "monotonic", lambda: now)

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize("pk_admin", "pk_user")

        req = ElevationRequest(user_public_key="pk_user", scope="shell:exec", justification="diag")
        tok1 = guard.propose_elevation(req)
        tok2 = guard.propose_elevation(req)
        assert len(tok1) == 16
        assert tok1 != tok2

        grant = guard.admin_sign_elevation(tok1, admin_key="pk_admin")
        assert grant.ttl_seconds == 900.0
        assert grant._admin_key_version == 0
        assert grant.is_valid is True
        assert grant.expiry_reason == ""
        grant.validate()

        # Token is single-use; unknown/reused token denied.
        with pytest.raises(ElevationDeniedError, match="Unknown or expired"):
            guard.admin_sign_elevation(tok1, admin_key="pk_admin")
        with pytest.raises(ElevationDeniedError, match="Unknown or expired"):
            guard.admin_sign_elevation("nonexistent", admin_key="pk_admin")

        # Audit entry carries exact fields and audit_log() returns a defensive copy.
        entries = guard.audit_log()
        assert len(entries) == 1
        assert entries[0]["user_public_key"] == "pk_user"
        assert entries[0]["justification"] == "diag"
        assert entries[0]["signature"] == _sign("shell:exec:pk_user", "pk_admin")
        entries.clear()
        assert len(guard.audit_log()) == 1

        # Exact TTL boundary (elapsed == ttl_seconds) is still valid; > ttl_seconds expires.
        now = 1900.0
        assert grant.is_valid is True
        assert grant.expiry_reason == ""
        grant.validate()

        now = 1900.001
        assert grant.is_valid is False
        assert grant.expiry_reason == "expired"
        with pytest.raises(GrantKeyMismatchError, match="grant expired"):
            grant.validate()

        # Rotation increments key version by 1 and revokes both grants and policies.
        now = 2000.0
        grant2 = guard.admin_sign_elevation(tok2, admin_key="pk_admin", ttl_seconds=60.0)
        pol_a = guard.create_policy("pk_admin", "pk_user", "file:read:/a/*", "read a")
        pol_b = guard.create_policy("pk_admin", "pk_user", "file:read:/b/*", "read b")
        assert len(pol_a) == 16 and pol_a != pol_b
        assert guard.policy_allows(pol_a, "pk_user", "file:read:/a/1") is True
        assert guard.policy_allows(pol_a, "pk_other", "file:read:/a/1") is False
        assert guard.policy_allows(pol_a, "pk_user", "file:write:/a/1") is False
        assert guard.policy_allows("unknown", "pk_user", "file:read:/a/1") is False

        # Revoking one policy does not revoke the other.
        guard.revoke_policy(pol_a, admin_key="pk_admin")
        assert guard.policy_allows(pol_a, "pk_user", "file:read:/a/1") is False
        assert guard.policy_allows(pol_b, "pk_user", "file:read:/b/1") is True

        # Admin key rotation revokes remaining grants & policies and bumps version by 1.
        guard.rotate_admin_key("pk_admin", "pk_admin_v2")
        assert grant2.is_valid is False
        assert grant2.expiry_reason == "revoked"
        with pytest.raises(GrantKeyMismatchError, match="grant revoked"):
            grant2.validate()
        assert guard.policy_allows(pol_b, "pk_user", "file:read:/b/1") is False

        tok3 = guard.propose_elevation(req)
        grant3 = guard.admin_sign_elevation(tok3, admin_key="pk_admin_v2")
        assert grant3._admin_key_version == 1

    def test_every_admin_tool_is_blocked_for_user_and_allowed_for_non_admin_action(
        self, tmp_path: Path
    ) -> None:

        guard = PrivilegeGuard(data_dir=str(tmp_path))
        guard.initialize("pk_admin", "pk_user")
        for tool in (
            "admin:settings:write",
            "admin:users:manage",
            "admin:keys:rotate",
            "admin:audit:read",
            "admin:plugins:install",
        ):
            assert guard.can_perform("pk_admin", tool) is True
            assert guard.can_perform("pk_user", tool) is False
        assert guard.can_perform("pk_user", "chat:send") is True

    def test_dataclass_defaults_ttl_sub_zero_and_modulo_separation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        grant_default = ElevationGrant(
            scope="s",
            user_public_key="u",
            admin_key="a",
            created_at=100.0,
            ttl_seconds=10.0,
        )
        assert grant_default._admin_key_version == 0
        pol_default = _Policy("p1", "a", "u", "s", "d")
        assert pol_default.admin_key_version == 0

        now = 100.0
        monkeypatch.setattr(priv_mod.time, "monotonic", lambda: now)

        # ttl_seconds in (0, 1) must be valid (kills `<= 0` -> `<= 1`).
        g_half = ElevationGrant("s", "u", "a", created_at=100.0, ttl_seconds=0.5)
        assert g_half.is_valid is True
        assert g_half.expiry_reason == ""
        g_half.validate()

        # ttl_seconds == 0 with elapsed == 0 must be expired (kills `<= 0` -> `< 0`).
        g_zero = ElevationGrant("s", "u", "a", created_at=100.0, ttl_seconds=0.0)
        assert g_zero.is_valid is False
        assert g_zero.expiry_reason == "expired"
        with pytest.raises(GrantKeyMismatchError, match="grant expired"):
            g_zero.validate()

        # ttl_seconds == -0.5 with created_at > now (elapsed == -1.0 <= -0.5) still expired
        # (kills `<= 0` -> `== 0` and `<= -1`).
        g_neg = ElevationGrant("s", "u", "a", created_at=101.0, ttl_seconds=-0.5)
        assert g_neg.is_valid is False
        assert g_neg.expiry_reason == "expired"
        with pytest.raises(GrantKeyMismatchError, match="grant expired"):
            g_neg.validate()

        # Separate `now - created_at` from `now % created_at`:
        # 210 - 100 = 110 > 50 (expired), whereas 210 % 100 = 10 <= 50 (would look valid).
        now = 210.0
        g_mod = ElevationGrant("s", "u", "a", created_at=100.0, ttl_seconds=50.0)
        assert g_mod.is_valid is False
        assert g_mod.expiry_reason == "expired"
        with pytest.raises(GrantKeyMismatchError, match="grant expired"):
            g_mod.validate()

    def test_users_store_load_caching_and_parser_boundaries(self, tmp_path: Path) -> None:
        # After initialize(), _loaded=True prevents re-reading disk on subsequent calls.
        d1 = tmp_path / "cached_init"
        s1 = UsersStore(data_dir=d1, trusted_signing_key=_TRUSTED_SIGNING_KEY)
        s1.initialize("alice", "pk_z_admin", "bob", "pk_a_user")
        (d1 / "users.toml").write_text("tampered")
        assert s1.admin().name == "alice"

        # After __init__ loads an existing file, _loaded=True also caches in memory.
        d2 = tmp_path / "cached_load"
        UsersStore(data_dir=d2, trusted_signing_key=_TRUSTED_SIGNING_KEY).initialize(
            "alice", "pk_z_admin", "bob", "pk_a_user"
        )
        s2 = UsersStore(data_dir=d2, trusted_signing_key=_TRUSTED_SIGNING_KEY)
        (d2 / "users.toml").write_text("tampered")
        assert s2.admin().name == "alice"
        # First entry has public_key="pk_z_admin" > "pk_a_user": kills `==` -> `>=`.
        assert s2.user_by_public_key("pk_a_user").name == "bob"

        # Blank line inside a block kills `== "[[users]]"` -> `<` / `<=`;
        # '=' inside base64 public_key kills `split("=", 1)` -> `split("=", 2)`;
        # role "a_guest" (< "admin") before admin kills `u.role == "admin"` -> `<= "admin"`.
        d3 = tmp_path / "parse_edges"
        d3.mkdir()
        body = (
            "[[users]]\n"
            'name = "guest"\n'
            "\n"
            'public_key = "pk_guest==1"\n'
            'role = "a_guest"\n'
            "[[users]]\n"
            'name = "chief"\n'
            'public_key = "pk_chief==2"\n'
            'role = "admin"\n'
        )
        sig = _sign(body, _TRUSTED_SIGNING_KEY)
        (d3 / "users.toml").write_text(f"# sig: {sig}\n{body}")
        s3 = UsersStore(data_dir=d3, trusted_signing_key=_TRUSTED_SIGNING_KEY)
        assert s3.admin() == UserInfo("chief", "pk_chief==2", "admin")
        assert s3.user_by_public_key("pk_guest==1") == UserInfo("guest", "pk_guest==1", "a_guest")

    def test_guard_init_state_entropy_size_and_policy_value_equality(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sizes: list[int] = []
        real_urandom = priv_mod.os.urandom

        def spy_urandom(n: int) -> bytes:
            sizes.append(n)
            return real_urandom(n)

        monkeypatch.setattr(priv_mod.os, "urandom", spy_urandom)

        user_key = "pk-user-1"
        guard = PrivilegeGuard(data_dir=str(tmp_path))
        assert guard._admin_key_version == 0
        assert guard._initialized is False
        guard.initialize("pk_admin", user_key)
        assert guard._initialized is True

        req = ElevationRequest(user_key, "shell:exec", "why")
        guard.propose_elevation(req)
        pol_id = guard.create_policy("pk_admin", user_key, "file:read:/x/*", "desc")
        assert sizes == [32, 32]

        # Non-interned equal strings kill `==` -> `is`; lexicographically larger user key
        # kills `p.user_public_key == user_public_key` -> `<=`.
        pol_copy = "".join(list(pol_id))
        user_copy = "".join(list(user_key))
        assert id(pol_copy) != id(pol_id)
        assert id(user_copy) != id(user_key)
        assert guard.policy_allows(pol_copy, user_copy, "file:read:/x/1") is True
        assert guard.policy_allows(pol_copy, "pk-zzz-9", "file:read:/x/1") is False
        # Lexicographically smaller policy_id kills `p.policy_id == policy_id` -> `>=`.
        assert guard.policy_allows("0000000000000000", user_copy, "file:read:/x/1") is False
        # Revoking a lexicographically larger non-existent policy_id kills `==` -> `<=`.
        guard.revoke_policy("zzzzzzzzzzzzzzzz", admin_key="pk_admin")
        assert guard.policy_allows(pol_copy, user_copy, "file:read:/x/1") is True

        guard.revoke_policy(pol_copy, admin_key="pk_admin")
        assert guard.policy_allows(pol_copy, user_copy, "file:read:/x/1") is False
