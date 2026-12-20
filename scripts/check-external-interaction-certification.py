#!/usr/bin/env python3
"""Run the #2724 (A10) external-interaction certification gate.

Answers one question deterministically, in the shipped composition rather than in
prose: *is there anything here to certify, and if not, exactly which prerequisite
surface is missing?* See ``scripts/external_interaction_certification.py`` for the
evidence model and for why an absent surface is a blocker rather than a pass.

The closure claim lives in ``docs/testing/issue-2724-certification-evidence.json``
in the shape #2557 landed for the M3-E exit gate, and CI runs this script as a step of
the ``quality-convergence`` job:

* while the ledger honestly records ``exit_ready: false``, the step passes. Nothing is
  being claimed, #2724 stays open, and ``waiting_on`` says which criterion waits on
  which prerequisite issue; a ``waiting_on`` row that stops covering an unverified
  criterion fails the step, which is what keeps the blocker from going stale;
* flipping ``exit_ready`` to ``true`` is a closure claim, and the claim is verified
  against this tree rather than trusted: an exact candidate SHA that resolves, in
  this repository, to the tree under test or one of its ancestors (a hex string
  that names no commit, or a commit from a branch this tree does not descend
  from, is refused), an evidence class in the allowed set (shipped composition
  with real PostgreSQL, a provider test environment, or a documented live
  certification), and an existing, non-xfail test node that names each adversarial
  vector #2724 declares. Mock-only, in-memory-store, skipped or isolated-component
  evidence never certifies a production lifecycle.

  The history requirement has one operational consequence, stated here so it is a
  rule and not a trap: the ledger commit records the result, so the tested commit
  is always the ledger's ancestor, and it stays reachable for as long as this
  branch exists. If the closure PR is squash-merged and its branch deleted, the
  tested SHA is no longer in ``develop``'s history and this step goes red there
  until the ledger is re-pinned, with a fresh battery run, at the merge commit.
  Merging the closure PR with a merge commit keeps the ancestry and needs no
  re-pin.

Other exit modes, for certification rounds rather than CI:

* default / ``--json`` / ``--output PATH``: print the report, exit 0 whatever the
  verdict is, so a round can cite it;
* ``--require-admissible``: exit 1 unless every A1-A9 surface landed;
* ``--gate``: exit 1 unless the report is ``CERTIFIED``.

Evidence sources, in descending authority:

1. the **assembled composition** — each product app imported the way the suite
   imports it, and its resolved OpenAPI path set read (``app.openapi()["paths"]``).
   A shallow ``app.routes`` walk is *not* used: this FastAPI version returns lazy
   included routers, so it under-reports (recorded in the lane's validation notes).
   An app module whose ``__file__`` resolves outside the audited repository is
   refused as a limitation, never read as evidence: route surface must come from
   the tree under audit, not from whatever checkout the interpreter has installed.
2. the **shipped-surface inventory** — ``quality/shipped-surface-truth.json`` plus
   ``shipped_surface_truth.discover_backend_surfaces``, which CI already fails
   closed on when a route goes unclassified, so a landed external route is
   registered there by construction;
3. **non-test source** — only for the contract/identity slices that have no HTTP
   surface of their own.

If composition resolution fails, that is recorded as a limitation and the affected
app contributes no routes; it is never silently read as "the surface is absent".
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from external_interaction_certification import (  # noqa: E402
    ACCEPTANCE_CRITERIA,
    CANDIDATE_ANCESTOR,
    CANDIDATE_TREE,
    CANDIDATE_UNRELATED,
    CANDIDATE_UNRESOLVED,
    CertificationReport,
    Ledger,
    SourceFile,
    build_report,
    evidence_from_ledger,
    load_ledger,
    render_markdown,
    verify_ledger,
)

REPO_ROOT = SCRIPTS.parent

#: The closure claim for #2724, in the same shape #2557 landed for the M3-E exit
#: gate: honest (and passing) while nothing is claimed, verified against this tree
#: once `exit_ready` is true.
DEFAULT_LEDGER = REPO_ROOT / "docs" / "testing" / "issue-2724-certification-evidence.json"

#: The product apps whose assembled route surface is authoritative.
#: The last argv is the audited repository root: an app module that resolves
#: outside it (an editable install of some *other* checkout on the interpreter's
#: path) is refused, because route evidence read from a tree that is not the one
#: under audit would certify a repository by importing a different one. This is
#: what keeps the fabricated-product end-to-end tests honest on an interpreter
#: that has this repo's own packages installed: their composition may only ever
#: import the fabricated tree.
_COMPOSITION_PROBE = """
import json, sys
from pathlib import Path

