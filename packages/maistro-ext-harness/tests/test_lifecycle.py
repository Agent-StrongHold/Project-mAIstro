"""The lifecycle simulation: order, containment, cancellation, release (#974)."""

from __future__ import annotations

import inspect
import json
import sys
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from maistro_ext_harness import (
    EntrypointMissing,
    ExtensionHost,
    HandlerMissing,
    HandlerRaised,
    InvocationCancelled,
    ManifestRejected,
    SubjectNotDiscovered,
)
from maistro_ext_harness.lifecycle import _call


def _load(root: Path) -> tuple[ExtensionHost, object, object, object]:
    host = ExtensionHost()
    discovered = host.discover(root)
    manifest = host.validate(discovered)
    grant = host.grants_for(manifest)
    return host, discovered, manifest, host.load(discovered, manifest, grant)


def test_discover_requires_a_manifest(tmp_path: Path) -> None:
    with pytest.raises(SubjectNotDiscovered, match=r"no extension\.json"):
        ExtensionHost().discover(tmp_path)
    with pytest.raises(SubjectNotDiscovered, match="not a directory"):
        ExtensionHost().discover(tmp_path / "absent")


def test_validation_precedes_any_extension_code(import_bomb: Callable[..., Path]) -> None:
    """The import bomb: its plugin writes a sentinel file at import time.

    Validation must reject the broken manifest without the module ever
    loading — the sentinel proves whether extension code ran.
    """
    root = import_bomb()
    host = ExtensionHost()
    discovered = host.discover(root)
    with pytest.raises(ManifestRejected):
        host.validate(discovered)
    sentinel = root / "src" / "acme_widget" / "bomb-detonated"
    assert not sentinel.exists(), "extension code executed before validation"


def test_load_stage_is_the_first_code_that_runs(
    tmp_path: Path, valid_manifest: dict, import_bomb: Callable[..., Path]
) -> None:
    root = import_bomb()
    # Fix the manifest so validation passes; only the load stage may detonate.
    (root / "extension.json").write_text(json.dumps(valid_manifest), encoding="utf-8")
    host = ExtensionHost()
    discovered = host.discover(root)
    manifest = host.validate(discovered)
    grant = host.grants_for(manifest)
    loaded = host.load(discovered, manifest, grant)
    host.release(loaded)
    assert (root / "src" / "acme_widget" / "bomb-detonated").exists()


def test_missing_entrypoint_object_is_typed(
    valid_manifest: dict, make_extension: Callable[..., Path]
) -> None:
    # A distinct package name: this test deliberately leaves its module in
    # sys.modules (the load failed before a release was possible), and a
    # shared name would leak the cached conforming module into later tests.
    manifest = {
        **valid_manifest,
        "entrypoint": {"module": "absent_obj.plugin", "object": "ABSENT"},
    }
    root = make_extension(manifest=manifest, package="absent_obj")
    host = ExtensionHost()
    discovered = host.discover(root)
    loaded_manifest = host.validate(discovered)
    grant = host.grants_for(loaded_manifest)
    with pytest.raises(EntrypointMissing, match="ABSENT"):
        host.load(discovered, loaded_manifest, grant)


def test_handler_failure_is_contained_with_cause(raising_extension: Path) -> None:
    host, _discovered, _manifest, loaded = _load(raising_extension)
    try:
        with pytest.raises(HandlerRaised) as excinfo:
            host.invoke(loaded)
        assert isinstance(excinfo.value.__cause__, RuntimeError)
        # The host stays usable: a second invoke still raises the typed error,
        # it does not crash the host.
        with pytest.raises(HandlerRaised):
            host.invoke(loaded)
    finally:
        host.release(loaded)


def test_cancellation_refuses_the_call_before_the_handler_runs(
    make_extension: Callable[..., Path], valid_manifest: dict
) -> None:
    root = make_extension(manifest={**valid_manifest, "capabilities": ["run.read"]})
    host, _discovered, _manifest, loaded = _load(root)
    try:
        loaded.request_cancel()
        assert loaded.context.invocation is not None
        assert loaded.context.invocation.cancel_requested is True
        with pytest.raises(InvocationCancelled):
            host.invoke(loaded)
        assert loaded.module.CALLS == [], "handler ran despite cancellation"
    finally:
        host.release(loaded)


def test_release_evicts_the_extension_modules(make_extension: Callable[..., Path]) -> None:
    root = make_extension()
    host, _discovered, _manifest, loaded = _load(root)
    prefix = loaded.module.__name__.split(".")[0]
    host.release(loaded)
    assert not [name for name in sys.modules if name.startswith(prefix + ".")]


def test_handlers_with_a_first_parameter_receive_the_context(
    make_extension: Callable[..., Path],
) -> None:
    """The M9-A2 bridge: a handler whose signature declares a first parameter
    gets the context object; the reference zero-argument shape keeps working."""
    plugin = """
PLUGIN: dict[str, object] = {"kind": "tool", "handler": "observe"}

_SEEN: list[object] = []


def observe(context: object) -> str:
    _SEEN.append(context)
    return "observed"


HANDLERS: dict[str, object] = {"observe": observe}
"""
    root = make_extension(plugin_source=plugin)
    host, _discovered, _manifest, loaded = _load(root)
    try:
        result = host.invoke(loaded)
        assert result == "observed"
        seen = loaded.module._SEEN
        assert len(seen) == 1
        assert seen[0] is loaded.context
    finally:
        host.release(loaded)


