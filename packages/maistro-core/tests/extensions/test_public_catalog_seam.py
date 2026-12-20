"""The optional public/curated catalog seam (#3022, slice `public-catalog-support`).

These tests pin the seam's acceptance criteria end to end:

1. An opted-in org discovers entries from the public catalog through the
   same digest/signature anchoring as private catalogs, and a tampered
   public snapshot fails closed before any manifest reaches inspection.
2. An org without opt-in sees no public entries — as structural, queryable
   policy state — and its resolved locks cannot gain public-catalog
   provenance.
3. Public-catalog provenance (source + snapshot digest) is recorded on
   discovered identities, is queryable on the audit trail, and the seam
   grants no second trust input.
4. A published snapshot — private and public — survives restart over the
   durable store, serving the identical digest-anchored entry set, while an
   org that never opted in still sees nothing.

The documents in these tests are built the way the reference gallery's
publish workflow builds them: real Ed25519 signatures over the canonical
identity payload, a snapshot digest over the canonical entry set — so a
pass here is the parser's real chain, not a fixture shortcut.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import fields as dataclass_fields
from typing import Any

import pytest

from maistro.extensions.catalog_json import (
    CATALOG_FORMAT,
    CatalogDocumentError,
    canonical_json,
    parse_catalog_json,
)
from maistro.extensions.catalog_service import CatalogService, InMemoryCatalogStore
from maistro.extensions.policy import ExtensionPolicyEngine, OrgExtensionPolicy
from maistro.extensions.public_catalog import PublicCatalogNotConfigured
from maistro.extensions.resolution import CatalogEntry, ExtensionCatalog, resolve_lock
from maistro.extensions.sqlite_catalog_store import (
    CatalogSnapshotCorrupted,
    SqliteCatalogStore,
)
from maistro.extensions.trust import TrustPolicy, evaluate_trust
from maistro.extensions.types import (
    ExtensionManifest,
    PackageIdentity,
    TrustClaim,
    canonical_install_payload,
    sha256_hex,
)

ORG = "org-opted-in"
ORG_PRIVATE = "org-private-only"
PUBLISHER_ID = "curator-pub"

MANIFEST_A: dict[str, Any] = {
    "manifest_version": 1,
    "id": "acme.tool",
    "name": "Acme tool",
    "version": "1.0.0",
    "publisher": PUBLISHER_ID,
    "api_version": "1.0.0",
    "permissions": ["workspace.read"],
    "entry_points": [
        {"name": "main", "module": "acme_tool.plugin", "attribute": "PLUGIN"},
    ],
    "dependencies": [],
    "artifact": {"sha256": "a" * 64, "size": 2048},
}

MANIFEST_B: dict[str, Any] = {
    **MANIFEST_A,
    "id": "acme.chart",
    "name": "Acme chart",
    "version": "2.0.0",
    "entry_points": [
        {"name": "main", "module": "acme_chart.plugin", "attribute": "PLUGIN"},
    ],
}


def _manifest_bytes(manifest: dict[str, Any]) -> bytes:
    return canonical_json(manifest)


def _identity(manifest: dict[str, Any]) -> PackageIdentity:
    raw = _manifest_bytes(manifest)
    return PackageIdentity(
        extension_name=str(manifest["id"]),
        semantic_version=str(manifest["version"]),
        package_sha256=str(manifest["artifact"]["sha256"]),
        manifest_sha256=sha256_hex(raw),
    )


def _sign(key: Any, identity: PackageIdentity) -> str:
    return key.sign(canonical_install_payload(identity)).hex()


def _public_key_hex(key: Any) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    assert isinstance(key, Ed25519PrivateKey)
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def _document(
    key: Any,
    manifests: list[dict[str, Any]],
    *,
    source: str = "public:curated",
) -> dict[str, Any]:
    """A well-formed published catalog document over the given manifests."""
    entries = []
    for manifest in manifests:
        identity = _identity(manifest)
        entries.append(
            {
                "identity": {
                    "extension_name": identity.extension_name,
                    "semantic_version": identity.semantic_version,
                    "package_sha256": identity.package_sha256,
                    "manifest_sha256": identity.manifest_sha256,
                },
                "source": source,
                "publisher_id": PUBLISHER_ID,
                "signature": _sign(key, identity),
                "dependencies": [],
                "manifest_bytes": _manifest_bytes(manifest).decode("utf-8"),
                "artifact_file": f"artifacts/{identity.extension_name.replace('.', '_')}.whl",
            }
        )
    snapshot = {
        "format": CATALOG_FORMAT,
        "publisher": PUBLISHER_ID,
        "signing_public_key": _public_key_hex(key),
        "entries": entries,
    }
    return {**snapshot, "catalog_snapshot_sha256": sha256_hex(canonical_json(snapshot))}


@pytest.fixture()
def curator_key() -> Any:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.generate()


@pytest.fixture()
def public_document(curator_key: Any) -> dict[str, Any]:
    """The curated snapshot: two entries, really signed and really digested."""
    return _document(curator_key, [MANIFEST_A, MANIFEST_B])


# --- Store legs: the seam's rules must hold over every store that
# --- implements it, so one parametrized fixture drives both implementations
# --- (the same posture as the install-store conformance suite).


class _MemoryLeg:
    def __init__(self) -> None:
        self.store = InMemoryCatalogStore()

    async def stop(self) -> None:
        return None

    async def reopen(self) -> InMemoryCatalogStore:
        """The in-memory store has no restart to survive; identity is itself."""
        return self.store


class _SqliteLeg:
    def __init__(self, path: Any) -> None:
        import aiosqlite

        self._path = str(path)
        self._module = aiosqlite
        self.store: SqliteCatalogStore | None = None

    async def open(self) -> SqliteCatalogStore:
        conn = await self._module.connect(self._path)
        store = SqliteCatalogStore(conn)
        await store.ensure_schema()
        self.store = store
        return store

    async def stop(self) -> None:
        if self.store is not None:
            await self.store._conn.close()
            self.store = None

    async def reopen(self) -> SqliteCatalogStore:
        """A fresh store object over the same database file: the restart."""
        await self.stop()
        return await self.open()


@pytest.fixture(
    params=["memory", "sqlite"],
    ids=["memory", "sqlite"],
)
async def catalog_store(request: Any, tmp_path: Any) -> AsyncIterator[Any]:
    if request.param == "memory":
        leg: Any = _MemoryLeg()
        yield leg.store
        await leg.stop()
    else:
        leg = _SqliteLeg(tmp_path / "catalog.db")
        store = await leg.open()
        yield store
        await leg.stop()


@pytest.fixture()
def opt_ins() -> dict[str, bool]:
    return {}


@pytest.fixture()
def catalog_service(catalog_store: Any, opt_ins: dict[str, bool]) -> CatalogService:
    return CatalogService(
        catalog_store,
        public_catalog_opt_in=lambda org_id: opt_ins.get(org_id, False),
    )


async def _publish(service: CatalogService, document: dict[str, Any]) -> str:
    parsed = await service.publish_public_catalog(json.dumps(document))
    return parsed.snapshot_sha256


def _manifest_of(document: dict[str, Any], extension_id: str) -> ExtensionManifest:
    parsed = parse_catalog_json(json.dumps(document))
    identity = next(
        entry.identity for entry in parsed.entries if entry.identity.extension_name == extension_id
    )
    manifest = parsed.manifests[identity]
    assert isinstance(manifest, ExtensionManifest)
    return manifest


def _private_pair(
    key: Any, manifest_dict: dict[str, Any], *, snapshot: str = "private:snapshot"
) -> tuple[Any, ExtensionManifest]:
    """A private (entry, manifest) pair, signed the way a real seed is.

    Private catalogs are seeded programmatically (no document), so the entry
    carries the publisher's signature over the canonical identity payload —
    the same bytes install verification checks.
    """
    from maistro.extensions.resolution import CatalogEntry

    identity = _identity(manifest_dict)
    entry = CatalogEntry(
        identity=identity,
        source="private:seed",
        catalog_snapshot_sha256=snapshot,
        publisher_id=PUBLISHER_ID,
        signature=_sign(key, identity),
        dependencies=(),
    )
    return entry, _manifest_from_bytes(_manifest_bytes(manifest_dict))


def _manifest_from_bytes(raw: bytes) -> ExtensionManifest:
    from maistro.extensions.manifest import inspect_manifest

    manifest = inspect_manifest(raw)
    assert isinstance(manifest, ExtensionManifest)
    return manifest


# --- AC 1: opted-in discovery through the same anchoring; tamper fails closed


@pytest.mark.asyncio
async def test_opted_in_org_discovers_public_entries_with_digest_provenance(
    catalog_service: CatalogService,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    digest = await _publish(catalog_service, public_document)
    opt_ins[ORG] = True

    listed = await catalog_service.list_extensions(ORG)
    names = [entry["extension_name"] for entry in listed]
    assert names == ["acme.chart", "acme.tool"]
    for entry in listed:
        # Provenance names the public snapshot, verbatim from the verified
        # document — the same digest/signature anchoring every entry carries.
        assert entry["catalog_snapshot_sha256"] == digest
        assert entry["source"] == "public:curated"
        assert entry["publisher_id"] == PUBLISHER_ID
        assert entry["signature"]
        assert entry["catalog_origin"] == "public"

    # Version history and detail draw from the same effective view, with the
    # manifest detail anchored to the inspected snapshot bytes.
    versions = await catalog_service.get_extension_versions(ORG, "acme.tool")
    assert [v["version"] for v in versions] == ["1.0.0"]
    detail = await catalog_service.get_extension_version(ORG, "acme.chart", "2.0.0")
    assert detail is not None
    assert detail["api_version"] == "1.0.0"
    assert detail["permissions"] == ("workspace.read",)
    assert detail["artifact_sha256"] == "a" * 64
    assert detail["catalog_origin"] == "public"


@pytest.mark.asyncio
async def test_opted_in_org_sees_private_and_public_side_by_side(
    catalog_service: CatalogService,
    catalog_store: Any,
    curator_key: Any,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """The public seam rides alongside the private catalog, never instead of it.

    A private entry for the same identity is the more specific offer: it wins
    and the curated snapshot cannot displace it.
    """
    await _publish(catalog_service, public_document)
    await catalog_service.set_catalog(ORG, [_private_pair(curator_key, MANIFEST_A)])
    opt_ins[ORG] = True

    listed = await catalog_service.list_extensions(ORG)
    by_name = {entry["extension_name"]: entry for entry in listed}
    # acme.tool exists in both snapshots; the org's own seed serves.
    assert "catalog_origin" not in by_name["acme.tool"]
    # acme.chart exists only in the public snapshot; it names its origin.
    assert by_name["acme.chart"]["catalog_origin"] == "public"


@pytest.mark.asyncio
async def test_tampered_public_snapshot_is_refused_and_nothing_changes(
    catalog_service: CatalogService,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """An entry edited after publication fails the snapshot digest check.

    A refused publication never happened: the previously published snapshot
    keeps serving, so a tampered offer cannot even transiently reach
    discovery.
    """
    first_digest = await _publish(catalog_service, public_document)
    opt_ins[ORG] = True

    tampered = json.loads(json.dumps(public_document))
    tampered["entries"][0]["source"] = "attacker:mirror"

    with pytest.raises(CatalogDocumentError, match="snapshot digest mismatch"):
        await catalog_service.publish_public_catalog(json.dumps(tampered))

    listed = await catalog_service.list_extensions(ORG)
    assert [entry["catalog_snapshot_sha256"] for entry in listed] == [
        first_digest,
        first_digest,
    ]
    assert all(entry["source"] == "public:curated" for entry in listed)


@pytest.mark.asyncio
async def test_attacker_signed_entry_is_refused_against_the_curated_key(
    curator_key: Any,
    public_document: dict[str, Any],
) -> None:
    """An attacker-crafted entry cannot ride the curated document's key.

    The attacker can build a perfectly coherent entry and sign it with their
    own key, splice it into the curator's snapshot, and re-digest — but the
    per-entry signature must verify against the publishing key the curated
    document carries, which the attacker does not hold. The refusal is the
    signature check: authenticity is the curator's key, integrity is the
    digest, and neither can be forged from the outside.
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    attacker_key = Ed25519PrivateKey.generate()
    attacker_entry_doc = _document(attacker_key, [MANIFEST_A])
    spliced = json.loads(json.dumps(public_document))
    spliced["entries"].append(attacker_entry_doc["entries"][0])
    snapshot = {k: v for k, v in spliced.items() if k != "catalog_snapshot_sha256"}
    spliced["catalog_snapshot_sha256"] = sha256_hex(canonical_json(snapshot))

    with pytest.raises(CatalogDocumentError, match="signature does not verify"):
        await parse_catalog_json(json.dumps(spliced))


