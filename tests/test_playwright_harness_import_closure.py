"""Dockerfile.playwright's frontend COPY allowlist must be import-closed.

The ``hive-conductor-e2e-ui`` job builds ``tests/Dockerfile.playwright``
with the packages root as the build context (``docker-compose.test.yml``'s
``e2e-tests`` service — the #2862 core.host/core.shell split moved the
harness fragments into ``core.shell/src`` while the in-image layout stays
``/tests/frontend/src``), and the image carries an *explicit allowlist* of
frontend files. The bundling specs esbuild-import the shipped pages from
inside the image (``SRC_ROOT`` defaults to ``/tests``), so esbuild resolves
the page's relative imports against the image's tree — not the repo tree.
One allowlisted file whose repo-relative import closure is not itself
allowlisted therefore fails the whole job at bundle time, deterministically,
with ``Could not resolve ...``.

First observed live: #2638's ``design-studio-time-travel.spec.ts`` bundles the
shipped ``DesignStudio.tsx``, whose ``../lib/designLoop`` and
``../lib/designLoopHost`` imports resolved in the repo but not in the image —
both lib files predate the spec (they shipped with #2615), so the spec's own
diff never flagged them, and the failure only surfaced in the hosted job.

Static gate semantics (conservative, matching esbuild's observable behavior):

- Explicitly type-only imports (``import type ...`` / ``export type {..}`` /
  every named specifier ``type``-marked) are erased before resolution, so they
  impose no allowlist requirement. Unmarked named imports are treated as value
  imports even if esbuild would later elide them as unused — the gate may only
  over-require, never under-require.
- Relative specifiers resolve with the usual extension chain
  (``.tsx/.ts/.css/...`` and ``/index`` barrels). Unresolvable specifiers fail
  too: the image would fail the same way.

The second test closes the other half of the failure mode: a spec may bundle
(or node-import) a frontend file nobody allowlisted, which fails identically.
All paths here are context-relative (the build-context namespace the COPY
lines themselves use: ``core.shell/src/...`` sources; specs' image-namespace
references map through ``_image_to_context``).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTEXT_ROOT = REPO_ROOT / "packages"
PKG_ROOT = REPO_ROOT / "packages/core.host"
DOCKERFILE = PKG_ROOT / "tests/Dockerfile.playwright"
E2E_DIR = PKG_ROOT / "tests/e2e"
FRONTEND_PREFIX = "core.shell/src/"
IMAGE_FRONTEND_PREFIX = "frontend/src/"


def _image_to_context(path: str) -> str:
    """Image-namespace ``frontend/src/...`` -> context-relative repo path.

    The Dockerfile copies ``core.shell/src/X`` to ``/tests/frontend/src/X``;
    specs reference the image namespace, the COPY lines the context one.
    """
    if not path.startswith(IMAGE_FRONTEND_PREFIX):
        return path
    return FRONTEND_PREFIX + path[len(IMAGE_FRONTEND_PREFIX) :]


# `COPY <src> <dest>` lines; only explicit frontend/src files are relevant.
COPY_RE = re.compile(r"^COPY (\S+) (\S+)\s*$", re.MULTILINE)

# --- value-import surfaces (these impose allowlist requirements) ------------
BRACE_IMPORT = re.compile(
    r"\bimport\s+(?:[\w$]+\s*,\s*)?\{(?P<clause>[^}]*)\}\s*from\s*[\"'](?P<spec>\.[^\"']+)[\"']"
)
DEFAULT_IMPORT = re.compile(
    r"\bimport\s+(?!\{|[\"'])(?:[\w$]+\s*(?:,\s*\{[^}]*\})?)\s*from\s*[\"'](?P<spec>\.[^\"']+)[\"']"
)
SIDE_EFFECT_IMPORT = re.compile(r"\bimport\s*[\"'](?P<spec>\.[^\"']+)[\"']")
EXPORT_FROM = re.compile(
    r"\bexport\s+(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s*from\s*[\"'](?P<spec>\.[^\"']+)[\"']"
)
DYNAMIC_IMPORT = re.compile(r"\bimport\(\s*[\"'](?P<spec>\.[^\"']+)[\"']")
# --- explicitly type-only surfaces (esbuild erases these pre-resolution) ----
TYPE_ONLY_IMPORT = re.compile(r"\bimport\s+type\b[^\"']*[\"'](?P<spec>[^\"']+)[\"']")
TYPE_ONLY_EXPORT = re.compile(r"\bexport\s+type\s*\{[^}]*\}\s*from\s*[\"'](?P<spec>\.[^\"']+)[\"']")
# CSS side-effect graph inside copied stylesheets.
CSS_IMPORT = re.compile(r"""@import\s+["'](?P<spec>\.[^"']+)["']""")

EXT_CHAIN = ("", ".tsx", ".ts", ".css", ".js", ".jsx", ".mjs")

# Spec-side references into the image tree: bundling entries name files via
# `${SRC_ROOT}/frontend/src/...`, node-side spec imports via `../../frontend/...`.
SPEC_SRC_ROOT_REF = re.compile(r"SRC_ROOT\}?/(frontend/src/[^\"'`\\)]+)")
SPEC_RELATIVE_REF = re.compile(r"[\"'](?:\.\./)+(frontend/src/[^\"']+)[\"']")


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", text)


def _clause_is_type_only(clause: str | None) -> bool:
    """True when every named specifier is explicitly ``type``-marked."""
    if clause is None:
        return False
    parts = [p.strip() for p in clause.split(",") if p.strip()]
    return bool(parts) and all(p.startswith("type ") for p in parts)


def _value_import_specs(text: str) -> set[str]:
    """Relative specifiers esbuild must resolve when bundling ``text``."""
    text = _strip_comments(text)
    type_only = {m.group("spec") for m in TYPE_ONLY_IMPORT.finditer(text)}
    type_only |= {m.group("spec") for m in TYPE_ONLY_EXPORT.finditer(text)}
    specs: set[str] = set()
    for pattern in (
        BRACE_IMPORT,
        DEFAULT_IMPORT,
        SIDE_EFFECT_IMPORT,
        EXPORT_FROM,
        DYNAMIC_IMPORT,
        CSS_IMPORT,
    ):
        for m in pattern.finditer(text):
            spec = m.group("spec")
            if spec in type_only:
                continue
            clause = m.groupdict().get("clause")
            if _clause_is_type_only(clause):
                continue
            specs.add(spec)
    return specs


def _resolve(spec: str, base_dir: Path) -> str | None:
    """Resolve ``spec`` against ``base_dir``; return a context-relative path."""
    base = os.path.normpath(str(base_dir / spec))
    for ext in EXT_CHAIN:
        candidate = Path(base + ext)
        if candidate.is_file():
            return candidate.relative_to(CONTEXT_ROOT).as_posix()
    return None


def _allowlisted_frontend_files() -> set[str]:
    """Context-relative paths of the allowlisted frontend files."""
    return {
        source
        for source, _dest in COPY_RE.findall(DOCKERFILE.read_text(encoding="utf-8"))
        if source.startswith(FRONTEND_PREFIX)
    }


def _import_closure(roots: set[str]) -> tuple[set[str], dict[str, str], set[str]]:
    """Walk the value-import closure of ``roots`` inside frontend/src.

    Returns (visited files, direct importer of each visited file, specifiers
    that do not resolve to any repo file).
    """
    visited: set[str] = set()
    importer: dict[str, str] = {}
    unresolved: set[str] = set()
    frontier = sorted(roots)
    while frontier:
        current = frontier.pop()
        if current in visited:
            continue
        visited.add(current)
        text = (CONTEXT_ROOT / current).read_text(encoding="utf-8", errors="replace")
        base_dir = (CONTEXT_ROOT / current).parent
        for spec in _value_import_specs(text):
            resolved = _resolve(spec, base_dir)
            if resolved is None:
                unresolved.add(f"{current}: {spec}")
                continue
            importer.setdefault(resolved, current)
            if resolved not in visited:
                frontier.append(resolved)
    return visited, importer, unresolved


def test_allowlisted_frontend_files_form_an_import_closed_image() -> None:
    """Every allowlisted frontend file's import closure must be allowlisted.

    Each allowlisted file is a potential esbuild bundle root for some spec,
    and esbuild resolves relative imports inside the image — a closure file
    missing from the COPY allowlist is a deterministic ``Could not resolve``
    build failure of the whole hive-conductor-e2e-ui job.
    """
    allowlist = _allowlisted_frontend_files()
    assert allowlist, (
        "Dockerfile.playwright lost every frontend/src COPY line; the "
        "harness image has nothing to bundle and this gate lost its anchor"
    )
    closure, importer, unresolved = _import_closure(allowlist)
    assert not unresolved, (
        "Allowlisted frontend files import specifiers that resolve to no repo "
        f"file (the image bundle would fail the same way): {sorted(unresolved)}"
    )
    missing = sorted((path, importer.get(path, "?")) for path in closure - allowlist)
    assert not missing, (
        "Dockerfile.playwright's frontend COPY allowlist is not import-closed. "
        "These files are imported (transitively) by allowlisted files but are "
        "not copied into the harness image, so esbuild fails the "
        "hive-conductor-e2e-ui job at bundle time with 'Could not resolve' "
        f"(missing file -> direct importer): {missing}. Add each file as a "
        "COPY core.shell/src/... line next to its importer."
    )


def test_every_spec_referenced_frontend_file_is_allowlisted() -> None:
    """Bundling/node imports in the specs must name allowlisted files.

    The other half of the incident class: a spec that imports a frontend file
    absent from the image dies the same way ('Could not resolve', or node's
    'Cannot find module' for spec-level relative imports) before any
    assertion runs.
    """
    allowlist = _allowlisted_frontend_files()
    referenced: dict[str, list[str]] = {}
    for spec_path in sorted(E2E_DIR.glob("*.spec.ts")):
        text = spec_path.read_text(encoding="utf-8")
        for pattern in (SPEC_SRC_ROOT_REF, SPEC_RELATIVE_REF):
            for raw in pattern.findall(text):
                resolved = _resolve(_image_to_context(raw), CONTEXT_ROOT)
                assert resolved is not None, (
                    f"{spec_path.name} references {raw}, which resolves to no "
                    "repo file — the harness bundle would fail in the image "
                    "and in the repo alike"
                )
                if resolved not in allowlist:
                    referenced.setdefault(resolved, []).append(spec_path.name)
    assert not referenced, (
        "Specs reference frontend files that Dockerfile.playwright does not "
        f"COPY into the harness image (file -> referencing specs): "
        f"{sorted(referenced.items())}. Copy the file or the referencing spec "
        "fails at import/bundle time in hive-conductor-e2e-ui."
    )
