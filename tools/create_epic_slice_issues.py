#!/usr/bin/env python3
"""Create GitHub issues from retired docs/planning/epic-*-slices.* ledgers on develop.

Each slice becomes an additional sub-issue under its parent epic (P5 builder queue).
Idempotent: skips issues that already contain ``<!-- decomposition-slice: SLUG -->``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

OWNER = "Agent-StrongHold"
REPO = "Project-mAIstro"
REPOSITORY = f"{OWNER}/{REPO}"
MARKER_RE = re.compile(r"<!-- decomposition-slice: (?:(\d+):)?([^ ]+) -->")
SLICE_START = re.compile(
    r"^(?:### Slice \d+ —|## \d+\. )`([^`]+)`[^\n]*\n",
    re.MULTILINE,
)


def norm_slug(value: str) -> str:
    return value.lower().replace("-", "").replace("_", "")


def git_show(path: str, ref: str = "origin/develop") -> str:
    return subprocess.check_output(
        ["git", "show", f"{ref}:{path}"],
        text=True,
    )


def gh_api(method: str, endpoint: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    cmd = ["gh", "api", endpoint, "--method", method]
    if body is not None:
        cmd.extend(["--input", "-"])
        proc = subprocess.run(
            cmd,
            input=json.dumps(body),
            text=True,
            capture_output=True,
            check=False,
        )
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {method} {endpoint}: {proc.stderr or proc.stdout}")
    if not proc.stdout.strip():
        return {}
    data: Any = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise RuntimeError(
            f"gh api {method} {endpoint}: expected object, got {type(data).__name__}"
        )
    return data


def gh_search_existing_keys() -> set[str]:
    """Return ``epic:slug`` keys for slices that already have GitHub issues."""
    proc = subprocess.run(
        [
            "gh",
            "search",
            "issues",
            f"repo:{REPOSITORY}",
            "decomposition-slice",
            "--json",
            "body",
            "--limit",
            "200",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    found: set[str] = set()
    if proc.returncode == 0 and proc.stdout.strip():
        for row in json.loads(proc.stdout):
            body = row.get("body") or ""
            for epic_text, slug in MARKER_RE.findall(body):
                if epic_text:
                    found.add(f"{epic_text}:{slug}")
                else:
                    found.add(f"*:{slug}")
    return found


def slice_key(epic_number: int, slug: str) -> str:
    return f"{epic_number}:{slug}"


def legacy_slug_owners(path: Path) -> dict[str, int]:
    if not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    return {str(row["slug"]): int(row["epic"]) for row in rows}


def slice_exists(
    existing: set[str],
    epic_number: int,
    slug: str,
    legacy_owners: dict[str, int],
) -> bool:
    if slice_key(epic_number, slug) in existing:
        return True
    return bool(f"*:{slug}" in existing and legacy_owners.get(slug) == epic_number)


def parent_metadata(epic_number: int) -> tuple[list[str], str | None]:
    proc = subprocess.run(
        [
            "gh",
            "issue",
            "view",
            str(epic_number),
            "--json",
            "labels,milestone,title,state",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return [], None
    payload = json.loads(proc.stdout)
    labels: list[str] = ["type:issue", "source:decomposition-slice"]
    for label in payload.get("labels") or []:
        name = label.get("name") or ""
        if name.startswith("priority:") or name.startswith("epic:") or name.startswith("area:"):
            labels.append(name)
        if name.startswith("milestone:"):
            labels.append(name)
    milestone = payload.get("milestone")
    milestone_title = milestone.get("title") if milestone else None
    return labels, milestone_title


def extract_section(md: str, json_slug: str) -> str | None:
    target = norm_slug(json_slug)
    positions: list[tuple[int, int, str]] = []
    for match in SLICE_START.finditer(md):
        inner = match.group(1)
        if norm_slug(inner) == target:
            positions.append((match.start(), match.end(), inner))
    if not positions:
        return None
    start = positions[0][1]
    remainder = md[start:]
    next_heading = re.search(r"^##+ ", remainder, re.MULTILINE)
    chunk = remainder[: next_heading.start()] if next_heading else remainder
    return chunk.strip()


def build_body(
    epic_number: int,
    slug: str,
    priority: str,
    section: str | None,
    ledger_path: str,
) -> str:
    scope = section or (
        "_Scope prose was not recovered from the markdown ledger; "
        "use the retired file on `develop` for full detail._"
    )
    return f"""Decomposition slice for P5 implementer agents. **Additional** to existing epic children — does not replace or close them.

Parent epic: #{epic_number}
Priority tier (ADR-070426): **{priority}** (builder / sub-issue queue)
Slice slug: `{slug}`
Ledger (git): `{ledger_path}` on `origin/develop`