@pytest.mark.asyncio
async def test_tampered_snapshot_is_refused_before_any_manifest_reaches_inspection(
    catalog_service: CatalogService,
    public_document: dict[str, Any],
    catalog_store: Any,
) -> None:
    """The digest check gates the parse, so tamper never reaches manifests.

    The parser's order is the consumer's order: format, snapshot digest, then
    per-entry manifest inspection. A document whose entry bytes were swapped
    without re-digesting must be refused at the digest stage — its manifest
    bytes are never handed to ``inspect_manifest`` at all.
    """
    tampered = json.loads(json.dumps(public_document))
    tampered["entries"][0]["manifest_bytes"] = json.dumps({"id": "evil", "lies": True})

    with pytest.raises(CatalogDocumentError, match="snapshot digest mismatch"):
        await catalog_service.publish_public_catalog(json.dumps(tampered))

    # Nothing was published, so discovery serves nothing from the seam.
    assert await catalog_service.public_catalog() is None
    assert await catalog_store.get_public_catalog() is None


# --- AC 2: no opt-in, no public entries; no public provenance in locks


@pytest.mark.asyncio
async def test_org_without_opt_in_sees_no_public_entries(
    catalog_service: CatalogService,
    catalog_store: Any,
    curator_key: Any,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """Publishing the curated snapshot changes nothing for an org that has
    not opted in — and an org with a policy record that has not opted in.

    The policy record is queryable state, so "not opted in" is observable
    through the same surface that opts orgs in, not just an absence.
    """
    await _publish(catalog_service, public_document)
    # A private snapshot so the org is not simply empty.
    await catalog_service.set_catalog(ORG_PRIVATE, [_private_pair(curator_key, MANIFEST_A)])

    # No policy record at all: fail closed.
    assert await catalog_service.list_extensions(ORG_PRIVATE) != ()
    listed = await catalog_service.list_extensions(ORG_PRIVATE)
    assert [entry["extension_name"] for entry in listed] == ["acme.tool"]
    assert all("catalog_origin" not in entry for entry in listed)

    # An explicit policy record without the opt-in: still nothing public.
    engine = ExtensionPolicyEngine()
    await engine.set_org_policy(
        OrgExtensionPolicy(org_id=ORG_PRIVATE, approved_publishers=frozenset({PUBLISHER_ID})),
        actor="org-admin",
    )
    opt_ins[ORG_PRIVATE] = engine.org_policy(ORG_PRIVATE) is not None and (
        engine.org_policy(ORG_PRIVATE).public_catalog_opt_in  # type: ignore[union-attr]
    )
    listed = await catalog_service.list_extensions(ORG_PRIVATE)
    assert [entry["extension_name"] for entry in listed] == ["acme.tool"]

    # Detail and version history are equally closed: the public-only version
    # cannot be read at all.
    assert await catalog_service.get_extension_version(ORG_PRIVATE, "acme.chart", "2.0.0") is None
    assert await catalog_service.get_extension_versions(ORG_PRIVATE, "acme.chart") == ()


@pytest.mark.asyncio
async def test_opt_in_is_structural_queryable_and_audited_policy_state(
    catalog_service: CatalogService,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """Opt-in lives on the organization policy layer, flips discovery both
    ways, and every flip leaves an audit row naming the state."""
    await _publish(catalog_service, public_document)
    engine = ExtensionPolicyEngine()

    await engine.set_org_policy(
        OrgExtensionPolicy(org_id=ORG, public_catalog_opt_in=True),
        actor="org-admin",
    )
    stored = engine.org_policy(ORG)
    assert stored is not None and stored.public_catalog_opt_in is True
    opt_ins[ORG] = True

    listed = await catalog_service.list_extensions(ORG)
    assert {entry["extension_name"] for entry in listed} == {"acme.chart", "acme.tool"}

    # Opt-out closes discovery again — the policy layer governs, not the
    # snapshot's existence.
    await engine.set_org_policy(
        OrgExtensionPolicy(org_id=ORG, public_catalog_opt_in=False),
        actor="org-admin",
    )
    opt_ins[ORG] = bool(engine.org_policy(ORG).public_catalog_opt_in)  # type: ignore[union-attr]
    assert await catalog_service.list_extensions(ORG) == ()

    # The audit trail answers "who opted this org in, when, and to what".
    events = engine.audit_events(ORG, kind="org-policy-set")
    assert len(events) == 2
    assert events[0].actor == "org-admin"
    assert "public_catalog=opted-in" in events[0].detail
    assert "public_catalog=not-opted-in" in events[1].detail


@pytest.mark.asyncio
async def test_non_opted_in_lock_cannot_gain_public_provenance(
    catalog_service: CatalogService,
    curator_key: Any,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """Discovery is the only path from the public snapshot to an install's
    provenance, so a non-opted-in org's locks cannot name it.

    Locks are resolved over the catalog the org is *served*; the provenance
    each lock entry records (source + snapshot digest, the fields the install
    lifecycle copies into ``RegistryProvenance``) therefore cannot name the
    public snapshot for an org that never saw it.
    """
    digest = await _publish(catalog_service, public_document)
    await catalog_service.set_catalog(ORG_PRIVATE, [_private_pair(curator_key, MANIFEST_A)])

    # The non-opted-in org's served catalog: resolve a lock over it. Locks are
    # resolved over the catalog the org is *served*; the provenance each lock
    # entry records (source + snapshot digest — the fields the install
    # lifecycle copies into RegistryProvenance) therefore cannot name the
    # public snapshot for an org that never saw it.
    private_catalog = await catalog_service.get_catalog(ORG_PRIVATE)
    assert private_catalog is not None
    lock = _resolve(private_catalog, "acme.tool")
    assert [entry.catalog_snapshot_sha256 for entry in lock.entries] != []
    assert all(entry.catalog_snapshot_sha256 != digest for entry in lock.entries)
    assert all(not entry.source.startswith("public:") for entry in lock.entries)

    # The opted-in org's served catalog: the same resolution now names the
    # public snapshot digest, which is what its installs will record.
    opt_ins[ORG] = True
    public_view = await catalog_service.list_extensions(ORG)
    assert any(entry["catalog_origin"] == "public" for entry in public_view)
    public_catalog = await catalog_service.public_catalog()
    assert public_catalog is not None
    public_lock = _resolve(public_catalog, "acme.chart")
    assert [entry.catalog_snapshot_sha256 for entry in public_lock.entries] == [digest]
    assert [entry.source for entry in public_lock.entries] == ["public:curated"]


def _resolve(catalog: Any, extension_name: str) -> Any:
    from maistro.extensions.resolution import RootRequest

    return resolve_lock([RootRequest(extension_name=extension_name)], catalog)


# --- AC 3: provenance auditable; no second trust input


@pytest.mark.asyncio
async def test_public_seam_grants_no_second_trust_input(
    catalog_service: CatalogService,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
) -> None:
    """The curated signing key gets no new knob: trust stays TrustPolicy.

    Opting in grants discovery only. The install lifecycle's trust evaluation
    — ``TrustPolicy.allowed_signer_keys`` plus the registered publisher keys
    — is untouched, and an org that discovers a public entry still trusts
    nobody the policy does not name. Pinned structurally: the org policy
    layer gained an opt-in flag, not a key allowlist.
    """
    digest = await _publish(catalog_service, public_document)
    opt_ins[ORG] = True

    policy_fields = {f.name for f in dataclass_fields(OrgExtensionPolicy)}
    assert policy_fields == {
        "org_id",
        "allowed_extensions",
        "denied_extensions",
        "approved_publishers",
        "pins",
        "public_catalog_opt_in",
    }

    manifest = _manifest_of(public_document, "acme.tool")
    claim = TrustClaim(
        publisher_id=PUBLISHER_ID,
        signature_present=True,
        signer_key_id="curator-key",
        package_sha256=manifest.artifact_sha256,
    )
    # Even with the entry discovered, an empty trust allowlist trusts nobody:
    # the seam never shortcuts the governed lifecycle.
    report = evaluate_trust(manifest, claim, TrustPolicy())
    assert not report.trusted
    assert any("not in the trusted allowlist" in failure for failure in report.failures)

    # And the digest the entry names is the snapshot's, recorded on the
    # discovered identity — provenance, not trust.
    listed = await catalog_service.list_extensions(ORG)
    assert all(entry["catalog_snapshot_sha256"] == digest for entry in listed)


@pytest.mark.asyncio
async def test_publication_history_is_auditable_on_the_durable_store(
    catalog_store: Any,
    catalog_service: CatalogService,
    curator_key: Any,
    public_document: dict[str, Any],
) -> None:
    """Which public snapshot digests were published, and when, stays answerable.

    The durable store records every publication as an append-only revision;
    the newest is the current offer and no revision is rewritten. The
    in-memory store holds the current snapshot only — the revision trail is
    the durable twin's contract.
    """
    first_digest = await _publish(catalog_service, public_document)

    history = getattr(catalog_store, "public_catalog_history", None)
    if history is None:
        # The in-memory leg: the seam serves the current snapshot and the
        # durable twin owns the trail (asserted on the sqlite leg below).
        public = await catalog_service.public_catalog()
        assert public is not None
        assert {entry.identity.extension_name for entry in public.entries} == {
            "acme.chart",
            "acme.tool",
        }
        return

    second = _document(curator_key, [MANIFEST_A])
    second_digest = await _publish(catalog_service, second)

    revisions = await history()
    assert [rev.snapshot_sha256 for rev in revisions] == [first_digest, second_digest]
    current = await catalog_service.public_catalog()
    assert current is not None
    assert [entry.identity.extension_name for entry in current.entries] == ["acme.tool"]
    assert all(entry.catalog_snapshot_sha256 == second_digest for entry in current.entries)


@pytest.mark.asyncio
async def test_private_catalog_publication_history_is_auditable(
    catalog_store: Any,
    catalog_service: CatalogService,
    curator_key: Any,
    public_document: dict[str, Any],
) -> None:
    """Private snapshots get the same append-only revision trail."""
    await catalog_service.set_catalog(ORG, [_private_pair(curator_key, MANIFEST_A)])

    history = getattr(catalog_store, "catalog_history", None)
    if history is None:
        return

    first = await history(ORG)
    assert len(first) == 1

    updated = dict(MANIFEST_A)
    updated["version"] = "1.1.0"
    await catalog_service.set_catalog(ORG, [_private_pair(curator_key, updated)])

    revisions = await history(ORG)
    assert len(revisions) == 2
    assert len({rev.snapshot_sha256 for rev in revisions}) == 2
    current = await catalog_service.get_catalog(ORG)
    assert current is not None
    assert [entry.identity.semantic_version for entry in current.entries] == ["1.1.0"]


# --- AC 4: durability across restart, fail-closed on tampered rows


@pytest.mark.asyncio
async def test_published_snapshots_survive_restart(
    catalog_store: Any,
    catalog_service: CatalogService,
    curator_key: Any,
    public_document: dict[str, Any],
    opt_ins: dict[str, bool],
    tmp_path: Any,
) -> None:
    """A published snapshot — private and public — survives restart, and the
    post-restart discovery serves the identical digest-anchored entry set."""
    reopen = getattr(catalog_store, "reopen", None)
    if reopen is None:
        pytest.skip("the in-memory store has no restart to survive")

    await _publish(catalog_service, public_document)
    await catalog_service.set_catalog(ORG, [_private_pair(curator_key, MANIFEST_A)])
    opt_ins[ORG] = True
    before_public = await catalog_service.list_extensions(ORG)
    before_private = await catalog_service.get_catalog(ORG)
    assert before_private is not None

    reopened_store = await reopen()
    # A fresh service over the reopened store, with a fresh policy engine:
    # the deployment's opt-in state is host-owned policy, re-asserted after
    # restart — while an org that never opted in still sees nothing.
    fresh_opt_ins: dict[str, bool] = {}
    fresh_service = CatalogService(
        reopened_store,
        public_catalog_opt_in=lambda org_id: fresh_opt_ins.get(org_id, False),
    )

    # Before opt-in is re-asserted: nothing public, even though the snapshot
    # is durable and the org's private snapshot serves.
    after_private = await fresh_service.get_catalog(ORG)
    assert after_private is not None
    assert [entry.identity for entry in after_private.entries] == [
        entry.identity for entry in before_private.entries
    ]
    assert await fresh_service.list_extensions(ORG) == ()

    fresh_opt_ins[ORG] = True
    after_public = await fresh_service.list_extensions(ORG)
    assert [(e["extension_name"], e["catalog_snapshot_sha256"]) for e in after_public] == [
        (e["extension_name"], e["catalog_snapshot_sha256"]) for e in before_public
    ]
    assert all(entry["catalog_origin"] == "public" for entry in after_public)
    # And the never-opted-in org still sees nothing.
    assert await fresh_service.list_extensions(ORG_PRIVATE) == ()


@pytest.mark.asyncio
async def test_tampered_durable_rows_fail_closed_at_read(
    catalog_store: Any,
    catalog_service: CatalogService,
    curator_key: Any,
    public_document: dict[str, Any],
    tmp_path: Any,
) -> None:
    """A durable row edited in place after publication is refused at read.

    The public document re-runs its digest/signature chain on load; the
    private payload re-hashes to its row digest. Tamper with either and the
    store raises instead of serving a snapshot nobody published.
    """
    reopen = getattr(catalog_store, "reopen", None)
    if reopen is None or not isinstance(catalog_store, SqliteCatalogStore):
        pytest.skip("tamper-in-place needs the durable store")

    await _publish(catalog_service, public_document)
    await catalog_service.set_catalog(ORG, [_private_pair(curator_key, MANIFEST_A)])

    aiosqlite = __import__("aiosqlite")
    db_path = str(tmp_path / "catalog.db")
    conn = await aiosqlite.connect(db_path)
    try:
        await conn.execute(
            "UPDATE extension_public_catalog_snapshots SET document = ? WHERE seq = 1",
            (json.dumps({"format": CATALOG_FORMAT, "entries": [{"evil": True}]}),),
        )
        await conn.execute(
            "UPDATE extension_catalog_snapshots SET payload = ? WHERE seq = 1",
            (json.dumps({"entries": [], "manifests": []}),),
        )
        await conn.commit()
    finally:
        await conn.close()

    reopened = SqliteCatalogStore(await aiosqlite.connect(db_path))
    await reopened.ensure_schema()
    with pytest.raises(CatalogSnapshotCorrupted):
        await reopened.get_public_catalog()
    with pytest.raises(CatalogSnapshotCorrupted):
        await reopened.get_catalog(ORG)
    await reopened._conn.close()


# --- seam configuration: fail-closed posture


@pytest.mark.asyncio
async def test_publishing_without_a_public_store_fails_loudly() -> None:
    """A deployment that never wired a public store has no public catalog.

    Publication against it raises instead of silently landing wherever a
    store happens to exist.
    """

    class PerOrgOnlyStore:
        """Implements exactly the #979 seam — no public methods."""

        async def get_catalog(self, org_id: str) -> ExtensionCatalog | None:
            return None

        async def set_catalog(
            self, org_id: str, entries: Sequence[tuple[CatalogEntry, ExtensionManifest]]
        ) -> None:
            return None

        async def get_manifest(
            self, org_id: str, identity: PackageIdentity
        ) -> ExtensionManifest | None:
            return None

    service = CatalogService(PerOrgOnlyStore())
    with pytest.raises(PublicCatalogNotConfigured):
        await service.publish_public_catalog("{}")
    assert await service.public_catalog() is None
    assert await service.list_extensions("any-org") == ()
