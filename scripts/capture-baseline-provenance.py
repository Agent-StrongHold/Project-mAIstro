#!/usr/bin/env python3
"""Write stale-baseline provenance as a byproduct of a real capture run (#2884).

Issue #2884 AC-3: provenance is written by the capture tooling, not by hand.
Every registered artifact carries a re-derivation here, so the inventory rows
in `quality/stale-baseline-inventory.json` are produced by running this tool,
never edited into shape:

- `capture` runs each artifact's real derivation (the reachability walk, the
  model-egress scan, the golden-fixture binding), writes the produced bytes
  where the artifact is a generated ledger, and records the row the run
  produced: the sha256 of the artifact bytes and `inputs_sha256`, a content
  digest of the artifact's declared derivation inputs in the working tree
  (computed by the drift gate's own `inputs_digest`, so both tools agree on
  one definition). Rows name no commit, so the inventory stays valid when a
  merge queue squashes the capturing branch into a single new commit.
- `verify` re-runs the same derivations and refuses when the committed
  artifact or its provenance row is not what a real capture produces: content
  mismatch (the artifact bytes are not the derivation output), any drift-gate
  failure (digest mismatch, derivation inputs changed since the capture), or
  a row that differs in any field from the row a capture would write for this
  tree, such as `derivation_paths` that differ from the declared inputs. This
  is the hand-edit detection the drift gate (`check-stale-baselines.py`)
  deliberately does not attempt -- that gate is the cheap structural + drift
  check; this tool is the re-derivation that makes provenance self-proving.

Neither mode reads commit history: both work in a checkout whose only commit
is HEAD. A schema 1 inventory (rows naming `derived_from_commit`) is repaired
by a full `--mode capture`; a capture limited by `--only` refuses it, because
it would leave the other rows in the old shape.

Derivation paths name the machinery that produces the artifact, not the whole
tree a scan happens to read: tree-level drift of a generated ledger is owned
by the generator's own ratchet (`check-reachability.py`,
`check-model-egress.py` ratchet both ways), while drift of the generator
itself -- which no other gate watches -- is owned here.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INVENTORY = ROOT / "quality" / "stale-baseline-inventory.json"
DRIFT_GATE = ROOT / "scripts" / "check-stale-baselines.py"
REACHABILITY_SOURCE = ROOT / "scripts" / "check-reachability.py"
EGRESS_SOURCE = ROOT / "scripts" / "check-model-egress.py"
GOLDEN_DIR = ROOT / "tests" / "golden_baselines"

#: Front-matter-free failure sentinel: content verification returns a failure
#: string, or None when the committed artifact is the derivation output.
Verification = str | None


class CaptureError(ValueError):
    """A capture or verification refused to proceed."""


def _load(path: Path, name: str) -> ModuleType:
    """Load a sibling gate script by path; the scripts are not importable modules."""
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - packaging accident
        raise CaptureError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class ArtifactSpec:
    """How one registered artifact is derived, and what its inputs are."""

    artifact: str
    derivation_paths: tuple[str, ...]
    #: Re-run the real derivation and compare it with the committed artifact.
    #: Returns a failure description, or None when the bytes are the output.
    verify_content: Callable[[Path], Verification]
    #: For generated ledgers: the capture-time rewrite that re-derives the
    #: bytes in place (preserving editorial content). None for artifacts that
    #: bind already-captured bytes -- a re-baseline for those goes through
    #: their own capture pipeline, and capture here refuses moved bytes
    #: instead of pinning a fresh digest over them.
    rewrite: Callable[[Path], None] | None = None


# --- the three registered artifacts (issue #2884 AC-4) ---


def _verify_golden_manifest(root: Path) -> Verification:
    """The manifest binds the captured fixture bytes; re-derive that binding.

    A re-baseline of the golden oracle is a capture run through the #2883
    pipeline, not an edit: this only re-derives the digest table the manifest
    records from the fixture bytes on disk and refuses when they disagree, so
    a hand-edited fixture or a hand-edited digest cannot pass as provenance.
    """
    manifest_path = root / "tests" / "golden_baselines" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fixtures = manifest.get("fixtures")
    if not isinstance(fixtures, list) or not fixtures:
        return "manifest records no fixtures"
    failures: list[str] = []
    for entry in fixtures:
        rel = entry.get("path")
        recorded = entry.get("sha256")
        fixture = manifest_path.parent / str(rel)
        if not fixture.is_file():
            failures.append(f"{rel}: fixture missing")
            continue
        actual = hashlib.sha256(fixture.read_bytes()).hexdigest()
        if actual != recorded:
            failures.append(f"{rel}: fixture bytes no longer match the recorded digest")
    if failures:
        return "; ".join(failures)
    return None


def _read_baseline_document(root: Path) -> dict[str, Any]:
    return json.loads((root / "quality" / "reachability-baseline.json").read_text(encoding="utf-8"))


def _walk_unreachable(root: Path) -> tuple[list[str], str]:
    reach = _load(REACHABILITY_SOURCE, "_capture_reachability")
    mods, seen = reach._reachability(  # type: ignore[attr-defined]
        root, reach.FLAT_APPS, reach.STATIC_ROOTS, reach.DYNAMIC_ROOTS
    )
    return sorted(set(mods) - seen), f"{len(mods)} production modules"


def _verify_reachability_baseline(root: Path) -> Verification:
    """The baseline's generated half is the unreachable set + module count.

    `_comment` is editorial and owned by review, not by the walk; everything
    the derivation produces must match the committed document exactly.
    """
    document = _read_baseline_document(root)
    unreachable, generated_from = _walk_unreachable(root)
    if sorted(document.get("unreachable", [])) != unreachable:
        stale = sorted(set(document.get("unreachable", [])) ^ set(unreachable))
        return f"unreachable set is not the walk output; differs by: {stale[:4]}"
    if document.get("_generated_from") != generated_from:
        return (
            f"_generated_from is {document.get('_generated_from')!r}, walk says {generated_from!r}"
        )
    return None


def _capture_reachability_baseline(root: Path) -> None:
    """Re-derive the baseline from the walk, preserving the editorial comment.

    A re-derivation whose generated half matches the committed document leaves
    the bytes untouched: re-pinning provenance is the capture's product, not a
    gratuitous rewrite of reviewed content.
    """
    document = _read_baseline_document(root)
    failure = _verify_reachability_baseline(root)
    if failure is not None:
        unreachable, generated_from = _walk_unreachable(root)
        document["_generated_from"] = generated_from
        document["unreachable"] = unreachable
        target = root / "quality" / "reachability-baseline.json"
        target.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _read_egress_document(root: Path) -> dict[str, Any]:
    return json.loads((root / "quality" / "model-egress.json").read_text(encoding="utf-8"))


def _verify_model_egress(root: Path) -> Verification:
    """The classification list is the egress scan's discovered caller set."""
    egress = _load(EGRESS_SOURCE, "_capture_model_egress")
    document = _read_egress_document(root)
    found = sorted(egress.discover())
    if sorted(document.get("modules", [])) != found:
        drift = sorted(set(document.get("modules", [])) ^ set(found))
        return f"modules list is not the scan output; differs by: {drift[:4]}"
    return None


