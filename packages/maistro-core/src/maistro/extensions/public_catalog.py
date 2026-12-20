"""The optional public/curated catalog seam (#3022, slice `public-catalog-support`).

The private organizational catalog (#979) is per-org: an operator seeds one
organization's snapshot and only that organization discovers it. The epic's
scope adds "private organizational catalogs plus optional public catalog
support": one **curated public snapshot**, served read-only to organizations
that opted in through server-side policy state.

The seam is deliberately narrow:

* **One document format.** A public snapshot is a published ``catalog.json``
  document — the same signed, snapshot-digested format every other catalog
  revision travels in (``maistro.extensions.catalog_json``). Publication runs
  the parser's full fail-closed chain (format tag, snapshot digest over the
  canonical entry set, per-entry identity/signature coherence), so a tampered
  public snapshot is refused before any manifest reaches inspection and no
  half-trusted entry set can reach discovery.
* **Discovery, never authority.** The seam adds no install, activation, or
  trust path. Trust stays exactly where the governed install lifecycle puts
  it: ``TrustPolicy.allowed_signer_keys`` and the registered publisher keys
  are the only trust inputs, and an org that discovers a public entry still
  has to take it through inspect → authorize → install. The curated signing
  key therefore gets no new policy knob — reusing the existing trust seam is
  the point of this module.
* **Per-org opt-in is policy state, not UI truth.** Opt-in lives on
  ``OrgExtensionPolicy.public_catalog_opt_in`` (the same organization layer
  ``PUT /policy/orgs/{org_id}`` sets, audited like every other policy
  change). An org without opt-in — including an org with no policy record at
  all — is served none of the public snapshot, structurally.
* **Provenance travels with the entry.** Every public entry keeps the
  ``source`` and ``catalog_snapshot_sha256`` its document anchored, so
  discovery, resolution, and the install records they feed name exactly
  which public snapshot revision claimed the bytes.

The default store is process-lifetime; the durable twin
(``maistro.extensions.sqlite_catalog_store.SqliteCatalogStore``) follows the
same SQLite conventions as the install-record store (#952) so published
snapshots — private and public — survive restart.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from maistro.extensions.catalog_json import ParsedCatalogSnapshot, parse_catalog_json
from maistro.extensions.resolution import CatalogEntry, ExtensionCatalog
from maistro.extensions.types import (
    ExtensionManifest,
    ExtensionRegistryError,
    PackageIdentity,
)


class PublicCatalogNotConfigured(ExtensionRegistryError):
    """Publication was attempted on a service with no public catalog store.

    The seam is optional by contract: a deployment that never wires a public
    store has no public catalog, and a publish call against it must fail
    loudly rather than silently vanish into whichever store happens to be
    present.
    """


#: Whether one organization is served the curated public snapshot. Resolved
#: from server-side policy state (``OrgExtensionPolicy.public_catalog_opt_in``)
#: by the container's wiring; a deployment without the policy engine passes
#: nothing and the default serves nobody — the fail-closed posture.
PublicCatalogOptIn = Callable[[str], bool]


@runtime_checkable
class PublicCatalogStore(Protocol):
    """Storage for the one curated public catalog snapshot.

    Publication takes the raw document text and runs the fail-closed parse
    itself: a store never persists a snapshot that cannot prove its own
    coherence, and returns the verified parse so the caller records the
    digest it published. Reading re-serves the verified entry set; a store
    that has no public snapshot yet serves ``None``.
    """

    async def get_public_catalog(self) -> ExtensionCatalog | None: ...

    async def set_public_catalog(self, document_text: str) -> ParsedCatalogSnapshot: ...

    async def get_public_manifest(self, identity: PackageIdentity) -> ExtensionManifest | None: ...


class InMemoryPublicCatalogStore:
    """Process-lifetime public catalog store.

    Holds the latest verified snapshot only: publication replaces the whole
    snapshot (catalogs are immutable revisions, and an update is a new
    revision, not a mutation). The durable revision trail is the SQLite
    twin's job — this store exists for tests and deliberately ephemeral
    containers.
    """

    def __init__(self) -> None:
        self._entries: tuple[CatalogEntry, ...] = ()
        self._manifests: dict[PackageIdentity, ExtensionManifest] = {}
        self._snapshot: ParsedCatalogSnapshot | None = None

    async def get_public_catalog(self) -> ExtensionCatalog | None:
        """The current curated snapshot's entries, or ``None`` before one is published."""
        if self._snapshot is None:
            return None
        return ExtensionCatalog(entries=self._entries)

    async def set_public_catalog(self, document_text: str) -> ParsedCatalogSnapshot:
        """Verify and install a published ``catalog.json`` document.

        The parse is the gate: a document that fails the digest or signature
        chain raises and leaves the previously published snapshot serving —
        a refused publication never happened to the store.
        """
        parsed = parse_catalog_json(document_text)
        self._entries = parsed.entries
        self._manifests = dict(parsed.manifests)
        self._snapshot = parsed
        return parsed

    async def get_public_manifest(self, identity: PackageIdentity) -> ExtensionManifest | None:
        """The inspected manifest snapshot for one public identity, if published."""
        return self._manifests.get(identity)
