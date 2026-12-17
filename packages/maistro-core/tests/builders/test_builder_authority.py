"""Signed grants for a Builder attempt (`maistro.builders.builder_authority`)."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maistro.builders.builder_authority import (
    GRANT_KEY_FILENAME,
    BuilderAuthority,
    authorize_builder,
    issue_builder_grant,
    load_or_create_grant_key,
)
from maistro.builders.builder_loop import BUILDER_TOOLS
from maistro.builders.grants import (
    GrantCostBudget,
    GrantRejectedError,
    GrantScope,
    HmacGrantSignatureVerifier,
    grant_digest,
    sign_delegation_grant,
)

KEY = b"k" * 32
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _issue(root: Path, **overrides: Any) -> Any:
    options: dict[str, Any] = {
        "key": KEY,
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "root": root,
        "worker_identity": "workshop-builder",
        "max_runtime_s": 600,
        "max_total_tokens": 50_000,
        "now": NOW,
    }
    options.update(overrides)
    return issue_builder_grant(**options)


def _authorize(grant: Any, root: Path, **overrides: Any) -> BuilderAuthority:
    options: dict[str, Any] = {
        "verifier": HmacGrantSignatureVerifier(KEY),
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "root": root,
        "now": NOW + timedelta(seconds=1),
    }
    options.update(overrides)
    return authorize_builder(grant, **options)


# -- the key -----------------------------------------------------------------


def test_the_key_is_created_once_private_and_then_reused(tmp_path: Path) -> None:
    key_dir = tmp_path / "data" / "keys"

    first = load_or_create_grant_key(key_dir)
    second = load_or_create_grant_key(key_dir)

    assert len(first) == 32
    assert first == second
    key_file = key_dir / GRANT_KEY_FILENAME
    assert key_file.read_bytes() == first
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert [path.name for path in key_dir.iterdir()] == [GRANT_KEY_FILENAME]


def test_two_folders_get_different_keys(tmp_path: Path) -> None:
    assert load_or_create_grant_key(tmp_path / "a") != load_or_create_grant_key(tmp_path / "b")


def test_losing_the_creation_race_uses_the_winners_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    winner = b"w" * 32
    real_link = os.link

    def someone_else_got_there_first(source: Any, target: Any) -> None:
        Path(target).write_bytes(winner)
        Path(target).chmod(0o600)
        real_link(source, target)

    monkeypatch.setattr(os, "link", someone_else_got_there_first)

    assert load_or_create_grant_key(tmp_path) == winner
    assert [path.name for path in tmp_path.iterdir()] == [GRANT_KEY_FILENAME]


def test_a_key_others_can_read_is_refused(tmp_path: Path) -> None:
    load_or_create_grant_key(tmp_path)
    (tmp_path / GRANT_KEY_FILENAME).chmod(0o644)

    with pytest.raises(PermissionError, match="readable by its owner only"):
        load_or_create_grant_key(tmp_path)


def test_a_short_key_file_is_refused(tmp_path: Path) -> None:
    key_file = tmp_path / GRANT_KEY_FILENAME
    key_file.write_bytes(b"short")
    key_file.chmod(0o600)

    with pytest.raises(ValueError, match="does not hold a 32-byte key"):
        load_or_create_grant_key(tmp_path)


# -- issuing and verifying ---------------------------------------------------


def test_an_issued_grant_authorizes_its_own_attempt_and_folder(tmp_path: Path) -> None:
    root = tmp_path / "work"
    root.mkdir()
    grant = _issue(root)

    authority = _authorize(grant, root)

    assert authority == BuilderAuthority(
        grant_id="builder:attempt-1",
        grant_digest=grant_digest(grant),
        allowed_tools=BUILDER_TOOLS,
        max_runtime_s=600,
        max_total_tokens=50_000,
    )
    assert grant.worker_identity == "workshop-builder"
    assert grant.lease.expires_at == NOW + timedelta(seconds=600)
    assert grant.scope.filesystem_roots == (str(root.resolve()),)


def test_a_grant_sent_as_a_plain_mapping_is_verified_the_same_way(tmp_path: Path) -> None:
    grant = _issue(tmp_path)

    authority = _authorize(grant.model_dump(mode="json"), tmp_path)

    assert authority.grant_digest == grant_digest(grant)


def test_a_folder_inside_the_granted_root_is_covered(tmp_path: Path) -> None:
    grant = _issue(tmp_path)
    inner = tmp_path / "runs" / "run-1"
    inner.mkdir(parents=True)

    assert _authorize(grant, inner).allowed_tools == BUILDER_TOOLS


def test_only_the_granted_tools_come_back_in_the_builders_own_order(tmp_path: Path) -> None:
    grant = _issue(tmp_path, allowed_tools=("finish", "launch_missiles", "read_file"))

    assert _authorize(grant, tmp_path).allowed_tools == ("read_file", "finish")


def test_a_budget_in_another_unit_sets_no_token_limit(tmp_path: Path) -> None:
    grant = _issue(tmp_path)
    in_dollars = sign_delegation_grant(
        grant.model_copy(
            update={
                "max_cost": GrantCostBudget(amount=5.0, currency_or_unit="USD"),
                "signature": None,
            }
        ),
        key=KEY,
    )

    assert _authorize(in_dollars, tmp_path).max_total_tokens is None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"signature": None}, "missing required signature"),
        ({"signature": "hmac-sha256:" + "0" * 64}, "signature verification failed"),
        ({"allowed_tools": (*BUILDER_TOOLS, "extra")}, "signature verification failed"),
        ({"max_runtime_s": 999_999}, "signature verification failed"),
        ({"run_id": "run-2"}, "signature verification failed"),
        (
            {"scope": GrantScope(filesystem_roots=("/",))},
            "signature verification failed",
        ),
    ],
)
def test_an_unsigned_or_altered_grant_is_rejected(
    tmp_path: Path, change: dict[str, Any], reason: str
) -> None:
    tampered = _issue(tmp_path).model_copy(update=change)

    with pytest.raises(GrantRejectedError, match=reason):
        _authorize(tampered, tmp_path)


def test_a_grant_signed_with_another_key_is_rejected(tmp_path: Path) -> None:
    grant = _issue(tmp_path, key=b"x" * 32)

    with pytest.raises(GrantRejectedError, match="signature verification failed"):
        _authorize(grant, tmp_path)


def test_a_grant_cannot_be_used_without_a_verifier(tmp_path: Path) -> None:
    with pytest.raises(GrantRejectedError, match="must be verified"):
        _authorize(_issue(tmp_path), tmp_path, verifier=None)


@pytest.mark.parametrize("mismatch", [{"run_id": "run-2"}, {"attempt_id": "attempt-2"}])
def test_a_valid_grant_for_another_run_or_attempt_is_rejected(
    tmp_path: Path, mismatch: dict[str, str]
) -> None:
    with pytest.raises(GrantRejectedError, match="different Run or Attempt"):
        _authorize(_issue(tmp_path), tmp_path, **mismatch)


def test_a_valid_grant_for_another_folder_is_rejected(tmp_path: Path) -> None:
    granted = tmp_path / "granted"
    other = tmp_path / "granted-but-not-really"
    granted.mkdir()
    other.mkdir()

    with pytest.raises(GrantRejectedError, match="does not cover the Builder's folder"):
        _authorize(_issue(granted), other)
    with pytest.raises(GrantRejectedError, match="does not cover the Builder's folder"):
        _authorize(_issue(granted), tmp_path)


def test_a_relative_granted_root_covers_nothing(tmp_path: Path) -> None:
    grant = _issue(tmp_path)
    relative = sign_delegation_grant(
        grant.model_copy(
            update={"scope": GrantScope(filesystem_roots=("work",)), "signature": None}
        ),
        key=KEY,
    )

    with pytest.raises(GrantRejectedError, match="does not cover the Builder's folder"):
        _authorize(relative, tmp_path)


def test_an_expired_grant_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(GrantRejectedError, match="lease expired"):
        _authorize(_issue(tmp_path), tmp_path, now=NOW + timedelta(seconds=600))


def test_a_grant_that_allows_no_builder_tool_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(GrantRejectedError, match="allows no Builder tool"):
        _authorize(_issue(tmp_path, allowed_tools=("launch_missiles",)), tmp_path)