sys.path[0:0] = sys.argv[1:-1]
repo_root = Path(sys.argv[-1]).resolve()
result = {}
for label, module_name in [("maistro-server", "maistro_server.main"), ("hive-conductor", "main")]:
    try:
        module = __import__(module_name, fromlist=["app"])
        origin = getattr(module, "__file__", None)
        if origin is None or not Path(origin).resolve().is_relative_to(repo_root):
            raise ImportError(
                f"{module_name} resolved outside the audited repository: {origin}"
            )
        result[label] = {"paths": sorted(module.app.openapi()["paths"])}
    except BaseException as exc:  # noqa: BLE001 - any import failure is a limitation
        result[label] = {"error": type(exc).__name__ + ": " + str(exc)[:200]}
print("@@MAISTRO@@")
print(json.dumps(result))
"""

#: Package source dirs scanned for shipped (non-test) code, under each package.
#: Kept narrow on purpose: first-party code only, never vendored graders,
#: generated builds, node modules or test suites.
PACKAGE_SOURCE_DIRS = ("src", "backend", "frontend", "services", "routes")
SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".jsx")
EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        ".next",
        ".venv",
        "__pycache__",
        "__tests__",
        "build",
        "catalog",
        "corpora",
        "coverage",
        "dist",
        "e2e",
        "migrations",
        "mutants",
        "node_modules",
        "tests",
        "third_party",
        "venv",
    }
)


def _pytest_pythonpath(repo_root: Path) -> tuple[list[str], str | None]:
    """The repo's own test source-path configuration, so apps import consistently."""
    pyproject = repo_root / "pyproject.toml"
    note = None
    entries: list[Any] = []
    try:
        config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        entries = config["tool"]["pytest"]["ini_options"]["pythonpath"]
    except (OSError, KeyError, TypeError, ValueError) as exc:
        note = f"{pyproject.name} gave no tool.pytest.ini_options.pythonpath ({exc})"
    paths = [str((repo_root / str(entry)).resolve()) for entry in entries]
    conductor = repo_root / "packages" / "hive-conductor" / "backend"
    if conductor.is_dir():
        paths.insert(0, str(conductor.resolve()))
    return paths, note


