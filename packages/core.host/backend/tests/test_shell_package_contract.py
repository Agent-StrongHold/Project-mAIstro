"""core.shell ↔ package-contribution contract (issue #2862).

The Workshop shell renders package UI from `src/packages/manifest.json` and
decides "mounted vs requires package X" purely from the host's optional-router
report (`/health` → `optional_routers`, the same authority DegradedBanner
uses). That projection is only honest if the routers a contribution names are
routers this host actually attempts to mount — otherwise a package could ship
a manifest entry that renders "requires package X" forever, or (worse) the
name drifts silently and the mounted package still renders unmounted.

These tests pin the two halves of that seam:

- **Manifest shape** — the fields the shell registry and mount gate read
  (`id`, `label`, `requires_routers`, `nav`, `routes`) exist and are
  non-empty, so a malformed manifest fails here rather than at runtime in a
  browser.
- **Router-name contract** — every `requires_routers` entry names an optional
  router mounted in `backend/main.py`. The names are read from the mount
  call sites (the single authority for what the host attempts), not from a
  second list; this test is the consumer side of that authority, not a
  parallel one.

No route, store or authorization authority is duplicated: this asserts the
handshake between the shell's projection and the host's report; mount outcomes
themselves stay owned by `_include_optional_router` (see
test_degraded_mode_surface.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
FRONTEND_SRC = BACKEND_DIR.parent.parent / "core.shell" / "src"
MANIFEST_PATH = FRONTEND_SRC / "packages" / "manifest.json"
MAIN_PATH = BACKEND_DIR / "main.py"


def _load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def _mounted_optional_router_names() -> set[str]:
    """Module names the host passes to _include_optional_router.

    Read from main.py's literal call sites — the same lines CI's degraded-mode
    suite exercises against the real app. A router mounted by any other
    mechanism must be added here deliberately, never guessed.
    """
    source = MAIN_PATH.read_text()
    names = set(re.findall(r'_include_optional_router\(\s*app\s*,\s*"([^"]+)"', source))
    assert names, "no optional-router mount sites found in main.py — parsing drifted"
    return names


def test_manifest_exists_and_declares_at_least_one_package() -> None:
    manifest = _load_manifest()
    assert manifest["packages"], "the contribution manifest must declare packages"


def test_manifest_entries_carry_the_fields_the_shell_reads() -> None:
    manifest = _load_manifest()
    for pkg in manifest["packages"]:
        assert isinstance(pkg["id"], str) and pkg["id"], f"package id missing: {pkg}"
        assert isinstance(pkg["label"], str) and pkg["label"], f"package label missing: {pkg['id']}"
        assert isinstance(pkg["requires_routers"], list) and pkg["requires_routers"], (
            f"package {pkg['id']} must name the routers it requires"
        )
        assert isinstance(pkg["routes"], list) and pkg["routes"], (
            f"package {pkg['id']} contributes no routes — a package with no UI is not a contribution"
        )
        for route in pkg["routes"]:
            assert route["path"], f"route without path in {pkg['id']}"
            assert route["load"], f"route {pkg['id']}/{route['path']} has no loader reference"
        for nav in pkg["nav"]:
            assert nav["to"].startswith("/"), f"nav entry must be an absolute route: {nav}"


def test_every_required_router_is_one_the_host_actually_mounts() -> None:
    mounted = _mounted_optional_router_names()
    manifest = _load_manifest()
    for pkg in manifest["packages"]:
        for router in pkg["requires_routers"]:
            assert router in mounted, (
                f"package {pkg['id']} requires router {router!r}, which backend/main.py "
                f"never mounts. The shell's mounted-package report keys off the host's "
                f"optional_routers; a name that is never attempted renders 'requires "
                f"package {pkg['label']}' forever. Mount it in main.py or fix the manifest."
            )


def test_manifest_ids_are_unique_and_loader_targets_live_in_the_package_tree() -> None:
    manifest = _load_manifest()
    ids = [pkg["id"] for pkg in manifest["packages"]]
    assert len(ids) == len(set(ids)), f"duplicate package ids in the manifest: {ids}"
    for pkg in manifest["packages"]:
        package_dir = FRONTEND_SRC / "packages" / pkg["id"]
        assert package_dir.is_dir(), (
            f"package {pkg['id']} declares no directory under src/packages/"
        )
        for route in pkg["routes"]:
            loader = FRONTEND_SRC / "packages" / f"{route['load']}.tsx"
            assert loader.is_file(), (
                f"route {pkg['id']}/{route['path']} names loader {route['load']} with no "
                f"component file at {loader} (the registry's LOADERS table must import it)"
            )


def test_registry_loaders_cover_every_manifest_route() -> None:
    """The shell registry maps manifest routes to literal dynamic imports.

    A manifest route with no LOADERS entry throws at shell startup; this test
    catches the drift at CI time, where no browser exists.
    """
    manifest = _load_manifest()
    registry = (FRONTEND_SRC / "packageRegistry.ts").read_text()
    for pkg in manifest["packages"]:
        for route in pkg["routes"]:
            assert f'"{route["load"]}":' in registry, (
                f"packageRegistry.ts LOADERS has no entry for {route['load']!r} "
                f"(route {pkg['id']}/{route['path']})"
            )
