#!/usr/bin/env python3
"""Gate: coverage-producer evidence is complete, candidate-bound, and fresh.

Why this exists (#1605 AC-4/AC-5)
---------------------------------
`coverage-gate` used to execute the non-publish suites itself, serially, after
the publish-set floor. The suites now execute in their own producer jobs, and
the gate only combines their artifacts and computes the thresholds. Moving the
execution out of the collector removes the duplication but introduces a new way
to be silently wrong: a gate that combines whatever artifacts happen to be
lying around. An artifact cannot be trusted because its filename matches —
GitHub retains artifacts across re-run attempts of the same workflow run, so a
stale attempt's file can arrive with the expected name and the expected
producer's data from a candidate/attempt that was never judged.

What the gate checks
--------------------
`stamp` (run by every producer, right before upload) writes `evidence.json`
alongside the producer's `.coverage`, binding it to:

- `candidate`  — GITHUB_SHA, the exact tree the producer measured;
- `base`       — the event's base identity (PR base SHA / merge-group base
  SHA), so scope and trust questions are answerable per candidate;
- `run_id`, `run_attempt` — the workflow run and attempt, so re-run artifacts
  from a previous attempt are refused instead of silently mixed;
- `workflow`, `workflow_ref` — which workflow file produced this;
- `event`, `ref` — event scope (PR / merge_group / push), the #1351 scope
  policy's input;
- `producer` — the expected artifact name;
- `sources`, `suites` — the measured roots and the pytest selections that
  produced the data (the reviewable obligation table);
- `python`, `coverage`, `uv` — toolchain identities.

`verify` (run by the collector before combining) refuses, fail-closed:

- a missing producer artifact, or an empty `.coverage`;
- an unexpected producer directory (a stray `coverage-*` artifact);
- malformed or tampered `evidence.json`;
- evidence bound to a different candidate, run, attempt, workflow, event,
  ref or base (wrong-candidate / mixed-attempt evidence);
- evidence whose declared producer does not match its artifact name;
- a producer whose declared sources fall outside
  `check-diff-coverage.MEASURED_ROOTS` (data the diff gate can never score);
- a `.coverage` file that coverage itself cannot read.

Usage
-----
    # in a producer job, after the suite legs:
    python scripts/coverage-evidence.py stamp \
        --producer coverage-services \
        --source packages/maistro-server/src/maistro_server \
        --suite "packages/maistro-server/tests --timeout=30 -q"

    # in the collector, after downloading the artifacts:
    python scripts/coverage-evidence.py verify \
        --dir coverage-data --candidate "$GITHUB_SHA" \
        --run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT" \
        --producer coverage-unit --producer coverage-archive ...
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git_head() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _tool_version(command: list[str]) -> str:
    """First line of a `--version` command, or a marker nobody can mistake
    for a version: an unrecordable toolchain is a gap, not a blank."""
    try:
        out = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"
    return out.splitlines()[0].strip() if out else "unavailable"


def build_evidence(producer: str, sources: list[str], suites: list[str]) -> dict:
    """The manifest one producer's artifact must carry."""
    return {
        "schema": "maistro.coverage-evidence/1",
        "producer": producer,
        "candidate": os.environ.get("GITHUB_SHA") or _git_head(),
        "base": os.environ.get("COVERAGE_EVIDENCE_BASE", ""),
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow": os.environ.get("GITHUB_WORKFLOW", ""),
        "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", ""),
        "event": os.environ.get("GITHUB_EVENT_NAME", ""),
        "ref": os.environ.get("GITHUB_REF", ""),
        "sources": sources,
        "suites": suites,
        "python": ".".join(str(p) for p in sys.version_info[:3]),
        "coverage": _tool_version([sys.executable, "-m", "coverage", "--version"]),
        "uv": _tool_version(["uv", "--version"]) if shutil.which("uv") else "unavailable",
    }


def command_stamp(args: argparse.Namespace) -> int:
    evidence = build_evidence(args.producer, args.source, args.suite)
    if not evidence["candidate"]:
        print("::error::cannot stamp evidence: no candidate SHA (GITHUB_SHA or git HEAD)")
        return 1
    out = Path(args.out)
    previous = None
    if out.exists():
        try:
            previous = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
    if previous is not None and previous != evidence:
        print(
            "::error::refusing to overwrite existing evidence.json with a "
            "different manifest — a second stamp would make the artifact's "
            "provenance ambiguous"
        )
        return 1
    out.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"stamped evidence for {args.producer} @ {evidence['candidate'][:12]}")
    return 0


# ----- verify -----


def _fail(problems: list[str]) -> int:
    for problem in problems:
        print(f"::error::{problem}")
    return 1


def _datafile_parses(path: Path) -> bool:
    """Coverage itself must be able to open the data file. A truncated or
    hand-edited artifact would otherwise surface as an opaque `coverage
    combine` traceback instead of a named evidence finding."""
    try:
        from coverage import CoverageData

        data = CoverageData(basename=str(path))
        data.read()
    except Exception:
        return False
    return True


def _check_stamp_identity(
    name: str, evidence: dict, identity: dict[str, str], problems: list[str]
) -> None:
    """The manifest must claim this producer and be bound to this candidate."""
    if evidence.get("producer") != name:
        problems.append(
            f"producer {name}: evidence names producer {evidence.get('producer')!r} — "
            "an artifact cannot speak for another producer"
        )
    for key, want in identity.items():
        got = evidence.get(key)
        if got != want:
            problems.append(
                f"producer {name}: evidence {key} is {got!r}, collector expected {want!r} "
                "— wrong-candidate or mixed-attempt evidence"
            )


