"""Private organizational extension catalog service (#979).

Read-side surface over an organization's catalog snapshot: listing,
search/filter, per-extension version history, and per-version detail down to
the inspected manifest snapshot. Every entry points at immutable bytes —
the package and manifest SHA-256 digests travel with the identity, so what
an operator inspects is digested and what an install later verifies is the
same digest. Tampered artifacts therefore fail at install time even if the
catalog itself was fooled.

The catalog is discovery and inspection only. Nothing here installs,
activates, or grants runtime authority: the governed install lifecycle
(#953) remains the only path from catalog metadata to running code, and it
re-derives every authority decision from its own records. Because this
service never consults the install store (and is never consulted by it), a
catalog outage cannot disable already-installed pinned extensions — the two
availability domains are structurally separate.

The optional public/curated catalog seam (#3022) rides the same service as a
second, read-only distribution source: one curated public snapshot — the
same signed, snapshot-digested ``catalog.json`` document format — served to
organizations that opted in through server-side policy state
(``OrgExtensionPolicy.public_catalog_opt_in``, audited with the rest of the
organization layer). An organization without opt-in — or with no policy
record at all — is served none of it: the opt-in default is fail-closed, and
the entries it unlocks carry only the provenance their published document
anchored (``source`` plus the public snapshot digest), never a trust input;
the curated signing key gets no second knob because trust remains
``TrustPolicy.allowed_signer_keys`` and the registered publisher keys the
install lifecycle already evaluates.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from maistro.extensions.catalog_json import ParsedCatalogSnapshot, parse_catalog_json
from maistro.extensions.public_catalog import (
    PublicCatalogNotConfigured,
    PublicCatalogOptIn,
    PublicCatalogStore,
)
from maistro.extensions.resolution import CatalogEntry, ExtensionCatalog
from maistro.extensions.semver import SemVer
from maistro.extensions.types import ExtensionManifest, PackageIdentity


@runtime_checkable
class CatalogStore(Protocol):
    """Store for an organization's catalog snapshot and inspected manifests.

    The entry tuple is the snapshot resolution would run against; the
    manifest map holds the per-identity inspected snapshots operators read
    before deciding to download. A store that cannot serve a manifest for
    some identity returns ``None`` — the entry's digest metadata stays
    inspectable either way.
    """

    async def get_catalog(self, org_id: str) -> ExtensionCatalog | None: ...

    async def set_catalog(
        self, org_id: str, entries: Sequence[tuple[CatalogEntry, ExtensionManifest]]
    ) -> None: ...

    async def get_manifest(
        self, org_id: str, identity: PackageIdentity
    ) -> ExtensionManifest | None: ...


class InMemoryCatalogStore:
    """Process-lifetime catalog store, one snapshot per organization, plus the
    deployment's curated public snapshot (#3022).

    ``set_catalog`` replaces the whole snapshot: catalogs are immutable
    revisions, and an update is a new revision, not a mutation. The public
    snapshot is likewise replaced wholesale, and only after the published
    document verifies.
    """

    def __init__(self) -> None:
        self._catalogs: dict[str, ExtensionCatalog] = {}
        self._manifests: dict[str, dict[PackageIdentity, ExtensionManifest]] = {}
        # The curated public snapshot (#3022): one snapshot per deployment,
        # verified at publication, served read-only to opted-in orgs.
        self._public_entries: tuple[CatalogEntry, ...] = ()
        self._public_manifests: dict[PackageIdentity, ExtensionManifest] = {}
        self._public_snapshot: ParsedCatalogSnapshot | None = None

    async def get_catalog(self, org_id: str) -> ExtensionCatalog | None:
        """Get the current catalog snapshot for an organization."""
        return self._catalogs.get(org_id)

    async def set_catalog(
        self, org_id: str, entries: Sequence[tuple[CatalogEntry, ExtensionManifest]]
    ) -> None:
        """Replace the catalog snapshot for an organization.

        The snapshot is frozen at call time: later mutation of the caller's
        sequence cannot rewrite published history.
        """
        pairs = list(entries)
        self._catalogs[org_id] = ExtensionCatalog(tuple(entry for entry, _manifest in pairs))
        self._manifests[org_id] = {entry.identity: manifest for entry, manifest in pairs}

    async def get_manifest(
        self, org_id: str, identity: PackageIdentity
    ) -> ExtensionManifest | None:
        """The inspected manifest snapshot for one identity, if published."""
        return self._manifests.get(org_id, {}).get(identity)

    # -- curated public seam (#3022) ---------------------------------------

    async def get_public_catalog(self) -> ExtensionCatalog | None:
        """The current curated snapshot's entries, or ``None`` before publication."""
        if self._public_snapshot is None:
            return None
        return ExtensionCatalog(entries=self._public_entries)

    async def set_public_catalog(self, document_text: str) -> ParsedCatalogSnapshot:
        """Verify and publish a curated ``catalog.json`` document.

        The parse is the gate: a document that fails the digest or signature
        chain raises and leaves the previously published snapshot serving —
        a refused publication never happened to the store.
        """
        parsed = parse_catalog_json(document_text)
        self._public_entries = parsed.entries
        self._public_manifests = dict(parsed.manifests)
        self._public_snapshot = parsed
        return parsed

    async def get_public_manifest(self, identity: PackageIdentity) -> ExtensionManifest | None:
        """The inspected manifest snapshot for one public identity, if published."""
        return self._public_manifests.get(identity)


