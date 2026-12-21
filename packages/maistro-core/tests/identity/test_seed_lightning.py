"""Lightning node/wallet derivation paths in the ADR-021 seed hierarchy (#3075).

Slice `lightning-seed-derivation-path` of epic #2888: the Lightning compartment
lives under BIP32 purpose 1017' (the purpose LND uses for Lightning-specific
keys) with Bitcoin coin type 0', so it is disjoint from the BIP44 wallet
purposes (44') and the project identity namespace (m/44'/9000'). Per-principal
keys are a hardened account-level partition: principal p derives its node key
at ``m/1017'/0'/{p}'`` and its hot wallet at ``m/1017'/0'/{1000 + p}'``.
Per-principal indexing is derivation structure only — it never couples keys to
authority or balance (that is epic B, #2889).
"""

from __future__ import annotations

import pytest

bip_utils = pytest.importorskip("bip_utils")

from maistro.identity import PATHS, ConductorSeed  # noqa: E402
from maistro.identity._crypto import (  # noqa: E402
    CURVE_ED25519,
    CURVE_SECP256K1,
    lightning_node_path,
    lightning_wallet_path,
)

# The named paths that predate the Lightning amendment must stay byte-identical:
# the amendment is purely additive and existing deployments derive the same keys.
_PREEXISTING_PATHS = {
    "signing": "m/0'",
    "bitcoin_cold": "m/44'/0'/0'",
    "bitcoin_hot": "m/44'/0'/1'",
    "evm_cold": "m/44'/60'/0'",
    "evm_hot": "m/44'/60'/1'",
    "solana_cold": "m/44'/501'/0'",
    "identity": "m/44'/9000'/0'",
}

_LIGHTNING_NAMES = {"lightning_node", "lightning_hot"}


def test_existing_paths_byte_identical_and_amendment_is_additive() -> None:
    for name, path in _PREEXISTING_PATHS.items():
        assert PATHS[name] == path, f"{name} moved: {PATHS[name]!r} != {path!r}"
    assert set(PATHS) - set(_PREEXISTING_PATHS) == _LIGHTNING_NAMES


def test_lightning_node_named_path_returns_stable_secp256k1_key() -> None:
    seed = ConductorSeed.generate()
    key = seed.derive_named("lightning_node")
    assert key.path == PATHS["lightning_node"]
    assert key.curve == CURVE_SECP256K1
    # SEC1 compressed public key: 0x02/0x03 parity prefix + 32-byte X.
    assert len(key.public_key) == 33
    assert key.public_key[0] in (0x02, 0x03)
    # Stable: re-deriving from the same seed must return identical material.
    assert seed.public_key(PATHS["lightning_node"]) == key.public_key


def test_lightning_hot_named_path_returns_stable_secp256k1_key() -> None:
    seed = ConductorSeed.generate()
    key = seed.derive_named("lightning_hot")
    assert key.path == PATHS["lightning_hot"]
    assert key.curve == CURVE_SECP256K1
    assert len(key.public_key) == 33
    assert key.public_key[0] in (0x02, 0x03)


def test_lightning_keys_deterministic_across_recovery() -> None:
    """ADR-021 recovery AC mirrored at the Lightning paths: same mnemonic ->
    same keys across reinstall/recovery, at named and per-principal paths."""
    seed = ConductorSeed.generate()
    words = seed.mnemonic_words()
    restored = ConductorSeed.from_mnemonic(words)

    paths = [
        PATHS["lightning_node"],
        PATHS["lightning_hot"],
        lightning_node_path(1),
        lightning_node_path(2),
        lightning_wallet_path(1),
        lightning_wallet_path(2),
    ]
    for path in paths:
        assert seed.public_key(path) == restored.public_key(path), path


