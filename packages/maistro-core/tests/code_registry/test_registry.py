"""Tests for the code registry's resolve/compatible/signature core (SPEC-257 / ADR-069)."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from maistro.code_registry.registry import CodeRegistry
from maistro.code_registry.types import (
    CodeEntry,
    CodeEntryConflict,
    CodeKind,
    CodeRefUnresolved,
    InvalidSignature,
)
from maistro.code_registry.verify import Ed25519Verifier


def _make_signed_entry(
    *, name: str = "my_compensator", version: str = "1.0.0", signer: Ed25519PrivateKey
) -> CodeEntry:
    code_sha256 = hashlib.sha256(b"body").hexdigest()
    payload = f"{name}@{version}:{CodeKind.COMPENSATOR.value}:{code_sha256}".encode()
    signature = signer.sign(payload)
    return CodeEntry(
        name=name,
        version=version,
        kind=CodeKind.COMPENSATOR,
        code_sha256=code_sha256,
        signature=signature,
    )


class TestEd25519Verifier:
    def test_verifies_valid_signature(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes_raw()
        verifier = Ed25519Verifier(public_key)
        message = b"hello"
        signature = private_key.sign(message)
        assert verifier.verify(message, signature) is True

    def test_rejects_tampered_message(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        public_key = private_key.public_key().public_bytes_raw()
        verifier = Ed25519Verifier(public_key)
        signature = private_key.sign(b"hello")
        assert verifier.verify(b"goodbye", signature) is False

    def test_rejects_wrong_key(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        other_key = Ed25519PrivateKey.generate()
        verifier = Ed25519Verifier(other_key.public_key().public_bytes_raw())
        signature = private_key.sign(b"hello")
        assert verifier.verify(b"hello", signature) is False


class TestRegisterAndResolve:
    def test_register_then_resolve_exact_match(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        verifier = Ed25519Verifier(private_key.public_key().public_bytes_raw())
        entry = _make_signed_entry(signer=private_key)

        registry = CodeRegistry()
        registry.register(entry, verifier=verifier)

        resolved = registry.resolve("my_compensator@1.0.0")
        assert resolved == entry

    def test_resolve_unversioned_ref_raises(self) -> None:
        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.resolve("my_compensator")

    def test_resolve_unknown_ref_raises(self) -> None:
        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.resolve("nonexistent@1.0.0")

    def test_register_rejects_invalid_signature(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        wrong_key = Ed25519PrivateKey.generate()
        verifier = Ed25519Verifier(wrong_key.public_key().public_bytes_raw())
        entry = _make_signed_entry(signer=private_key)

        registry = CodeRegistry()
        with pytest.raises(InvalidSignature):
            registry.register(entry, verifier=verifier)

        with pytest.raises(CodeRefUnresolved):
            registry.resolve("my_compensator@1.0.0")

    def test_register_rejects_unversioned_entry(self) -> None:
        private_key = Ed25519PrivateKey.generate()
        verifier = Ed25519Verifier(private_key.public_key().public_bytes_raw())
        entry = _make_signed_entry(version="", signer=private_key)

        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.register(entry, verifier=verifier)

    def test_register_without_a_verifier_raises(self) -> None:
        # Signed code only enters the registry through a verifier: with none
        # configured there is nothing that could vouch for the body.
        signer = Ed25519PrivateKey.generate()
        entry = _make_signed_entry(signer=signer)

        registry = CodeRegistry()
        with pytest.raises(InvalidSignature):
            registry.register(entry)

        with pytest.raises(CodeRefUnresolved):
            registry.resolve("my_compensator@1.0.0")


def test_resolve_rechecks_signature_after_registration() -> None:
    class RotatingVerifier:
        valid = True

        def verify(self, message: bytes, signature: bytes) -> bool:
            return self.valid

    signer = Ed25519PrivateKey.generate()
    entry = _make_signed_entry(signer=signer)
    verifier = RotatingVerifier()
    registry = CodeRegistry()
    registry.register(entry, verifier=verifier)
    verifier.valid = False
    with pytest.raises(InvalidSignature):
        registry.resolve("my_compensator@1.0.0")


def test_register_does_not_replace_an_existing_ref() -> None:
    signer = Ed25519PrivateKey.generate()
    verifier = Ed25519Verifier(signer.public_key().public_bytes_raw())
    registry = CodeRegistry()
    entry = _make_signed_entry(signer=signer)
    registry.register(entry, verifier=verifier)
    changed_hash = hashlib.sha256(b"changed").hexdigest()
    replacement = replace(
        entry,
        code_sha256=changed_hash,
        signature=signer.sign(
            f"{entry.name}@{entry.version}:{entry.kind.value}:{changed_hash}".encode()
        ),
    )
    with pytest.raises(CodeEntryConflict, match="already registered"):
        registry.register(replacement, verifier=verifier)


def test_register_rejects_kind_relabel_with_stale_signature() -> None:
    """A signature vouches for the kind: relabeling an entry into a kind whose
    ``code.invoke.<kind>`` action the principal holds must invalidate the
    original signature (P1 review finding on #59)."""
    signer = Ed25519PrivateKey.generate()
    verifier = Ed25519Verifier(signer.public_key().public_bytes_raw())
    registry = CodeRegistry()
    entry = _make_signed_entry(signer=signer)  # signed as COMPENSATOR
    relabeled = replace(entry, kind=CodeKind.MERGE_RESOLVER)
    with pytest.raises(InvalidSignature, match="invalid signature"):
        registry.register(relabeled, verifier=verifier)
    with pytest.raises(CodeRefUnresolved):
        registry.resolve("my_compensator@1.0.0")


def test_signing_payload_binds_kind() -> None:
    entry = CodeEntry(
        name="n", version="1.0.0", kind=CodeKind.DYNAMIC_GATE, code_sha256="h", signature=b""
    )
    assert CodeRegistry.signing_payload(entry) == b"n@1.0.0:dynamic_gate:h"


class TestCompatible:
    def test_same_major_minor_bump_compatible(self) -> None:
        registry = CodeRegistry()
        assert registry.compatible("name@2.1.0", "name@2.9.0") is True

    def test_major_bump_incompatible(self) -> None:
        registry = CodeRegistry()
        assert registry.compatible("name@2.1.0", "name@3.0.0") is False

    def test_identical_version_compatible(self) -> None:
        registry = CodeRegistry()
        assert registry.compatible("name@1.0.0", "name@1.0.0") is True

    def test_malformed_base_ref_raises(self) -> None:
        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.compatible("name", "name@2.0.0")

    def test_malformed_overlay_ref_raises(self) -> None:
        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.compatible("name@2.0.0", "name")

    def test_non_semver_version_raises(self) -> None:
        registry = CodeRegistry()
        with pytest.raises(CodeRefUnresolved):
            registry.compatible("name@not-a-version", "name@2.0.0")

    def test_code_registry_mutation_contracts(self) -> None:
        signer = Ed25519PrivateKey.generate()
        verifier = Ed25519Verifier(signer.public_key().public_bytes_raw())
        entry = _make_signed_entry(signer=signer)

        # L36 & L60: keyword-only verifier on __init__ and register
        with pytest.raises(TypeError):
            CodeRegistry(verifier)  # type: ignore[misc]
        registry = CodeRegistry()
        with pytest.raises(TypeError):
            registry.register(entry, verifier)  # type: ignore[misc]

        # L41 (@staticmethod) & L55 (@classmethod)
        assert registry.signing_payload(entry) == CodeRegistry.signing_payload(entry)
        CodeRegistry._verify(entry, verifier)

        # L69 (existing != entry vs is not): idempotent re-register of equal distinct copy succeeds
        registry.register(entry, verifier=verifier)
        duplicate_copy = replace(entry)
        assert duplicate_copy is not entry
        registry.register(duplicate_copy, verifier=verifier)

        # L95 (base_major == overlay_major): kills Eq_GtE (3 > 2) and Eq_Is (1000 outside small-int cache)
        assert registry.compatible("name@3.0.0", "name@2.0.0") is False
        assert registry.compatible("name@1000.0.0", "name@1000.1.0") is True