def _capture_model_egress(root: Path) -> None:
    """Re-derive the caller list from the scan, preserving editorial fields."""
    failure = _verify_model_egress(root)
    if failure is not None:
        egress = _load(EGRESS_SOURCE, "_capture_model_egress")
        document = _read_egress_document(root)
        document["modules"] = sorted(egress.discover())
        target = root / "quality" / "model-egress.json"
        target.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


SPECS: dict[str, ArtifactSpec] = {
    "tests/golden_baselines/manifest.json": ArtifactSpec(
        artifact="tests/golden_baselines/manifest.json",
        derivation_paths=(
            "tests/cross_product_parity/capture_builders.py",
            "tests/cross_product_parity/capture_schedule_inspection.py",
            "tests/golden_baselines/fixtures/v2",
        ),
        verify_content=_verify_golden_manifest,
    ),
    "quality/reachability-baseline.json": ArtifactSpec(
        artifact="quality/reachability-baseline.json",
        derivation_paths=("scripts/check-reachability.py",),
        verify_content=_verify_reachability_baseline,
        rewrite=_capture_reachability_baseline,
    ),
    "quality/model-egress.json": ArtifactSpec(
        artifact="quality/model-egress.json",
        derivation_paths=(
            "scripts/check-model-egress.py",
            "scripts/check_direct_effects.py",
        ),
        verify_content=_verify_model_egress,
        rewrite=_capture_model_egress,
    ),
}


def _gate() -> ModuleType:
    return _load(DRIFT_GATE, "_capture_drift_gate")


def _provenance(root: Path, spec: ArtifactSpec) -> dict[str, Any]:
    """The row a capture writes for the artifact and its inputs as they are now."""
    gate = _gate()
    artifact = root / spec.artifact
    if not artifact.is_file():
        raise CaptureError(f"{spec.artifact}: artifact missing")
    try:
        inputs = gate.inputs_digest(root, spec.derivation_paths)
    except gate.BaselineError as exc:
        raise CaptureError(f"{spec.artifact}: {exc}") from exc
    return {
        "artifact": spec.artifact,
        "derivation_paths": list(spec.derivation_paths),
        "inputs_sha256": inputs,
        "sha256": _digest(artifact),
    }