def resolve_composition(repo_root: Path = REPO_ROOT) -> tuple[tuple[str, ...], list[str]]:
    """Resolved OpenAPI paths of each product app, plus any resolution failure.

    The import happens in a subprocess so a DB-dependent import, an optional
    extra, or a hanging lifespan cannot take the report down: the failure becomes
    a recorded limitation instead, and the run stays honest about which evidence
    it actually assembled.
    """
    pythonpath, path_note = _pytest_pythonpath(repo_root)
    command = [
        sys.executable,
        "-c",
        _COMPOSITION_PROBE,
        *pythonpath,
        str(Path(repo_root).resolve()),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=240,
            cwd=repo_root,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - environment bound
        return (), [f"composition probe could not start: {type(exc).__name__}: {exc}"]
    payload = _probe_payload(completed)
    if payload is None:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()[-1:]
        return (), [
            f"composition probe produced no parseable result: {' '.join(tail)[:200]}",
        ]
    routes: list[str] = []
    limitations: list[str] = []
    if path_note:
        limitations.append(f"composition source paths unavailable: {path_note}")
    for label, value in sorted(payload.items()):
        if not isinstance(value, dict) or "paths" not in value:
            error = value.get("error") if isinstance(value, dict) else repr(value)
            limitations.append(
                f"{label}: composition unavailable ({error}); route evidence for that app "
                "falls back to the shipped-surface inventory."
            )
            continue
        routes.extend(str(path) for path in value["paths"])
    return tuple(dict.fromkeys(routes)), limitations


def _probe_payload(completed: subprocess.CompletedProcess[str]) -> dict[str, Any] | None:
    if completed.returncode != 0 and not completed.stdout:
        return None
    marker = "@@MAISTRO@@"
    text = completed.stdout
    if marker not in text:
        return None
    candidate = text.split(marker, 1)[1].strip().splitlines()[:1]
    if not candidate:
        return None
    try:
        payload = json.loads(candidate[0])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def inventory_routes(repo_root: Path = REPO_ROOT) -> tuple[tuple[str, ...], list[str]]:
    """Routes the shipped-surface inventory knows about (matrix + static discovery)."""
    matrix_path = repo_root / "quality" / "shipped-surface-truth.json"
    if not matrix_path.is_file():
        return (), [f"shipped-surface matrix missing at {matrix_path.relative_to(repo_root)}"]
    try:
        from shipped_surface_truth import discover_backend_surfaces, load_matrix
    except ImportError as exc:  # pragma: no cover - the module ships in-repo
        return (), [f"shipped-surface discovery unavailable: {exc}"]
    matrix = load_matrix(matrix_path)
    entries = [entry for entry in matrix.get("backend_surfaces", []) if isinstance(entry, dict)]
    routes = [str(entry.get("route", "")) for entry in entries]
    limitations: list[str] = []
    try:
        surfaces = discover_backend_surfaces(repo_root, list(matrix.get("backend_roots", [])))
    except (OSError, ValueError) as exc:
        limitations.append(f"static surface discovery failed: {exc}")
    else:
        routes.extend(surface.route for surface in surfaces)
    return tuple(sorted(dict.fromkeys(route for route in routes if route))), limitations


def _iter_package_files(packages: Path) -> list[Path]:
    """First-party shipped source files, excluding tests, builds and vendored code."""
    files: list[Path] = []
    for package in sorted(packages.iterdir()):
        if not package.is_dir() or package.name in EXCLUDED_DIR_NAMES:
            continue
        for directory_name in PACKAGE_SOURCE_DIRS:
            root = package / directory_name
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
                    continue
                if any(part in EXCLUDED_DIR_NAMES for part in path.relative_to(root).parts):
                    continue
                files.append(path)
    return files


def scan_sources(repo_root: Path = REPO_ROOT) -> tuple[SourceFile, ...]:
    """Every first-party, non-test source file that could implement A1-A9."""
    packages = repo_root / "packages"
    if not packages.is_dir():  # pragma: no cover - the monorepo layout is fixed
        return ()
    found: list[SourceFile] = []
    for path in _iter_package_files(packages):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:  # pragma: no cover - unreadable file is environment noise
            continue
        if text.strip():
            found.append(SourceFile(path=path.relative_to(repo_root).as_posix(), text=text))
    return tuple(found)


def _parse_evidence(items: list[str]) -> dict[str, tuple[str, ...]]:
    """``ACn=item`` pairs from a certification run; unknown ids are refused."""
    known = {criterion.id for criterion in ACCEPTANCE_CRITERIA}
    evidence: dict[str, list[str]] = {}
    for item in items:
        criterion, _, detail = item.partition("=")
        criterion = criterion.strip()
        if criterion not in known:
            raise SystemExit(
                f"--evidence names unknown criterion {criterion!r}; "
                f"known: {', '.join(sorted(known))}"
            )
        evidence.setdefault(criterion, []).append(detail.strip() or item)
    return {key: tuple(values) for key, values in evidence.items()}


def _load_evidence_file(path: Path) -> dict[str, tuple[str, ...]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit(
            f"{path} must hold an object mapping criterion id to a list of evidence items"
        )
    return _parse_evidence([f"{key}={item}" for key, values in payload.items() for item in values])


def build_candidate_report(
    *,
    sha: str,
    repo_root: Path = REPO_ROOT,
    use_composition: bool = True,
    evidence: dict[str, tuple[str, ...]] | None = None,
) -> CertificationReport:
    """Assemble every evidence source and compute the report for one candidate."""
    routes: list[str] = []
    limitations: list[str] = []
    if use_composition:
        composed, composition_limits = resolve_composition(repo_root)
        routes.extend(composed)
        limitations.extend(composition_limits)
    else:
        limitations.append(
            "composition probe skipped (--no-composition): route evidence is inventory-only."
        )
    inventoried, inventory_limits = inventory_routes(repo_root)
    routes.extend(inventoried)
    limitations.extend(inventory_limits)
    files = scan_sources(repo_root)
    limitations.append(
        f"{len(files)} non-test source files and {len(dict.fromkeys(routes))} route "
        "strings inspected; this is a composition-and-source preflight, not a "
        "deployed-system, real-PostgreSQL or live-provider certification run."
    )
    return build_report(
        sha=sha,
        routes=tuple(dict.fromkeys(routes)),
        files=files,
        evidence=evidence or {},
        limitations=limitations,
    )


def _candidate_sha(sha: str | None, repo_root: Path = REPO_ROOT) -> str:
    if sha:
        return sha
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # pragma: no cover - git missing from the environment
        return "unknown-sha"
    return completed.stdout.strip() if completed.returncode == 0 else "unknown-sha"


def _git(repo_root: Path, *args: str) -> str | None:
    """``git`` stdout on success, else ``None``; a missing git is an answer of ""no"."""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - environment bound
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def git_history(repo_root: Path = REPO_ROOT) -> Callable[[str, str], str]:
    """The ``history`` probe :func:`verify_ledger` needs, answered by this clone.

    Uses the two primitives the #2557 exit gate already trusts for linked
    commits: ``rev-parse --verify --quiet <sha>^{commit}`` (does it exist here)
    and ``merge-base --is-ancestor <candidate> <tree>`` (is it in this tree's
    past). A tree candidate that is not itself a commit (``--sha real``) cannot
    anchor any claim, so every candidate is reported as unrelated to it.
    """

    def relation(candidate: str, tree: str) -> str:
        commit = _git(repo_root, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}")
        if not commit:
            return CANDIDATE_UNRESOLVED
        tree_commit = _git(repo_root, "rev-parse", "--verify", "--quiet", f"{tree}^{{commit}}")
        if not tree_commit:
            return CANDIDATE_UNRELATED
        if commit == tree_commit:
            return CANDIDATE_TREE
        # ``--is-ancestor`` prints nothing; success is the exit status alone.
        if _git(repo_root, "merge-base", "--is-ancestor", commit, tree_commit) is not None:
            return CANDIDATE_ANCESTOR
        return CANDIDATE_UNRELATED

    return relation


def _read_ledger(path: Path) -> tuple[Ledger | None, list[str]]:
    """Load the closure claim; a missing or malformed ledger is a problem, not a crash."""
    if not path.is_file():
        return None, [f"certification ledger absent at {path}: no closure claim to verify"]
    try:
        return load_ledger(json.loads(path.read_text(encoding="utf-8"))), []
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return None, [f"certification ledger {path.name} is unusable: {exc}"]


def _ledger_report(
    args: argparse.Namespace,
    repo_root: Path,
) -> tuple[CertificationReport, Ledger | None, list[str]]:
    """Compute the candidate report together with the ledger's claims and verdict."""
    ledger: Ledger | None = None
    problems: list[str] = []
    evidence: dict[str, tuple[str, ...]] = {}
    skipped_note = ""
    if args.no_ledger:
        skipped_note = "ledger check skipped (--no-ledger): closure claims are unverified."
    else:
        ledger, problems = _read_ledger(Path(args.ledger) if args.ledger else DEFAULT_LEDGER)
        if ledger is not None:
            evidence.update(evidence_from_ledger(ledger))
    evidence.update(_parse_evidence(list(args.evidence)))
    if args.evidence_file:
        evidence = {**evidence, **_load_evidence_file(args.evidence_file)}
    report = build_candidate_report(
        sha=_candidate_sha(args.sha, repo_root),
        repo_root=repo_root,
        use_composition=not args.no_composition,
        evidence=evidence,
    )
    if skipped_note:
        report = replace(report, limitations=(*report.limitations, skipped_note))
    if ledger is not None:
        problems = [
            *problems,
            *verify_ledger(
                ledger,
                report,
                exists=lambda relative: (repo_root / relative).is_file(),
                read=lambda relative: _read_file(repo_root / relative),
                history=git_history(repo_root),
            ),
        ]
    return report, ledger, problems


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # pragma: no cover - verified earlier by `exists`
        return ""


def main(argv: list[str] | None = None, *, repo_root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--output", type=Path, help="also write the report to this path")
    parser.add_argument("--sha", help="candidate SHA under certification")
    parser.add_argument(
        "--no-composition",
        action="store_true",
        help="skip the app import (inventory/source evidence only)",
    )
    parser.add_argument(
        "--evidence",
        action="append",
        default=[],
        metavar="ACn=ITEM",
        help="record executed evidence for one criterion (repeatable)",
    )
    parser.add_argument(
        "--evidence-file",
        type=Path,
        help="JSON object of criterion id -> evidence list, from a certification run",
    )
    parser.add_argument("--ledger", help="override the certification ledger path")
    parser.add_argument(
        "--no-ledger",
        action="store_true",
        help="ignore the closure claim in docs/testing/issue-2724-certification-evidence.json",
    )
    parser.add_argument(
        "--require-admissible",
        action="store_true",
        help="exit 1 unless every A1-A9 surface landed",
    )
    parser.add_argument(
        "--gate", action="store_true", help="exit 1 unless the candidate is CERTIFIED"
    )
    args = parser.parse_args(argv)

    report, ledger, problems = _ledger_report(args, repo_root)
    payload = report.to_json() if args.json else render_markdown(report) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    for problem in problems:
        print(f"certification ledger problem: {problem}", file=sys.stderr)
    if problems:
        return 1
    if ledger is not None and ledger.exit_ready and report.verdict != "CERTIFIED":
        print(
            f"ledger claims exit_ready at {ledger.candidate_sha or 'unknown-sha'} while the "
            f"tree reports {report.verdict}",
            file=sys.stderr,
        )
        return 1
    if args.gate:
        return 0 if report.verdict == "CERTIFIED" else 1
    if args.require_admissible:
        return 0 if report.admissible else 1
    return 0


if __name__ == "__main__":  # pragma: no cover - console entry
    raise SystemExit(main())
