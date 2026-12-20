from __future__ import annotations

import sys

import stores
from services.identity_health import identity_health, identity_is_required


def _setup_config(*, modules: list[str], did: str | None, persisted: bool) -> dict:
    return {
        "optional_modules": modules,
        "user_did": did,
        "identity_persisted": persisted,
    }


def _identity_fixture() -> tuple[str, str]:
    from maistro.identity import ConductorSeed

    seed = ConductorSeed.generate()
    did = seed.did_key()
    mnemonic = " ".join(seed.mnemonic_words())
    seed.zero()
    return did, mnemonic


def _patch_identity_vault(monkeypatch, *, mnemonic: str | None = None, error=None) -> None:
    import maistro.vault as vault_module

    class FakeVault:
        def __init__(self, **kwargs) -> None:
            pass

        def use(self, name, callback):
            if error is not None:
                raise error
            assert mnemonic is not None
            return callback(mnemonic)

    monkeypatch.setattr(vault_module, "Vault", FakeVault)


def test_identity_health_reports_disabled_profile(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(modules=[], did=None, persisted=False),
    )

    assert identity_health() == {"status": "disabled", "reason": "crypto_identity_not_enabled"}


def test_identity_health_reports_operational_provisioned_identity(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    did, mnemonic = _identity_fixture()
    _patch_identity_vault(monkeypatch, mnemonic=mnemonic)
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=did, persisted=True
        ),
    )

    assert identity_health() == {"status": "operational", "reason": "provisioned"}


def test_identity_health_rejects_missing_encrypted_seed(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    from maistro.vault import SecretMissingError

    did, _ = _identity_fixture()
    _patch_identity_vault(monkeypatch, error=SecretMissingError("missing"))
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=did, persisted=True
        ),
    )

    assert identity_health() == {"status": "misconfigured", "reason": "identity_seed_missing"}


def test_identity_health_rejects_malformed_encrypted_seed(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    did, _ = _identity_fixture()
    _patch_identity_vault(monkeypatch, mnemonic="not a valid BIP39 mnemonic")
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=did, persisted=True
        ),
    )

    assert identity_health() == {"status": "misconfigured", "reason": "identity_seed_invalid"}


def test_identity_health_rejects_seed_for_different_persisted_did(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    persisted_did, _ = _identity_fixture()
    other_did, other_mnemonic = _identity_fixture()
    assert persisted_did != other_did
    _patch_identity_vault(monkeypatch, mnemonic=other_mnemonic)
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=persisted_did, persisted=True
        ),
    )

    assert identity_health() == {
        "status": "misconfigured",
        "reason": "identity_seed_did_mismatch",
    }


def test_identity_health_reports_unavailable_vault(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    from maistro.vault import VaultUnavailableError

    did, _ = _identity_fixture()
    _patch_identity_vault(monkeypatch, error=VaultUnavailableError("cannot decrypt"))
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=did, persisted=True
        ),
    )

    assert identity_health() == {
        "status": "misconfigured",
        "reason": "identity_vault_unavailable",
    }


def test_identity_health_distinguishes_missing_runtime(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    monkeypatch.setitem(sys.modules, "maistro.identity", None)
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did="did:key:znot-used", persisted=True
        ),
    )

    assert identity_health() == {"status": "unavailable", "reason": "identity_runtime_missing"}


def test_identity_health_reports_unexpected_vault_failure_as_unavailable(
    monkeypatch,
) -> None:
    """A vault failure of an unexpected shape collapses to the same stable
    public reason as a typed VaultUnavailableError: health output is API
    surface, so neither age stderr nor a traceback may leak through it, and
    an unhandled exception here would turn the probe itself into a 500."""
    import stores
    from services.identity_health import identity_health

    did, _ = _identity_fixture()
    _patch_identity_vault(monkeypatch, error=RuntimeError("age crashed unexpectedly"))
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=did, persisted=True
        ),
    )

    assert identity_health() == {
        "status": "misconfigured",
        "reason": "identity_vault_unavailable",
    }


def test_identity_health_reports_unreadable_setup_state(monkeypatch) -> None:
    """Setup state that cannot be read at all is `misconfigured`, not a crash:
    the health endpoint must keep answering while the session store is broken,
    with a reason distinct from both `unavailable` and a merely incomplete
    setup."""
    import stores
    from services.identity_health import identity_health

    def _unreadable(key: str, default: object = None) -> object:
        raise RuntimeError("session store unreadable")

    monkeypatch.setattr(stores.sessions, "get", _unreadable)

    assert identity_health() == {
        "status": "misconfigured",
        "reason": "setup_state_unreadable",
    }


def test_identity_health_reports_invalid_provisioned_did(monkeypatch) -> None:
    """A persisted record whose DID no longer parses is misconfigured: a
    corrupted identity must never be reported as operational just because a
    record with the right shape happens to exist."""
    import stores
    from services.identity_health import identity_health

    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did="did:key:not-a-valid-key", persisted=True
        ),
    )

    assert identity_health() == {
        "status": "misconfigured",
        "reason": "invalid_provisioned_did",
    }


def test_identity_health_reports_selected_but_unprovisioned(monkeypatch) -> None:
    import stores
    from services.identity_health import identity_health

    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=None, persisted=False
        ),
    )

    assert identity_health() == {"status": "misconfigured", "reason": "identity_not_provisioned"}


def test_identity_health_did_order_type_guards_and_required_predicate(monkeypatch) -> None:
    """Kills L23 != -> >, L89 or->and & is not True -> >/</!=, and L105 and->or."""
    # L105: identity_is_required
    assert (
        identity_is_required({"status": "disabled", "reason": "crypto_identity_not_enabled"})
        is False
    )
    assert identity_is_required({"status": "misconfigured", "reason": "setup_incomplete"}) is False
    assert (
        identity_is_required({"status": "unavailable", "reason": "identity_runtime_missing"})
        is True
    )
    assert (
        identity_is_required({"status": "misconfigured", "reason": "identity_seed_missing"}) is True
    )

    # L23: deterministic both-direction DID mismatch (seed.did_key() < did AND > did)
    a_did, a_mn = _identity_fixture()
    b_did, b_mn = _identity_fixture()
    (lo_did, lo_mn), (hi_did, hi_mn) = sorted([(a_did, a_mn), (b_did, b_mn)], key=lambda x: x[0])

    _patch_identity_vault(monkeypatch, mnemonic=lo_mn)
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=hi_did, persisted=True
        ),
    )
    assert identity_health() == {
        "status": "misconfigured",
        "reason": "identity_seed_did_mismatch",
    }

    _patch_identity_vault(monkeypatch, mnemonic=hi_mn)
    monkeypatch.setattr(
        stores.sessions,
        "get",
        lambda key, default=None: _setup_config(
            modules=["crypto_identity"], did=lo_did, persisted=True
        ),
    )
    assert identity_health() == {
        "status": "misconfigured",
        "reason": "identity_seed_did_mismatch",
    }

    # L89: non-str truthy did, empty str did, and non-bool truthy identity_persisted=1 (1 == True, 1 is not True)
    for bad_cfg in (
        {"optional_modules": ["crypto_identity"], "user_did": 12345, "identity_persisted": True},
        {"optional_modules": ["crypto_identity"], "user_did": "", "identity_persisted": True},
        {"optional_modules": ["crypto_identity"], "user_did": lo_did, "identity_persisted": 1},
    ):
        monkeypatch.setattr(stores.sessions, "get", lambda key, default=None, _c=bad_cfg: _c)
        assert identity_health() == {
            "status": "misconfigured",
            "reason": "identity_not_provisioned",
        }