def _public_seam_of(store: CatalogStore) -> PublicCatalogStore | None:
    """The store's own public-catalog seam, when it implements one.

    Both built-in stores back both seams with one object, so a deployment
    gets public-catalog durability from the same store instance as its
    private catalogs — one persistence pattern, not two parallel ones. A
    store that implements only the per-org seam yields ``None``: no public
    seam is wired, and publication fails loudly rather than silently landing
    somewhere else.
    """
    return store if isinstance(store, PublicCatalogStore) else None


def _catalog_entry_to_dict(
    entry: CatalogEntry,
    manifest: ExtensionManifest | None,
    *,
    catalog_origin: str | None = None,
) -> dict[str, object]:
    """Render one catalog entry for the API and service surfaces.

    Identity digests, source, publisher and signature are entry metadata and
    always present. The manifest-dependent fields (API version, requested
    permissions, entry points, artifact size and source digest) come from the
    inspected manifest snapshot and are present only when it is available —
    an operator never sees manifest claims that cannot be anchored to bytes.
    An entry served from the public catalog seam additionally names its
    ``catalog_origin`` so a caller can tell curated public distribution from
    the organization's own seeded snapshot; private entries keep the exact
    shape they have always had.
    """
    result: dict[str, object] = {
        "extension_name": entry.identity.extension_name,
        "version": entry.identity.semantic_version,
        "package_sha256": entry.identity.package_sha256,
        "manifest_sha256": entry.identity.manifest_sha256,
        "source": entry.source,
        "catalog_snapshot_sha256": entry.catalog_snapshot_sha256,
        "publisher_id": entry.publisher_id,
        "signature": entry.signature,
        "dependencies": [
            {
                "target": dep.target,
                "range": dep.range_text,
                "required": dep.required,
            }
            for dep in entry.dependencies
        ],
    }
    if manifest is not None:
        result.update(
            {
                "api_version": manifest.api_version,
                "permissions": manifest.permissions,
                "entry_points": [
                    {
                        "name": ep.name,
                        "module": ep.module,
                        "attribute": ep.attribute,
                    }
                    for ep in manifest.entry_points
                ],
                "artifact_sha256": manifest.artifact_sha256,
                "artifact_size": manifest.artifact_size,
                "source_sha256": manifest.source_sha256,
            }
        )
    if catalog_origin is not None:
        result["catalog_origin"] = catalog_origin
    return result


def _name_then_version(
    pair: tuple[CatalogEntry, ExtensionManifest | None],
) -> tuple[str, SemVer]:
    """Listing order: extension name, then semantic version ascending."""
    entry = pair[0]
    return (entry.identity.extension_name, entry.version)


def _version_descending(
    pair: tuple[CatalogEntry, ExtensionManifest | None],
) -> SemVer:
    """Version-history order: newest release first."""
    return pair[0].version