def _row(root: Path, spec: ArtifactSpec) -> dict[str, Any]:
    failure = spec.verify_content(root)
    if failure is not None:
        raise CaptureError(f"{spec.artifact}: {failure}")
    return _provenance(root, spec)


def _require_current_schema(document: dict[str, Any], inventory: Path, remedy: str) -> None:
    gate = _gate()
    version = document.get("schema_version")
    if type(version) is not int or version != gate.SCHEMA_VERSION:
        raise CaptureError(
            f"{inventory}: schema_version is {version!r}, not {gate.SCHEMA_VERSION}; {remedy}"
        )


def _load_inventory(path: Path) -> dict[str, Any]:
    if path.exists():
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict) or set(document) - {"schema_version", "artifacts"}:
            raise CaptureError(f"{path}: not a stale-baseline inventory document")
        return document
    return {"schema_version": _gate().SCHEMA_VERSION, "artifacts": []}


def _write_inventory(path: Path, document: dict[str, Any]) -> None:
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def capture(
    root: Path, inventory: Path, specs: dict[str, ArtifactSpec], only: str | None = None
) -> list[str]:
    """Run the real derivations and record what they produced.

    Fails closed: an artifact whose committed bytes are not its derivation
    output is refused rather than re-pinned over -- a moved artifact needs its
    derivation run and reviewed, not a fresh digest over moved bytes.

    A run limited by `only` rewrites that artifact's row and keeps the other
    registered rows as they are, so it refuses an inventory that is not
    already at the current schema; a full run rewrites every row.
    """
    document = _load_inventory(inventory)
    if only is not None:
        _require_current_schema(
            document,
            inventory,
            f"run {_gate().CAPTURE_COMMAND} without --only to rewrite every row",
        )
    selected = {only: specs[only]} if only is not None else specs
    rows = {row.get("artifact"): row for row in document.get("artifacts", [])}
    captured: list[str] = []
    for name, spec in selected.items():
        if spec.rewrite is not None:
            spec.rewrite(root)
        rows[name] = _row(root, spec)
        captured.append(name)
    document["schema_version"] = _gate().SCHEMA_VERSION
    document["artifacts"] = [rows[key] for key in sorted(rows) if key in specs]
    _write_inventory(inventory, document)
    return captured


def verify(
    root: Path, inventory: Path, specs: dict[str, ArtifactSpec], only: str | None = None
) -> list[str]:
    """Re-derive every registered artifact and refuse hand-shaped provenance.

    Beyond the drift gate's structural + staleness checks (reused, not
    re-implemented), each row must equal the row a capture would write for
    this tree, field by field: the artifact digest, the inputs digest, and the
    declared derivation paths in their declared order.
    """
    gate = _gate()
    specs = {only: specs[only]} if only is not None else specs
    document = json.loads(inventory.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise CaptureError(f"{inventory}: not a stale-baseline inventory document")
    _require_current_schema(document, inventory, f"re-run {gate.CAPTURE_COMMAND}")
    rows = {
        row.get("artifact"): row for row in document.get("artifacts", []) if isinstance(row, dict)
    }
    verified: list[str] = []
    for name, spec in specs.items():
        row = rows.get(name)
        if row is None:
            raise CaptureError(f"{name}: not registered in {inventory}")
        try:
            gate.check_artifact(root, row)  # structural, staleness, digest
        except gate.BaselineError as exc:
            raise CaptureError(str(exc)) from exc
        failure = spec.verify_content(root)
        if failure is not None:
            raise CaptureError(f"{name}: {failure}")
        _require_captured_row(name, row, _provenance(root, spec), gate.CAPTURE_COMMAND)
        verified.append(name)
    return verified


def _require_captured_row(
    name: str, row: dict[str, Any], expected: dict[str, Any], command: str
) -> None:
    for field, value in expected.items():
        if row[field] != value:
            declared = f" (declared capture inputs: {value})" if field == "derivation_paths" else ""
            raise CaptureError(
                f"{name}: {field} is not what a capture writes for this tree{declared}; "
                f"re-run {command}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--mode", choices=("capture", "verify"), default="verify")
    parser.add_argument("--only", help="limit the run to one registered artifact")
    args = parser.parse_args()
    if args.only is not None and args.only not in SPECS:
        print(f"FAIL: unknown artifact {args.only!r}; registered: {', '.join(sorted(SPECS))}")
        return 2
    try:
        if args.mode == "capture":
            captured = capture(args.root, args.inventory, SPECS, args.only)
            print(f"captured: {', '.join(captured)}")
        else:
            if not args.inventory.exists():
                print(f"FAIL: {args.inventory} does not exist")
                return 1
            verified = verify(args.root, args.inventory, SPECS, args.only)
            print(f"verified: {', '.join(verified)} reproduce their derivations and provenance")
    except (CaptureError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