def test_discovered_extension_is_frozen_and_load_fixtures_is_keyword_only(
    make_extension: Callable[..., Path],
) -> None:
    root = make_extension()
    discovered = ExtensionHost().discover(root)
    with pytest.raises(FrozenInstanceError):
        discovered.root = root  # type: ignore[misc]

    params = inspect.signature(ExtensionHost.load).parameters
    assert params["fixtures"].kind is inspect.Parameter.KEYWORD_ONLY


def test_resolve_handler_handles_non_dict_table_missing_and_non_callable(
    make_extension: Callable[..., Path], valid_manifest: dict
) -> None:
    # Non-dict HANDLERS falls back to module attribute
    non_dict_plugin = """
PLUGIN = {"kind": "tool", "handler": "fallback_fn"}
HANDLERS = "not-a-dict"
def fallback_fn() -> str:
    return "from-module-attr"
"""
    root1 = make_extension(
        manifest={
            **valid_manifest,
            "entrypoint": {"module": "nondict_ext.plugin", "object": "PLUGIN"},
        },
        package="nondict_ext",
        plugin_source=non_dict_plugin,
    )
    host, _, _, loaded1 = _load(root1)
    try:
        assert host.invoke(loaded1) == "from-module-attr"
    finally:
        host.release(loaded1)

    # Missing handler raises HandlerMissing
    missing_plugin = """
PLUGIN = {"kind": "tool", "handler": "does_not_exist"}
HANDLERS = {}
"""
    root2 = make_extension(
        manifest={
            **valid_manifest,
            "entrypoint": {"module": "missing_handler_ext.plugin", "object": "PLUGIN"},
        },
        package="missing_handler_ext",
        plugin_source=missing_plugin,
    )
    host2, _, _, loaded2 = _load(root2)
    try:
        with pytest.raises(HandlerMissing, match="does_not_exist"):
            host2.invoke(loaded2)
    finally:
        host2.release(loaded2)

    # Non-callable handler raises HandlerMissing
    non_callable_plugin = """
PLUGIN = {"kind": "tool", "handler": "bad_obj"}
bad_obj = 12345
"""
    root3 = make_extension(
        manifest={
            **valid_manifest,
            "entrypoint": {"module": "noncallable_ext.plugin", "object": "PLUGIN"},
        },
        package="noncallable_ext",
        plugin_source=non_callable_plugin,
    )
    host3, _, _, loaded3 = _load(root3)
    try:
        with pytest.raises(HandlerMissing, match="not callable"):
            host3.invoke(loaded3)
    finally:
        host3.release(loaded3)


def test_call_handles_optional_defaults_eq_all_defaults_and_uninspectable_callables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EqAll:
        def __eq__(self, other: object) -> bool:
            return True

    # Defaulted positional arg must NOT receive context (kills L209 and -> or & is -> ==)
    seen: list[object] = []

    def optional_handler(ctx: object = _EqAll()) -> str:
        seen.append(ctx)
        return "optional"

    assert _call(optional_handler, object()) == "optional"  # type: ignore[arg-type]
    assert isinstance(seen[0], _EqAll)

    # Uninspectable handlers raising TypeError or ValueError fall back to zero-arg call
    for exc_cls in (TypeError, ValueError):
        calls: list[str] = []

        def _boom(_fn: object, _cls: type[Exception] = exc_cls) -> object:
            raise _cls("no signature")

        monkeypatch.setattr(inspect, "signature", _boom)
        assert _call(lambda _c=calls: (_c.append("ok"), "zero")[1], object()) == "zero"  # type: ignore[arg-type]
        assert calls == ["ok"]


def test_import_with_path_prepends_extension_root_at_index_zero(
    tmp_path: Path,
    make_extension: Callable[..., Path],
    valid_manifest: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Create a decoy package earlier on sys.path; insert(0, package_root) must beat index 0
    decoy_root = tmp_path / "decoy"
    decoy_pkg = decoy_root / "shadow_pkg"
    decoy_pkg.mkdir(parents=True)
    (decoy_pkg / "__init__.py").write_text("", encoding="utf-8")
    (decoy_pkg / "plugin.py").write_text(
        'PLUGIN = {"kind": "tool", "handler": "run"}\ndef run(): return "DECOY"\n',
        encoding="utf-8",
    )
    real_plugin = 'PLUGIN = {"kind": "tool", "handler": "run"}\ndef run(): return "REAL"\n'
    root = make_extension(
        manifest={
            **valid_manifest,
            "entrypoint": {"module": "shadow_pkg.plugin", "object": "PLUGIN"},
        },
        package="shadow_pkg",
        plugin_source=real_plugin,
    )
    monkeypatch.syspath_prepend(str(decoy_root))
    host, _, _, loaded = _load(root)
    try:
        assert host.invoke(loaded) == "REAL"
    finally:
        host.release(loaded)
