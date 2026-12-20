"""Mutation-grade unit tests for maistro_bootstrap.materialize."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from maistro_bootstrap import delivery as delivery_mod
from maistro_bootstrap import materialize as mat_mod
from maistro_bootstrap.materialize import (
    _materialize_delivery,
    _next_compose_command,
    _relative_base_compose_path,
    _write_entrypoint,
    _write_json,
    _write_yaml,
    materialize_install_artifacts,
)


def _minimal_plan(
    repo_root: str | None = None, *, delivery_mode: str = "image_pull"
) -> dict[str, object]:
    return {
        "repo_root": repo_root,
        "answers": {
            "z_key": 1,
            "a_key": 2,
            "delivery_mode": delivery_mode,
        },
        "generated_artifacts": {
            "compose_override_preview": {"z_svc": {}, "a_svc": {}},
            "tutorial_todo": ["step 1"],
            "sandbox_policy": {"z": 1, "a": 2},
            "bootstrap_users": [],
            "delivery": {"container_runtime": "docker"},
            "reactor": {"first_agents": []},
            "identity_root": {},
            "unsupported_options": {},
        },
    }


def test_json_and_yaml_formatting_contracts(tmp_path: Path) -> None:
    jp = tmp_path / "out.json"
    _write_json(jp, {"b": 1, "a": 2})
    raw_json = jp.read_text(encoding="utf-8")
    assert raw_json == '{\n  "a": 2,\n  "b": 1\n}\n'

    yp = tmp_path / "out.yaml"
    _write_yaml(yp, {"z": 1, "a": 2})
    raw_yaml = yp.read_text(encoding="utf-8")
    assert raw_yaml.index("z:") < raw_yaml.index("a:")


def test_next_compose_command_and_entrypoint_chmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "<path-to-docker-compose.yml>" in _next_compose_command(None, "docker")
    assert "-f ../docker-compose.yml " in _next_compose_command("../docker-compose.yml", "podman")

    # Existing executable file keeps exact mode (kills | -> +, ^, -)
    sh = tmp_path / "install.sh"
    sh.write_text("#!/bin/sh\n", encoding="utf-8")
    sh.chmod(0o755)
    mode_before = stat.S_IMODE(sh.stat().st_mode)
    _write_entrypoint(sh, None, "docker")
    assert stat.S_IMODE(sh.stat().st_mode) == mode_before

    # os.name == non-interned "nt" skips chmod (kills != -> >= and is not)
    sh_nt = tmp_path / "install_nt.sh"
    sh_nt.write_text("", encoding="utf-8")
    sh_nt.chmod(0o644)
    monkeypatch.setattr(mat_mod.os, "name", "".join(["n", "t"]))
    _write_entrypoint(sh_nt, None, "docker")
    assert not (sh_nt.stat().st_mode & stat.S_IXUSR)

    # os.name == "aaa" (< "nt") still chmods (kills != -> >)
    monkeypatch.setattr(mat_mod.os, "name", "aaa")
    _write_entrypoint(sh_nt, None, "docker")
    assert bool(sh_nt.stat().st_mode & stat.S_IXUSR)


def test_materialize_install_artifacts_and_delivery_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nested target_dir creates parents (L88) + non-list tutorial_todo handled cleanly (L92)
    # + yaml files written as YAML not JSON (L110)
    plan = _minimal_plan(repo_root=None)
    plan["generated_artifacts"]["tutorial_todo"] = "not-a-list"  # type: ignore[index]
    nested_target = tmp_path / "deep" / "nested"
    written = materialize_install_artifacts(plan, nested_target)
    assert nested_target.is_dir()
    assert (nested_target / "tutorial-todo.md").read_text(
        encoding="utf-8"
    ).strip() == "# Maistro first-run setup"
    ans_yaml = (nested_target / "install-answers.yaml").read_text(encoding="utf-8")
    assert not ans_yaml.lstrip().startswith("{")
    assert ans_yaml.index("z_key:") < ans_yaml.index("a_key:")
    assert any(p.name == "Makefile" for p in written)

    # _relative_base_compose_path branches (L183, L186, L190)
    assert _relative_base_compose_path(None, nested_target) is None
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert _relative_base_compose_path(str(empty_repo), nested_target) is None

    repo = tmp_path / "repo"
    repo.mkdir()
    compose = repo / "docker-compose.yml"
    compose.write_text(
        "services:\n  z_app:\n    image: app:1\n  a_db:\n    image: pg:18\n", encoding="utf-8"
    )
    rel = _relative_base_compose_path(str(repo), nested_target)
    assert rel is not None and rel.endswith("docker-compose.yml")

    monkeypatch.setattr(
        mat_mod.os.path,
        "relpath",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("cross-drive")),
    )
    assert _relative_base_compose_path(str(repo), nested_target) == compose.as_posix()
    monkeypatch.undo()

    # _materialize_delivery: repo_root=None vs set (L153), non-interned "image_pull" vs "aaa_mode" (L165), sort_keys=False (L177)
    rev_calls: list[Path] = []
    monkeypatch.setattr(
        delivery_mod,
        "git_revision",
        lambda p: rev_calls.append(p) or "deadbeef",
    )
    out_none = _materialize_delivery(_minimal_plan(repo_root=None), nested_target, None)
    assert rev_calls == []
    assert [p.name for p in out_none] == ["Makefile"]

    out_aaa = _materialize_delivery(
        _minimal_plan(repo_root=str(repo), delivery_mode="aaa_mode"), nested_target, rel
    )
    assert len(rev_calls) == 1
    assert [p.name for p in out_aaa] == ["Makefile"]

    non_interned_mode = "".join(["image_", "pull"])
    out_pull = _materialize_delivery(
        _minimal_plan(repo_root=str(repo), delivery_mode=non_interned_mode), nested_target, rel
    )
    assert [p.name for p in out_pull] == ["Makefile", "compose.install.yml"]
    compose_install = (nested_target / "compose.install.yml").read_text(encoding="utf-8")
    assert compose_install.index("z_app:") < compose_install.index("a_db:")