def _check_declared_selection(
    name: str, evidence: dict, measured_roots: set[str], problems: list[str]
) -> None:
    """The manifest must name measurable roots and the suites that ran."""
    sources = evidence.get("sources")
    if (
        not isinstance(sources, list)
        or not sources
        or not all(isinstance(s, str) and s for s in sources)
    ):
        problems.append(f"producer {name}: evidence does not declare its measured sources")
    elif measured_roots and not set(sources) <= measured_roots:
        problems.append(
            f"producer {name}: measured sources {sorted(set(sources) - measured_roots)} "
            "are not declared in check-diff-coverage MEASURED_ROOTS — data the diff "
            "gate can never score"
        )
    suites = evidence.get("suites")
    if not isinstance(suites, list) or not suites:
        problems.append(f"producer {name}: evidence does not declare the suites it ran")


def _check_artifact(
    name: str,
    artifact: Path,
    identity: dict[str, str],
    measured_roots: set[str],
    problems: list[str],
) -> None:
    """Refuse one producer's artifact on any evidence defect."""
    data = artifact / ".coverage"
    stamp = artifact / "evidence.json"
    if not data.is_file() or data.stat().st_size == 0:
        problems.append(f"producer {name}: .coverage is missing or empty")
        return
    if not stamp.is_file():
        problems.append(f"producer {name}: evidence.json is missing — unstampable provenance")
        return
    try:
        evidence = json.loads(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append(f"producer {name}: evidence.json is not readable JSON: {exc}")
        return
    if not isinstance(evidence, dict) or evidence.get("schema") != "maistro.coverage-evidence/1":
        problems.append(
            f"producer {name}: evidence.json is not a maistro.coverage-evidence/1 manifest"
        )
        return
    _check_stamp_identity(name, evidence, identity, problems)
    _check_declared_selection(name, evidence, measured_roots, problems)
    if not _datafile_parses(data):
        problems.append(f"producer {name}: .coverage is not readable by coverage")


def _load_measured_roots() -> set[str]:
    """The diff gate's declared roots, loaded by path: the file name is
    hyphenated and therefore unimportable as a module."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "check_diff_coverage", ROOT / "scripts" / "check-diff-coverage.py"
    )
    if spec is None or spec.loader is None:  # pragma: no cover - layout is fixed
        return set()
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return set(getattr(module, "MEASURED_ROOTS", ()))


def command_verify(args: argparse.Namespace) -> int:
    expected: dict[str, dict] = {}
    problems: list[str] = []
    for name in args.producer:
        if name in expected:
            return _fail([f"producer {name!r} listed twice"])
        expected[name] = {}

    base_dir = Path(args.dir)
    if not base_dir.is_dir():
        return _fail([f"artifact directory {base_dir} does not exist"])

    found = {entry.name for entry in base_dir.iterdir() if entry.is_dir()}
    unexpected = sorted(found - set(expected))
    if unexpected:
        problems.append(
            "unexpected coverage artifact directories (every producer must be "
            f"declared, and nothing else may join the combine): {unexpected}"
        )

    identity = {
        "candidate": args.candidate,
        "run_id": args.run_id,
        "run_attempt": str(args.run_attempt),
        "workflow": args.workflow,
        "event": args.event,
        "ref": args.ref,
        "base": args.base,
    }
    # A push has no merge base to name — an empty `base` is the correct stamp
    # there. Every other identity field is mandatory: without it the collector
    # cannot prove the artifact belongs to the candidate it is judging.
    required = ("candidate", "run_id", "run_attempt", "workflow", "event", "ref")
    missing_identity = [key for key in required if not identity.get(key)]
    if missing_identity:
        problems.append(
            "collector identity incomplete — refusing to trust any artifact "
            f"without its own candidate binding: missing {missing_identity}"
        )

    measured_roots = _load_measured_roots()
    if not measured_roots:
        problems.append(
            "could not load MEASURED_ROOTS from scripts/check-diff-coverage.py — "
            "refusing to judge producer sources against an empty declaration"
        )

    for name in sorted(expected):
        artifact = base_dir / name
        if not artifact.is_dir():
            problems.append(f"producer {name}: artifact is missing")
            continue
        _check_artifact(name, artifact, identity, measured_roots, problems)

    if problems:
        return _fail(problems)
    print(
        f"ok: {len(expected)} producer artifacts verified for candidate "
        f"{args.candidate[:12]} run {args.run_id} attempt {args.run_attempt}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    stamp = sub.add_parser("stamp", help="write evidence.json beside a producer's .coverage")
    stamp.add_argument("--producer", required=True)
    stamp.add_argument(
        "--source", action="append", default=[], required=True, help="measured root (repeatable)"
    )
    stamp.add_argument(
        "--suite",
        action="append",
        default=[],
        required=True,
        help="one pytest invocation, verbatim (repeatable)",
    )
    stamp.add_argument("--out", default="evidence.json")
    stamp.set_defaults(func=command_stamp)

    verify = sub.add_parser("verify", help="refuse incomplete, foreign, or stale evidence")
    verify.add_argument("--dir", default="coverage-data")
    verify.add_argument("--candidate", required=True)
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--run-attempt", required=True, type=str)
    verify.add_argument("--workflow", required=True)
    verify.add_argument("--event", required=True)
    verify.add_argument("--ref", required=True)
    verify.add_argument("--base", required=True)
    verify.add_argument("--producer", action="append", required=True)
    verify.set_defaults(func=command_verify)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