def test_lightning_compartments_stay_disjoint() -> None:
    """Node identity, hot wallet, identity anchor and Bitcoin wallet must never
    share key material — the whole point of the compartmented hierarchy."""
    seed = ConductorSeed.generate()
    keys = {name: seed.derive_named(name).public_key for name in PATHS}
    for a_name, a_key in keys.items():
        for b_name, b_key in keys.items():
            if a_name != b_name:
                assert a_key != b_key, f"{a_name} and {b_name} share key material"
    other = ConductorSeed.generate()
    assert other.derive_named("lightning_node").public_key != keys["lightning_node"]


@pytest.mark.parametrize(
    "path",
    [
        "m/1017'/0'/0'",
        "m/1017'/0'/1000'",
        # Testnet/signet Bitcoin coin type under the Lightning purpose is still
        # a Lightning key: the whole purpose routes to secp256k1.
        "m/1017'/1'/0'",
        # bip_utils accepts lowercase 'h' as a hardened marker; the classifier
        # must agree with the deriver for the h form too.
        "m/1017h/0h/0h",
    ],
)
def test_lightning_purpose_routes_to_secp256k1(path: str) -> None:
    seed = ConductorSeed.generate()
    key = seed.derive(path)
    assert key.curve == CURVE_SECP256K1, path
    assert len(key.public_key) == 33
    # The Ed25519 identity-signing API must refuse every Lightning path, so
    # wallet material can never be produced through the signing door.
    with pytest.raises(ValueError, match="secp256k1"):
        seed.sign(path, b"msg")
    with pytest.raises(ValueError, match="secp256k1"):
        seed.verify(path, b"msg", b"\x00" * 64)


def test_lightning_purpose_does_not_leak_into_other_purposes() -> None:
    """Only m/1017'/... routes to secp256k1 via the Lightning rule; near-miss
    purposes (10', 99') and the project identity namespace stay Ed25519."""
    assert _curve("m/10'/0'") == CURVE_ED25519
    assert _curve("m/99'/0'") == CURVE_ED25519
    assert _curve("m/44'/9000'/0'") == CURVE_ED25519
    assert _curve("m/44'/0'/0'") == CURVE_SECP256K1


def _curve(path: str) -> str:
    seed = ConductorSeed.generate()
    return seed.derive(path).curve


def test_principal_zero_matches_named_paths() -> None:
    assert lightning_node_path(0) == PATHS["lightning_node"]
    assert lightning_wallet_path(0) == PATHS["lightning_hot"]


def test_per_principal_partition_is_collision_free() -> None:
    """Node slots (accounts 0..999) and wallet slots (accounts 1000..1999) can
    never collide, and distinct principals never share a path."""
    node_paths = {lightning_node_path(p) for p in range(1000)}
    wallet_paths = {lightning_wallet_path(p) for p in range(1000)}
    assert len(node_paths) == 1000
    assert len(wallet_paths) == 1000
    assert node_paths.isdisjoint(wallet_paths)
    for path in node_paths | wallet_paths:
        parts = path.split("/")
        assert parts[0] == "m" and parts[1] == "1017'" and parts[2] == "0'"
        assert parts[3].endswith("'")  # hardened account = principal slot


def test_per_principal_keys_distinct_and_deterministic() -> None:
    seed = ConductorSeed.generate()
    principal_1 = seed.public_key(lightning_node_path(1))
    principal_2 = seed.public_key(lightning_node_path(2))
    assert principal_1 != principal_2
    assert principal_1 != seed.derive_named("lightning_node").public_key

    restored = ConductorSeed.from_mnemonic(seed.mnemonic_words())
    assert restored.public_key(lightning_node_path(1)) == principal_1
    assert restored.public_key(lightning_wallet_path(2)) == seed.public_key(
        lightning_wallet_path(2)
    )


@pytest.mark.parametrize("principal", [-1, 1000, 4096])
def test_per_principal_rejects_out_of_range_fail_closed(principal: int) -> None:
    """Out-of-range principals fail closed instead of silently aliasing to
    another principal's slot."""
    with pytest.raises(ValueError, match="principal"):
        lightning_node_path(principal)
    with pytest.raises(ValueError, match="principal"):
        lightning_wallet_path(principal)
