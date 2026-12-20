"""Durable SQLite twin of the extension catalog stores (#3022, slice
`public-catalog-support`).

Same convention as ``extensions/sqlite_store.py`` (#952) and
``extensions/sqlite_health_store.py`` (#978): an injected ``aiosqlite``
connection, plain typed columns for everything that filters or orders, a JSON
payload column the snapshot round-trips through, and an ``ensure_schema()``
that runs through the shared ``serialized_schema_upgrade`` discipline. One
connection, one operation lock. This is the same persistence pattern the
other extension stores use — catalog durability does not fork a second one.

One store, both catalog seams:

* ``CatalogStore`` (the #979 private per-org seam) — each organization's
  snapshot is a revision row; reading serves the newest revision.
* ``PublicCatalogStore`` (the #3022 curated public seam) — the public
  snapshot rides the same revision shape, in its own table, with the
  document text stored verbatim so every read re-runs the published
  document's digest/signature chain.

Both tables are append-only — the store issues no ``UPDATE`` and no
``DELETE``. A published catalog snapshot is immutable evidence of what an
operator offered for discovery at a point in time: the newest revision is
the current offer, and every earlier revision stays queryable, so "which
snapshot digest was published, when" is answerable after the fact — the
audit property the seam's acceptance pins.

The payload column round-trips the catalog exactly:

* private revisions serialize the entries plus each entry's inspected
  manifest *raw bytes* — reads re-inspect the bytes, so the served manifest
  is re-derived from exactly the bytes the snapshot carried rather than from
  a re-serialized copy that could drift;
* public revisions store the document text itself and re-parse on read, so a
  row tampered in place fails the snapshot-digest check loudly instead of
  serving a snapshot nobody published. The private payload carries its own
  digest column the same way: a payload that no longer hashes to its row's
  ``snapshot_sha256`` is a corruption, refused at read time.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.extensions.catalog_json import (
    CatalogDocumentError,
    ParsedCatalogSnapshot,
    canonical_json,
    parse_catalog_json,
)
from maistro.extensions.manifest import inspect_manifest
from maistro.extensions.resolution import CatalogEntry, ExtensionCatalog, ExtensionDependency
from maistro.extensions.types import (
    ExtensionManifest,
    ExtensionRegistryError,
    PackageIdentity,
    sha256_hex,
)
from maistro.sqlite_schema import serialized_schema_upgrade

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS extension_catalog_snapshots (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    published_at TEXT NOT NULL,
    payload TEXT NOT NULL
)
"""

_CATALOG_INDEX_SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_extension_catalog_snapshots_org_seq
    ON extension_catalog_snapshots (org_id, seq)
