#!/usr/bin/env python3
"""Fail when an Accepted ADR's named tests do not hold.

Humans approve ADRs. CI has to enforce that approved intent. An Accepted
ADR created on or after the factory cutoff must cite tests, those paths
must exist, and `--run-tests` must see them pass. Older Accepted ADRs
with no cited tests are recorded gaps, not hidden.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ADR_DIR = REPO_ROOT / "docs" / "adr"
FACTORY_CUTOFF = "2026-12-28"
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_FIELD = re.compile(r"^([A-Za-z0-9_-]+):\s*(.*)$")
_LIST_ITEM = re.compile(r"^  - (.+)$")
_HIVE_PREFIX = "packages/hive-conductor/"


class IntentProofError(Exception):
    """The intent proof cannot run as written."""


def _parse_front_matter(text: str) -> dict[str, Any]:
    match = _FRONT_MATTER.match(text)
    if match is None:
        raise IntentProofError("ADR is missing front matter")
    data: dict[str, Any] = {}
    current_list: str | None = None
    for raw in match.group(1).splitlines():
        item = _LIST_ITEM.match(raw)
        if item and current_list is not None:
            data.setdefault(current_list, []).append(item.group(1).strip())
            continue
        field = _FIELD.match(raw)
        if field is None:
            current_list = None
            continue
        key, value = field.group(1), field.group(2).strip()
        if value == "[]":
            data[key] = []
            current_list = None
        elif value == "":
            data[key] = []
            current_list = key
        else:
            data[key] = value.strip("\"'")
            current_list = None
    return data


def _file_portion(entry: str) -> str:
    return entry.split("::", 1)[0].strip()


def load_adrs(adr_dir: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(adr_dir.glob("ADR-[0-9]*.md")):
        parsed = _parse_front_matter(path.read_text(encoding="utf-8"))
        tests = parsed.get("tests", [])
        if not isinstance(tests, list):
            tests = []
        records.append(
            {
                "id": str(parsed.get("id", path.stem)),
                "status": str(parsed.get("status", "")),
                "created": str(parsed.get("created", "")),
                "tests": [str(item) for item in tests],
                "path": path,
            }
        )
    return records


def _run_pytest(repo_root: Path, targets: list[str], *, collect_only: bool) -> tuple[int, str]:
    command = [sys.executable, "-m", "pytest", *targets, "-q", "--tb=line"]
    if collect_only:
        command.append("--collect-only")
    proc = subprocess.run(
        command,
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return int(proc.returncode), output


def _record_run_failure(failures: list[str], label: str, code: int, output: str) -> None:
    if code == 0:
        return
    failures.append(label)
    failures.extend(line for line in output.splitlines() if line.startswith("FAILED "))


def _citation_problem(adr_id: str, target: str, repo_root: Path) -> str | None:
    resolved = (repo_root / target).resolve()
    try:
        resolved.relative_to(repo_root.resolve())
    except ValueError:
        return f"{adr_id} cites {target} outside the repository"
    if not resolved.exists():
        return f"{adr_id} cites missing {target}"
    return None


def _queue_target(
    target: str,
    *,
    execute: bool,
    seen_targets: set[str],
    ran: list[str],
    collected: list[str],
    skipped_runs: list[str],
) -> None:
    if target in seen_targets:
        return
    seen_targets.add(target)
    if target.startswith(_HIVE_PREFIX):
        skipped_runs.append(target)
        return
    if execute:
        ran.append(target)
        return
    collected.append(target)


def evaluate(
    adr_dir: Path,
    *,
    repo_root: Path,
    run_tests: bool,
) -> dict[str, Any]:
    failures: list[str] = []
    recorded_gaps: list[str] = []
    skipped_runs: list[str] = []
    ran: list[str] = []
    collected: list[str] = []
    seen_targets: set[str] = set()
    for adr in load_adrs(adr_dir):
        if adr["status"] != "Accepted":
            continue
        if not adr["tests"]:
            if adr["created"] >= FACTORY_CUTOFF:
                failures.append(f"{adr['id']} is Accepted with no cited tests")
            else:
                recorded_gaps.append(adr["id"])
            continue
        execute = adr["created"] >= FACTORY_CUTOFF
        for entry in adr["tests"]:
            target = _file_portion(entry)
            problem = _citation_problem(adr["id"], target, repo_root)
            if problem is not None:
                failures.append(problem)
                continue
            if run_tests:
                _queue_target(
                    target,
                    execute=execute,
                    seen_targets=seen_targets,
                    ran=ran,
                    collected=collected,
                    skipped_runs=skipped_runs,
                )
    if run_tests and collected:
        code, output = _run_pytest(repo_root, collected, collect_only=True)
        _record_run_failure(failures, "cited Accepted ADR tests failed collection", code, output)
    if run_tests and ran:
        code, output = _run_pytest(repo_root, ran, collect_only=False)
        _record_run_failure(failures, "cited Accepted ADR tests failed", code, output)
    return {
        "schema": 1,
        "failures": failures,
        "recorded_gaps": recorded_gaps,
        "ran": ran,
        "collected": collected,
        "skipped_runs": skipped_runs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adr-dir", type=Path, default=DEFAULT_ADR_DIR)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = evaluate(args.adr_dir, repo_root=args.repo_root, run_tests=args.run_tests)
    except IntentProofError as exc:
        print(f"intent proof failed: {exc}", file=sys.stderr)
        return 1
    if report["recorded_gaps"]:
        print("intent proof recorded gaps:")
        for item in report["recorded_gaps"]:
            print(f"  {item}")
    if report["skipped_runs"]:
        print("intent proof skipped Hive runs:")
        for item in report["skipped_runs"]:
            print(f"  {item}")
    if report["failures"]:
        print("intent proof failed:", file=sys.stderr)
        for item in report["failures"]:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(
        f"intent proof held: {len(report['ran'])} cited tests ran, "
        f"{len(report['recorded_gaps'])} recorded gaps, "
        f"{len(report['skipped_runs'])} Hive citations unrun"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