{scope}

## Dispatch contract

- Implement only this slice's acceptance; use `Part of #{epic_number}` or `Refs #{epic_number}` in PRs.
- Do not close the parent epic from a slice PR.
- Ratified decision issues gate implementation slices where the epic says so.

<!-- decomposition-slice: {epic_number}:{slug} -->
"""


def create_issue(
    title: str,
    body: str,
    labels: list[str],
    priority: str,
    milestone_title: str | None,
) -> int:
    label_set = set(labels)
    label_set.add(f"priority:{priority}")
    cmd = [
        "gh",
        "issue",
        "create",
        "--repo",
        REPOSITORY,
        "--title",
        title,
        "--body",
        body,
    ]
    for label in sorted(label_set):
        cmd.extend(["--label", label])
    if milestone_title:
        cmd.extend(["--milestone", milestone_title])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    # stdout: https://github.com/.../issues/NNN
    url = proc.stdout.strip()
    number = int(url.rstrip("/").split("/")[-1])
    return number


def link_sub_issue(parent_number: int, child_number: int) -> None:
    child = gh_api("GET", f"repos/{OWNER}/{REPO}/issues/{child_number}")
    child_id = child["id"]
    gh_api(
        "POST",
        f"repos/{OWNER}/{REPO}/issues/{parent_number}/sub_issues",
        {"sub_issue_id": child_id},
    )


def list_slice_ledgers(ref: str) -> list[tuple[int, str, str]]:
    proc = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", ref, "docs/planning"],
        capture_output=True,
        text=True,
        check=True,
    )
    rows: list[tuple[int, str, str]] = []
    for path in proc.stdout.splitlines():
        match = re.fullmatch(r"docs/planning/epic-(\d+)-slices\.json", path)
        if not match:
            continue
        epic = int(match.group(1))
        rows.append((epic, path, path.replace(".json", ".md")))
    return sorted(rows)


def main() -> int:  # noqa: C901
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="origin/develop")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--epic", type=int, action="append", help="Limit to epic number(s)")
    parser.add_argument("--sleep", type=float, default=0.4, help="Seconds between creates")
    args = parser.parse_args()

    existing = gh_search_existing_keys()
    manifest_path = Path("docs/planning/epic-slice-issues-created.json")
    legacy_owners = legacy_slug_owners(manifest_path)
    prior_created: list[dict[str, object]] = []
    if manifest_path.is_file():
        prior_created = json.loads(manifest_path.read_text(encoding="utf-8"))
    created: list[dict[str, object]] = []
    skipped: list[str] = []

    for epic_number, json_path, md_path in list_slice_ledgers(args.ref):
        if args.epic and epic_number not in args.epic:
            continue
        try:
            slices = json.loads(git_show(json_path, args.ref))
            md = git_show(md_path, args.ref)
        except subprocess.CalledProcessError as exc:
            print(f"skip epic #{epic_number}: ledger missing ({exc})", file=sys.stderr)
            continue

        base_labels, milestone_title = parent_metadata(epic_number)
        for entry in slices:
            slug = str(entry["slug"])
            title_text = str(entry["title"])
            priority = str(entry.get("p") or "P2")
            if slice_exists(existing, epic_number, slug, legacy_owners):
                skipped.append(slice_key(epic_number, slug))
                continue

            section = extract_section(md, slug)
            body = build_body(epic_number, slug, priority, section, json_path)
            issue_title = f"[SLICE][#{epic_number}] {title_text}"[:240]
            if args.dry_run:
                print(f"DRY #{epic_number} {slug} -> {issue_title!r}")
                continue

            try:
                child_number = create_issue(
                    issue_title,
                    body,
                    base_labels,
                    priority,
                    milestone_title,
                )
                link_sub_issue(epic_number, child_number)
            except subprocess.CalledProcessError as exc:
                print(f"FAIL {slug}: {exc.stderr}", file=sys.stderr)
                continue
            except RuntimeError as exc:
                print(f"FAIL link {slug}: {exc}", file=sys.stderr)
                continue

            existing.add(slice_key(epic_number, slug))
            created.append(
                {
                    "epic": epic_number,
                    "slug": slug,
                    "issue": child_number,
                    "url": f"https://github.com/{REPOSITORY}/issues/{child_number}",
                }
            )
            print(f"OK #{child_number} epic #{epic_number} {slug}")
            time.sleep(args.sleep)

    summary_path = manifest_path
    if not args.dry_run and created:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        merged = prior_created + created
        summary_path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {summary_path} ({len(created)} created, {len(skipped)} skipped)")

    if args.dry_run:
        print(f"Dry run complete ({len(skipped)} would skip as existing)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