"""

_PUBLIC_SCHEMA = """
CREATE TABLE IF NOT EXISTS extension_public_catalog_snapshots (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_sha256 TEXT NOT NULL,
    published_at TEXT NOT NULL,
    document TEXT NOT NULL
)
"""


class CatalogSnapshotCorrupted(ExtensionRegistryError):
    """A stored catalog revision no longer proves its own integrity.

    Raised when a durable payload no longer hashes to the digest its row was
    written with, or a stored public document no longer parses: the row was
    edited in place after publication, and serving it would be serving a
    snapshot nobody published. Fail closed — the revision history that
    survives is the offer that can prove itself.
    """


@dataclass(frozen=True)
class CatalogRevision:
    """One recorded publication of a catalog snapshot, for the audit trail."""

    seq: int
    snapshot_sha256: str
    published_at: str


def _identity_json(identity: PackageIdentity) -> dict[str, str]:
    return {
        "extension_name": identity.extension_name,
        "semantic_version": identity.semantic_version,
        "package_sha256": identity.package_sha256,
        "manifest_sha256": identity.manifest_sha256,
    }


def _identity_from_json(raw: dict[str, Any], label: str) -> PackageIdentity:
    missing = [
        field
        for field in ("extension_name", "semantic_version", "package_sha256", "manifest_sha256")
        if field not in raw
    ]
    if missing:
        raise CatalogSnapshotCorrupted(f"{label} identity is missing: {', '.join(missing)}")
    return PackageIdentity(
        extension_name=str(raw["extension_name"]),
        semantic_version=str(raw["semantic_version"]),
        package_sha256=str(raw["package_sha256"]),
        manifest_sha256=str(raw["manifest_sha256"]),
    )


def _entry_json(entry: CatalogEntry) -> dict[str, Any]:
    return {
        "identity": _identity_json(entry.identity),
        "source": entry.source,
        "catalog_snapshot_sha256": entry.catalog_snapshot_sha256,
        "publisher_id": entry.publisher_id,
        "signature": entry.signature,
        "dependencies": [
            {
                "target": dep.target,
                "range_text": dep.range_text,
                "required": dep.required,
            }
            for dep in entry.dependencies
        ],
    }


def _entry_from_json(raw: dict[str, Any], label: str) -> CatalogEntry:
    for field in ("source", "catalog_snapshot_sha256", "publisher_id", "signature"):
        if field not in raw:
            raise CatalogSnapshotCorrupted(f"{label} entry is missing {field!r}")
    dependencies = tuple(
        ExtensionDependency(
            target=str(dep["target"]),
            range_text=str(dep["range_text"]),
            required=bool(dep.get("required", True)),
        )
        for dep in raw.get("dependencies", [])
    )
    return CatalogEntry(
        identity=_identity_from_json(raw["identity"], label),
        source=str(raw["source"]),
        catalog_snapshot_sha256=str(raw["catalog_snapshot_sha256"]),
        publisher_id=str(raw["publisher_id"]),
        signature=str(raw["signature"]),
        dependencies=dependencies,
    )


def _payload_json(
    entries: tuple[CatalogEntry, ...], manifests: dict[PackageIdentity, ExtensionManifest]
) -> str:
    """The revision payload: entries plus each entry's inspected manifest bytes.

    Manifests ride as their raw bytes (base64), not as re-serialized objects:
    a read re-inspects exactly the bytes the snapshot carried, so the served
    manifest cannot drift from what an operator was shown at publication.
    """
    return json.dumps(
        {
            "entries": [_entry_json(entry) for entry in entries],
            "manifests": [
                {
                    "identity": _identity_json(identity),
                    "raw": base64.b64encode(manifest.raw).decode("ascii"),
                }
                for identity, manifest in sorted(
                    manifests.items(), key=lambda item: identity_sort_key(item[0])
                )
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def identity_sort_key(identity: PackageIdentity) -> tuple[str, str, str, str]:
    """Deterministic ordering for payload stability across writes."""
    return (
        identity.extension_name,
        identity.semantic_version,
        identity.package_sha256,
        identity.manifest_sha256,
    )


def _payload_from_json(
    payload_text: str, label: str
) -> tuple[
    tuple[CatalogEntry, ...],
    dict[PackageIdentity, ExtensionManifest],
]:
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        raise CatalogSnapshotCorrupted(f"{label} payload is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict) or "entries" not in payload:
        raise CatalogSnapshotCorrupted(f"{label} payload has no entries")
    entries = tuple(
        _entry_from_json(raw, f"{label} entry #{index}")
        for index, raw in enumerate(payload["entries"])
    )
    manifests: dict[PackageIdentity, ExtensionManifest] = {}
    for record in payload.get("manifests", []):
        identity = _identity_from_json(record["identity"], label)
        raw = base64.b64decode(str(record["raw"]), validate=True)
        manifests[identity] = inspect_manifest(raw)
    return entries, manifests


class SqliteCatalogStore:
    """The durable twin. Implements the private per-org seam (#979) and the
    curated public seam (#3022) over one schema, one connection, one lock —
    and must agree with :class:`~maistro.extensions.catalog_service.
    InMemoryCatalogStore` on every rule the catalog seam exercises."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()
        # The parsed public snapshot, cached per revision so repeated reads do
        # not re-parse the document; keyed by the revision it came from, and
        # dropped the moment a newer revision is published or served.
        self._public_cache: tuple[int, ParsedCatalogSnapshot] | None = None

    async def ensure_schema(self) -> None:
        """Create the tables; safe to call concurrently and repeatedly."""
        async with self._lock, serialized_schema_upgrade(self._conn):
            for script in (_SCHEMA, _CATALOG_INDEX_SCHEMA, _PUBLIC_SCHEMA):
                await self._conn.execute(script)
            await self._conn.commit()

    # -- private per-org seam (#979) ---------------------------------------

    async def get_catalog(self, org_id: str) -> ExtensionCatalog | None:
        """The newest published snapshot for an organization, or ``None``."""
        async with self._lock:
            row = await self._latest_revision("extension_catalog_snapshots", "org_id", org_id)
            if row is None:
                return None
            return self._revision_catalog(row, f"catalog for {org_id!r}")

    async def set_catalog(
        self,
        org_id: str,
        entries: Sequence[tuple[CatalogEntry, ExtensionManifest]],
    ) -> None:
        """Publish a new catalog snapshot revision for an organization.

        The snapshot is frozen at call time: later mutation of the caller's
        sequence cannot rewrite published history.
        """
        pairs = list(entries)
        entries_tuple = tuple(entry for entry, _manifest in pairs)
        manifests = {entry.identity: manifest for entry, manifest in pairs}
        payload = _payload_json(entries_tuple, manifests)
        digest = sha256_hex(canonical_json(json.loads(payload)))
        async with self._lock:
            await self._conn.execute(
                "INSERT INTO extension_catalog_snapshots "
                "(org_id, snapshot_sha256, published_at, payload) VALUES (?, ?, ?, ?)",
                (
                    org_id,
                    digest,
                    datetime.now(UTC).isoformat(),
                    payload,
                ),
            )
            await self._conn.commit()

    async def get_manifest(
        self, org_id: str, identity: PackageIdentity
    ) -> ExtensionManifest | None:
        """The inspected manifest snapshot for one identity, if published."""
        async with self._lock:
            row = await self._latest_revision("extension_catalog_snapshots", "org_id", org_id)
            if row is None:
                return None
            _entries, manifests = self._revision_payload(row, f"catalog for {org_id!r}")
            return manifests.get(identity)

    async def catalog_history(self, org_id: str) -> tuple[CatalogRevision, ...]:
        """Every recorded publication for an organization, oldest first.

        The audit trail of the private seam: which snapshot digests were
        offered to this org, and when. Revisions are never rewritten or
        removed, so the trail stays answerable after the current snapshot
        changes.
        """
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT seq, snapshot_sha256, published_at FROM extension_catalog_snapshots "
                "WHERE org_id = ? ORDER BY seq ASC",
                (org_id,),
            )
            rows = await cursor.fetchall()
        return tuple(
            CatalogRevision(seq=int(row[0]), snapshot_sha256=str(row[1]), published_at=str(row[2]))
            for row in rows
        )

    # -- curated public seam (#3022) ---------------------------------------

    async def get_public_catalog(self) -> ExtensionCatalog | None:
        """The current curated snapshot's entries, or ``None`` before one is published."""
        async with self._lock:
            parsed = await self._latest_public_parsed()
            if parsed is None:
                return None
            return ExtensionCatalog(entries=parsed.entries)

    async def set_public_catalog(self, document_text: str) -> ParsedCatalogSnapshot:
        """Verify and publish a curated ``catalog.json`` document.

        The parse is the gate — digest over the canonical entry set, per-entry
        identity coherence, per-entry signature — and it runs before the row
        is written, so a tampered or malformed document leaves no revision
        behind. On success the document text is stored verbatim and the
        verified parse is returned, snapshot digest included, for the
        caller's audit trail.
        """
        parsed = parse_catalog_json(document_text)
        async with self._lock:
            cursor = await self._conn.execute(
                "INSERT INTO extension_public_catalog_snapshots "
                "(snapshot_sha256, published_at, document) VALUES (?, ?, ?)",
                (
                    parsed.snapshot_sha256,
                    datetime.now(UTC).isoformat(),
                    document_text,
                ),
            )
            seq = int(cursor.lastrowid or 0)
            await self._conn.commit()
            self._public_cache = (seq, parsed)
        return parsed

    async def get_public_manifest(self, identity: PackageIdentity) -> ExtensionManifest | None:
        """The inspected manifest snapshot for one public identity, if published."""
        async with self._lock:
            parsed = await self._latest_public_parsed()
            if parsed is None:
                return None
            return parsed.manifests.get(identity)

    async def public_catalog_history(self) -> tuple[CatalogRevision, ...]:
        """Every recorded curated publication, oldest first.

        The audit trail of the public seam: which snapshot digests were
        published, and when. Publishing a new snapshot appends a revision and
        never rewrites an earlier one, so "what was offered publicly, when"
        stays answerable after the offer changes.
        """
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT seq, snapshot_sha256, published_at "
                "FROM extension_public_catalog_snapshots ORDER BY seq ASC"
            )
            rows = await cursor.fetchall()
        return tuple(
            CatalogRevision(seq=int(row[0]), snapshot_sha256=str(row[1]), published_at=str(row[2]))
            for row in rows
        )

    # -- internals ----------------------------------------------------------

    async def _latest_revision(self, table: str, key_column: str, key: str) -> Any:
        cursor = await self._conn.execute(
            f"SELECT seq, snapshot_sha256, payload FROM {table} "
            f"WHERE {key_column} = ? ORDER BY seq DESC LIMIT 1",
            (key,),
        )
        return await cursor.fetchone()

    def _revision_payload(
        self, row: Any, label: str
    ) -> tuple[tuple[CatalogEntry, ...], dict[PackageIdentity, ExtensionManifest]]:
        _seq, snapshot_sha256, payload_text = row
        payload_json = json.loads(str(payload_text))
        computed = sha256_hex(canonical_json(payload_json))
        if computed != snapshot_sha256:
            raise CatalogSnapshotCorrupted(
                f"{label} no longer matches its published digest "
                f"(stored {snapshot_sha256}, computed {computed})"
            )
        return _payload_from_json(str(payload_text), label)

    def _revision_catalog(self, row: Any, label: str) -> ExtensionCatalog:
        entries, _manifests = self._revision_payload(row, label)
        return ExtensionCatalog(entries=entries)

    async def _latest_public_parsed(self) -> ParsedCatalogSnapshot | None:
        """The newest public revision, re-parsed (and so re-verified) on load.

        The document text is the durable artifact: re-parsing on first read
        after a restart re-runs the digest/signature chain against the stored
        bytes, so a row edited in place fails loudly instead of serving a
        snapshot nobody published.
        """
        cursor = await self._conn.execute(
            "SELECT seq, snapshot_sha256, document "
            "FROM extension_public_catalog_snapshots ORDER BY seq DESC LIMIT 1"
        )
        row = await cursor.fetchone()
        if row is None:
            self._public_cache = None
            return None
        seq = int(row[0])
        cached = self._public_cache
        if cached is not None and cached[0] == seq:
            return cached[1]
        try:
            parsed = parse_catalog_json(str(row[2]))
        except CatalogDocumentError as exc:
            raise CatalogSnapshotCorrupted(
                "the stored public catalog document no longer parses as a published "
                f"snapshot: {exc}"
            ) from exc
        if parsed.snapshot_sha256 != str(row[1]):
            raise CatalogSnapshotCorrupted(
                "the public catalog revision no longer matches its published digest "
                f"(stored {row[1]}, document parses to {parsed.snapshot_sha256})"
            )
        self._public_cache = (seq, parsed)
        return parsed