class CatalogService:
    """Read-side catalog surface for one organization's catalog.

    Search and detail only: the service filters the snapshot, pairs entries
    with their inspected manifests, and reports digest metadata verbatim. It
    holds no install or activation authority and offers no way to acquire
    any.

    The public catalog seam (#3022) is layered over the same read side: when
    a public store is wired and the organization's policy opts it in, the
    curated public snapshot's entries join discovery as a second, read-only
    distribution source. Every public entry keeps the ``source`` and
    ``catalog_snapshot_sha256`` its document anchored — discovery provenance
    names the public snapshot digest — and a private entry for the same
    identity wins, so an org's own seed can never be displaced by the
    curated offer. Organizations without opt-in (the default, including
    orgs with no policy record) see none of it.
    """

    def __init__(
        self,
        store: CatalogStore,
        *,
        public_store: PublicCatalogStore | None = None,
        public_catalog_opt_in: PublicCatalogOptIn | None = None,
    ) -> None:
        self._store = store
        # The public seam rides the same store when it implements it (both
        # built-in stores do), so one store object backs both seams; a host
        # may still wire a dedicated public store.
        self._public: PublicCatalogStore | None = (
            public_store if public_store is not None else _public_seam_of(store)
        )
        # Fail closed: no opt-in resolver wired means nobody is opted in.
        self._opt_in: PublicCatalogOptIn = public_catalog_opt_in or (lambda _org_id: False)

    async def get_catalog(self, org_id: str) -> ExtensionCatalog | None:
        """The organization's own snapshot, if published (never the public one)."""
        return await self._store.get_catalog(org_id)

    async def set_catalog(
        self, org_id: str, entries: Sequence[tuple[CatalogEntry, ExtensionManifest]]
    ) -> None:
        """Publish a new catalog snapshot for an organization."""
        await self._store.set_catalog(org_id, entries)

    async def publish_public_catalog(self, document_text: str) -> ParsedCatalogSnapshot:
        """Publish the one curated public snapshot from a ``catalog.json`` document.

        The document travels the same fail-closed chain as any published
        snapshot — format tag, snapshot digest over the canonical entry set,
        per-entry identity coherence and signature — so a tampered public
        snapshot is refused here, before any manifest reaches inspection and
        before anything can reach discovery. A refused publication never
        happened: the previously published snapshot keeps serving.

        Raises ``PublicCatalogNotConfigured`` when the service has no public
        store — the seam is optional, and a deployment that never wired one
        has no public catalog to publish.
        """
        if self._public is None:
            raise PublicCatalogNotConfigured(
                "no public catalog store is configured; the curated public "
                "catalog seam is not wired on this deployment"
            )
        return await self._public.set_public_catalog(document_text)

    async def public_catalog(self) -> ExtensionCatalog | None:
        """The curated public snapshot's entries, or ``None`` before publication.

        Admin/audit read of the seam itself — the digest every public entry
        names lives on the entries. Not an org view: opt-in governs
        per-organization discovery, never the seam's existence.
        """
        if self._public is None:
            return None
        return await self._public.get_public_catalog()

    async def _effective_pairs(
        self, org_id: str
    ) -> list[tuple[CatalogEntry, ExtensionManifest | None, bool]]:
        """The organization's discovery view: its snapshot, plus the public
        snapshot when policy opts it in.

        Each pair carries whether the entry came from the public seam, so
        rendered provenance can name the origin without touching the
        digest-anchored entry fields. Private entries pair against the org
        store's manifests, public entries against the public store's.
        """
        catalog = await self._store.get_catalog(org_id)
        pairs: list[tuple[CatalogEntry, ExtensionManifest | None, bool]] = []
        seen: set[PackageIdentity] = set()
        if catalog is not None:
            for entry in catalog.entries:
                pairs.append((entry, await self._store.get_manifest(org_id, entry.identity), False))
                seen.add(entry.identity)
        if self._public is not None and self._opt_in(org_id):
            public = await self._public.get_public_catalog()
            if public is not None:
                for entry in public.entries:
                    if entry.identity in seen:
                        # The organization's own seed is the more specific
                        # offer: it wins, and the curated snapshot cannot
                        # displace it.
                        continue
                    pairs.append(
                        (entry, await self._public.get_public_manifest(entry.identity), True)
                    )
        return pairs

    async def list_extensions(
        self,
        org_id: str,
        *,
        search: str | None = None,
        publisher_id: str | None = None,
    ) -> tuple[dict[str, object], ...]:
        """List catalog entries, optionally filtered, sorted for inspection.

        ``search`` matches the extension name or publisher id
        case-insensitively; ``publisher_id`` filters exactly. Ordering is
        extension name then semantic version, so an operator reading the
        list sees a stable, version-aware index rather than snapshot order.
        The view is the org's snapshot plus, for an opted-in org, the curated
        public snapshot (#3022) — public entries name their origin and keep
        their own snapshot-digest provenance.
        """
        pairs = await self._effective_pairs(org_id)
        entries: list[tuple[CatalogEntry, ExtensionManifest | None, bool]] = pairs
        if publisher_id is not None:
            entries = [item for item in entries if item[0].publisher_id == publisher_id]
        if search is not None:
            needle = search.lower()
            entries = [
                item
                for item in entries
                if needle in item[0].identity.extension_name.lower()
                or needle in item[0].publisher_id.lower()
            ]
        ordered = sorted(entries, key=lambda item: _name_then_version(item[:2]))
        return tuple(
            _catalog_entry_to_dict(entry, manifest, catalog_origin="public" if is_public else None)
            for entry, manifest, is_public in ordered
        )

    async def get_extension_versions(
        self, org_id: str, extension_name: str
    ) -> tuple[dict[str, object], ...]:
        """Every published version of one extension, newest first.

        Drawn from the same effective view as listing: an opted-in org sees
        the curated public versions alongside its own, each naming its
        origin; a non-opted-in org sees only its own snapshot.
        """
        pairs = await self._effective_pairs(org_id)
        matches = [item for item in pairs if item[0].identity.extension_name == extension_name]
        ordered = sorted(matches, key=lambda item: _version_descending(item[:2]), reverse=True)
        return tuple(
            _catalog_entry_to_dict(entry, manifest, catalog_origin="public" if is_public else None)
            for entry, manifest, is_public in ordered
        )

    async def get_extension_version(
        self, org_id: str, extension_name: str, version: str
    ) -> dict[str, object] | None:
        """Detail for exactly one published version, or ``None``.

        Served from the same effective view as the other discovery reads: an
        org without opt-in cannot read a public-only version's detail at all.
        """
        for entry, manifest, is_public in await self._effective_pairs(org_id):
            if (
                entry.identity.extension_name == extension_name
                and entry.identity.semantic_version == version
            ):
                return _catalog_entry_to_dict(
                    entry, manifest, catalog_origin="public" if is_public else None
                )
        return None
