"""Property-based fuzzing of the pack-manifest parser (#2832, criterion 1).

The pack schema is the Factory's trust root: everything a pack carries is
parsed here before it can be promoted, so the decoder must never turn
adversarial bytes into anything but a manifest or the typed rejection.
``inspect_pack_manifest`` promises exactly that ("fails closed on malformed
JSON ... never as a raw pydantic error"); these properties hold it to the
promise with shrinking, on a bounded CI budget (``max_examples`` below caps
each property; the whole module runs in seconds).

Named tests (criterion 5):
- ``test_arbitrary_bytes_never_escape_the_typed_rejection``
- ``test_mutated_manifests_parse_or_reject_with_source_sha_intact``
- ``test_parsing_is_deterministic``

Fails on regression: any refactor that lets ``ValidationError``, ``KeyError``,
``TypeError`` (or any other unexpected escape) out of the parser, or that
breaks the manifest/source-hash binding, fails these tests.
"""

from __future__ import annotations

import copy
import hashlib
import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from maistro.extensions.packs import (
    PACK_MANIFEST_KIND,
    SUPPORTED_PACK_MANIFEST_VERSION,
    PackManifestRejected,
    inspect_pack_manifest,
)

#: Bounded budget: CI runs these in the Quality / Hypothesis job; 50 examples
#: per property keeps the whole module inside seconds while Hypothesis's
#: database still replays any discovered failure with shrinking on the next run.
BUDGET = settings(
    max_examples=50,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    derandomize=False,
)


def _valid_document() -> dict[str, object]:
    """One manifest that parses, to mutate from a known-good base."""
    return {
        "manifest_version": SUPPORTED_PACK_MANIFEST_VERSION,
        "kind": PACK_MANIFEST_KIND,
        "pack_id": "acme.film_critique",
        "name": "film critique",
        "version": "1.0.0",
        "publisher": "acme",
        "api_version": "1.0.0",
        "assets": [
            {
                "asset_id": "critique-graph",
                "version": "1.0.0",
                "kind": "graph",
                "graph": {
                    "name": "Critique loop",
                    "description": "explore → execute",
                    "entry_node": "explore",
                    "nodes": [
                        {"node_id": "explore", "node_type": "pack.explore", "name": "Explore"},
                        {"node_id": "execute", "node_type": "pack.execute", "name": "Execute"},
                    ],
                    "edges": [["explore", "execute"]],
                },
            }
        ],
        "capabilities": ["run.read"],
    }


@BUDGET
@given(st.binary(max_size=512))
def test_arbitrary_bytes_never_escape_the_typed_rejection(raw: bytes) -> None:
    """Any byte string parses or is rejected — nothing else may escape."""
    try:
        manifest = inspect_pack_manifest(raw)
    except PackManifestRejected:
        return
    assert manifest.source_sha256 == hashlib.sha256(raw).hexdigest()


_JSON_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**6), 10**6),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=32),
)
_JSONISH = st.recursive(
    _JSON_SCALARS,
    lambda child: st.one_of(
        st.lists(child, max_size=3),
        st.dictionaries(st.text(max_size=12), child, max_size=3),
    ),
    max_leaves=8,
)
_OVERRIDE_KEYS = (
    "manifest_version",
    "kind",
    "pack_id",
    "name",
    "version",
    "publisher",
    "api_version",
    "assets",
    "capabilities",
    "dependencies",
    "injected_key",
)


@BUDGET
@given(
    overrides=st.dictionaries(
        st.sampled_from(_OVERRIDE_KEYS),
        st.one_of(_JSON_SCALARS, _JSONISH),
        max_size=3,
    )
)
def test_mutated_manifests_parse_or_reject_with_source_sha_intact(
    overrides: dict[str, object],
) -> None:
    """Structurally plausible manifests parse or reject, typed, hash intact."""
    document = copy.deepcopy(_valid_document())
    document.update(overrides)
    raw = json.dumps(document).encode("utf-8")
    try:
        manifest = inspect_pack_manifest(raw)
    except PackManifestRejected:
        return
    assert manifest.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert isinstance(manifest.pack_id, str)
    assert isinstance(manifest.version, str)


@BUDGET
@given(st.data())
def test_parsing_is_deterministic(data) -> None:
    """The same bytes always yield an equal manifest — no hidden context."""
    document = copy.deepcopy(_valid_document())
    key = data.draw(st.sampled_from(_OVERRIDE_KEYS))
    document[key] = data.draw(st.one_of(_JSON_SCALARS, _JSONISH))
    raw = json.dumps(document).encode("utf-8")
    try:
        first = inspect_pack_manifest(raw)
    except PackManifestRejected:
        return
    assert first == inspect_pack_manifest(raw)
