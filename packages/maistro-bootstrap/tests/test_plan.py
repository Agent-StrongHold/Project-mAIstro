"""Golden-style tests for install plan builder (no Docker required)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from maistro_bootstrap.materialize import materialize_install_artifacts
from maistro_bootstrap.plan import (
    DEFAULT_CURL_INSTALL_URL,
    build_install_plan,
    effective_runtime,
    run_apply_spec,
    shell_script_from_plan,
)
from maistro_bootstrap.schema import parse_answers_dict


def test_plan_includes_compose_profile_hints() -> None:
    raw = {
        "schema_version": "1",
        "features": ["llm_proxy", "observability"],
        "stack_bringup": "none",
    }
    answers = parse_answers_dict(raw)
    plan = build_install_plan(answers, repo_root=Path("/tmp/x"))
    hints = plan.get("compose_profile_hints", [])
    assert any("llm_proxy" in h for h in hints)
    assert any("observability" in h for h in hints)


@pytest.mark.ac("SPEC-180/AC-1")
def test_golden_plan_shape() -> None:
    raw = {
        "schema_version": "1",
        "features": ["core_lib"],
        "stack_bringup": "none",
        "deployment_tier": "proxmox",
    }
    plan = build_install_plan(parse_answers_dict(raw), repo_root=None)
    assert plan["kind"] == "maistro_install_plan"
    assert "compose_profile_hints" in plan
    assert any("Proxmox" in n for n in plan["preview_notes"])


def test_plan_includes_uv_sync_for_core_lib() -> None:
    raw = {
        "schema_version": "1",
        "features": ["core_lib"],
        "stack_bringup": "none",
    }
    answers = parse_answers_dict(raw)
    plan = build_install_plan(answers, repo_root=Path("/tmp/fake-root"))
    lines = "\n".join(plan["shell_commands"])
    assert "uv sync" in lines


def test_plan_uses_updateable_root_copier_dispatcher() -> None:
    answers = parse_answers_dict(
        {
            "schema_version": "1",
            "product": "autonoetic",
            "stack_bringup": "none",
        }
    )

    plan = build_install_plan(
        answers,
        repo_root=Path("/tmp/maistro-root"),
        copier_dest="../my product",
    )

    assert plan["copier_command"] == (
        "uv run copier copy --data product_template=autonoetic "
        "https://github.com/Agent-StrongHold/Project-mAIstro.git '../my product'"
    )


def test_apply_spec_when_root_full_and_repo_root() -> None:
    raw = {
        "schema_version": "1",
        "features": [],
        "stack_bringup": "root_full",
        "container_runtime": "docker",
    }
    answers = parse_answers_dict(raw)
    fake = Path("/tmp/maistro-fake-root")
    plan = build_install_plan(answers, repo_root=fake)
    spec = plan["apply_spec"]
    assert spec is not None
    assert spec["cwd"] == str(fake)
    assert spec["argv"] == ["docker", "compose", "build", "--pull", "never"]


def test_apply_spec_podman_runtime() -> None:
    raw = {
        "schema_version": "1",
        "features": [],
        "stack_bringup": "root_full",
        "container_runtime": "podman",
    }
    answers = parse_answers_dict(raw)
    plan = build_install_plan(answers, repo_root=Path("/tmp/x"))
    assert plan["apply_spec"]["argv"][0] == "podman"


def test_stub_manifest_preview_for_llm_proxy() -> None:
    raw = {
        "schema_version": "1",
        "features": ["llm_proxy"],
        "stack_bringup": "none",
    }
    answers = parse_answers_dict(raw)
    plan = build_install_plan(answers, repo_root=None)
    joined = " ".join(plan["preview_notes"])
    assert "litellm" in joined.lower() or "preview" in joined.lower()


def test_golden_plan_root_full_without_repo_root_has_no_apply_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("maistro_bootstrap.plan.find_maistro_engine_root", lambda: None)
    plan = build_install_plan(
        parse_answers_dict({"schema_version": "1", "stack_bringup": "root_full"})
    )

    assert plan["repo_root"] is None
    assert plan["apply_spec"] is None
    missing_root_note = (
        "stack_bringup=root_full: [preview] Repo root not found — set MAISTRO_REPO_ROOT "
        "or run from inside maistro-engine; apply will not run."
    )
    assert plan["shell_commands"][0] == "# === maistro-install plan (default: print only) ==="
    assert f"# {missing_root_note}" in plan["shell_commands"]
    assert missing_root_note in plan["preview_notes"]


def test_golden_plan_observability_and_gateway_preview_notes() -> None:
    plan = build_install_plan(
        parse_answers_dict(
            {
                "schema_version": "1",
                "features": ["observability"],
                "llm_gateway": "other",
                "observability_backend": "langfuse_v3",
                "stack_bringup": "none",
            }
        ),
        repo_root=Path("/tmp/maistro-root"),
    )

    assert [
        note for note in plan["preview_notes"] if "langfuse" in note or "llm_gateway=other" in note
    ] == [
        "[preview] Root compose includes `langfuse`; choosing Arize or Langfuse v2/v3 in answers "
        "is a manifest hint until matching services are added to compose.",
        "observability=langfuse_v3: [preview] Stack includes `langfuse` service; "
        "image major version pinning is a separate compose change.",
        "llm_gateway=other: [preview] No alternate gateway merged in Tier 0; "
        "use direct SDK calls or add a compose profile later.",
    ]
    assert plan["compose_profile_hints"] == [
        "# Compose profile stub (root docker-compose.yml is always-on today):",
        "# When profiles land: COMPOSE_PROFILES=llm,observability docker compose up -d",
        "# See docs/install/compose-slices.example.yml",
        "# [preview] feature observability → future profile `observability` toggles Langfuse slice.",
    ]


def test_plan_includes_environment_and_generated_artifacts() -> None:
    raw = {
        "schema_version": "1",
        "sandbox_profile": "safe",
        "admin_user": "root-admin",
        "daily_driver_user": "alice",
        "additional_users": ["bob"],
        "first_agents": ["guide", "builder"],
        "delivery_mode": "image_pull",
        "crypto_profile": "distributed_identity_root",
    }
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))
    assert "admin_available" in plan["environment"]
    artifacts = plan["generated_artifacts"]
    assert artifacts["bootstrap_users"] == ["root-admin", "alice", "bob"]
    assert artifacts["curl_entrypoint_url"] == DEFAULT_CURL_INSTALL_URL
    assert "gist.githubusercontent.com" in artifacts["curl_entrypoint"]
    assert artifacts["reactor"]["first_agents"] == ["guide", "builder"]
    assert artifacts["delivery"]["mode"] == "image_pull"
    assert artifacts["delivery"]["images"]["enabled"] is True
    assert artifacts["identity_root"]["default"] is True
    assert artifacts["identity_root"]["materialize"] is True
    assert "build from source" in artifacts["unsupported_options"]["handoff"]
    assert artifacts["sandbox_policy"]["docker_socket_mount"] is False
    service = artifacts["compose_override_preview"]["services"]["maistro-reactor"]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    # A service with neither image: nor build: fails `docker compose config`
    # when the override is merged by install.sh.
    assert "image" in service or "build" in service
    assert service["profiles"] == ["reactor"]
    assert any("sandbox_profile=safe" in note for note in plan["preview_notes"])


def test_developer_sandbox_points_unsupported_options_to_source_build() -> None:
    raw = {"schema_version": "1", "sandbox_profile": "developer"}
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))
    assert any("no privileged containers" in note for note in plan["preview_notes"])
    artifacts = plan["generated_artifacts"]
    assert artifacts["sandbox_policy"]["host_privileged"] is False
    assert artifacts["sandbox_policy"]["docker_socket_mount"] is False
    service = artifacts["compose_override_preview"]["services"]["maistro-reactor"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["cap_drop"] == ["ALL"]


def test_unsafe_host_profile_is_rejected_by_schema() -> None:
    raw = {"schema_version": "1", "sandbox_profile": "unsafe_host"}
    with pytest.raises(ValueError):
        parse_answers_dict(raw)


def test_no_crypto_profile_removes_identity_root_materialization() -> None:
    raw = {"schema_version": "1", "crypto_profile": "no_crypto"}
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))
    identity_root = plan["generated_artifacts"]["identity_root"]
    assert identity_root["default"] is False
    assert identity_root["materialize"] is False
    assert any("crypto_profile=no_crypto" in note for note in plan["preview_notes"])


def test_full_all_crypto_profile_is_explicit() -> None:
    raw = {"schema_version": "1", "crypto_profile": "full_all_crypto"}
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))
    assert plan["generated_artifacts"]["identity_root"]["profile"] == "full_all_crypto"
    assert any("full_all_crypto" in note for note in plan["preview_notes"])


def test_materialize_install_artifacts_writes_reviewable_files(tmp_path: Path) -> None:
    raw = {
        "schema_version": "1",
        "admin_user": "admin",
        "daily_driver_user": "driver",
        "first_agents": ["guide"],
    }
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))

    written = materialize_install_artifacts(plan, tmp_path)

    names = {path.name for path in written}
    assert "install-plan.json" in names
    assert "install-answers.yaml" in names
    assert "compose.override.yml" in names
    assert "sandbox-policy.json" in names
    assert "bootstrap-users.json" in names
    assert "first-agents.json" in names
    assert "delivery.json" in names
    assert "identity-root.json" in names
    assert "unsupported-options.json" in names
    assert "tutorial-todo.md" in names
    assert "install.sh" in names
    assert "install.ps1" in names
    assert "driver" in (tmp_path / "bootstrap-users.json").read_text(encoding="utf-8")
    assert "image_pull" in (tmp_path / "delivery.json").read_text(encoding="utf-8")
    assert "MAISTRO_CRYPTO_PROFILE" in (tmp_path / "compose.override.yml").read_text(
        encoding="utf-8"
    )
    assert "Maistro first-run setup" in (tmp_path / "tutorial-todo.md").read_text(encoding="utf-8")
    assert "Set-Location $PSScriptRoot" in (tmp_path / "install.ps1").read_text(encoding="utf-8")
    if os.name != "nt":
        assert (tmp_path / "install.sh").stat().st_mode & 0o100


def test_source_build_delivery_has_same_behavior_contract() -> None:
    raw = {"schema_version": "1", "delivery_mode": "source_build"}
    plan = build_install_plan(parse_answers_dict(raw), repo_root=Path("/tmp/x"))
    delivery = plan["generated_artifacts"]["delivery"]
    assert delivery["mode"] == "source_build"
    assert delivery["source"]["enabled"] is True
    assert delivery["images"]["enabled"] is False
    assert "same answers" in delivery["behavior_contract"]
    assert any("takes longer" in note for note in plan["preview_notes"])
    service = plan["generated_artifacts"]["compose_override_preview"]["services"]["maistro-reactor"]
    assert service["environment"]["MAISTRO_DELIVERY_MODE"] == "source_build"


# --- container runtime selection (#1820) -------------------------------------


def test_effective_runtime_explicit_selection_survives() -> None:
    """An explicit docker/podman answer is the resolved runtime, untouched."""
    for runtime in ("docker", "podman"):
        answers = parse_answers_dict({"container_runtime": runtime})
        assert effective_runtime(answers) == runtime


def test_effective_runtime_auto_policy_is_documented_and_deterministic() -> None:
    """`auto` resolves by the documented policy: the Podman-oriented
    deployment tier selects podman; every other tier selects docker. The
    policy must not depend on what happens to be installed — it is a pure
    function of the answers, so the same fixture always plans the same
    runtime."""
    assert (
        effective_runtime(
            parse_answers_dict({"container_runtime": "auto", "deployment_tier": "local_podman"})
        )
        == "podman"
    )
    for tier in ("local_docker", "vm", "lxc", "proxmox", "bare_metal"):
        answers = parse_answers_dict({"container_runtime": "auto", "deployment_tier": tier})
        assert effective_runtime(answers) == "docker", tier
    # the schema default tier (local_docker) resolves like its explicit spelling
    assert effective_runtime(parse_answers_dict({"container_runtime": "auto"})) == "docker"


def test_plan_delivery_artifact_records_resolved_and_selected_runtime() -> None:
    """delivery.json carries both the resolved runtime (what install.sh and
    the generated artifacts must honor) and the raw selection (what the
    operator chose) — the machine-written pair the shell installer greps."""
    plan = build_install_plan(parse_answers_dict({"container_runtime": "podman"}), repo_root=None)
    delivery = plan["generated_artifacts"]["delivery"]
    assert delivery["container_runtime"] == "podman"
    assert delivery["container_runtime_selection"] == "podman"

    plan = build_install_plan(parse_answers_dict({"container_runtime": "auto"}), repo_root=None)
    delivery = plan["generated_artifacts"]["delivery"]
    assert delivery["container_runtime"] == "docker"  # default tier resolves by policy
    assert delivery["container_runtime_selection"] == "auto"


def test_materialized_delivery_json_names_the_resolved_runtime(tmp_path: Path) -> None:
    """install.sh reads the selection from delivery.json — so the materialized
    file, not just the in-memory plan, must carry the resolved value."""
    answers = parse_answers_dict({"container_runtime": "podman"})
    plan = build_install_plan(answers, repo_root=None)
    target = tmp_path / "out"
    materialize_install_artifacts(plan, target)
    import json

    delivery = json.loads((target / "delivery.json").read_text(encoding="utf-8"))
    assert delivery["container_runtime"] == "podman"
    assert delivery["container_runtime_selection"] == "podman"


def _fresh(s: str) -> str:
    """Return an equal but freshly allocated (non-interned) str to defeat `is` mutations."""
    return s.encode("ascii").decode("ascii")


def test_plan_contracts_compose_addons_preface_notes_and_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # compose_addons preview lookup + podman preface (and absent when no addons)
    plan_addon = build_install_plan(
        parse_answers_dict(
            {
                "schema_version": "1",
                "compose_addons": ["hive_phoenix", "unknown_addon"],
                "observability_backend": _fresh("arize"),
                "llm_gateway": _fresh("other"),
                "install_surface": _fresh("curl"),
                "delivery_mode": _fresh("image_pull"),
                "sandbox_profile": _fresh("safe"),
                "crypto_profile": _fresh("distributed_identity_root"),
                "stack_bringup": _fresh("root_full"),
                "container_runtime": _fresh("podman"),
            }
        ),
        repo_root=Path("/tmp/maistro-root"),
    )
    assert plan_addon["plan_version"] == 1
    assert any("Phoenix fragment" in n for n in plan_addon["preview_notes"])
    assert any("observability=arize:" in n for n in plan_addon["preview_notes"])
    assert any("llm_gateway=other:" in n for n in plan_addon["preview_notes"])
    assert any("install_surface=curl:" in n for n in plan_addon["preview_notes"])
    assert any("delivery_mode=image_pull:" in n for n in plan_addon["preview_notes"])
    assert any("sandbox_profile=safe:" in n for n in plan_addon["preview_notes"])
    assert any(
        "crypto_profile=distributed_identity_root:" in n for n in plan_addon["preview_notes"]
    )
    assert any("stack_bringup=root_full: --apply runs" in n for n in plan_addon["preview_notes"])
    assert any("Podman" in line or "podman" in line for line in plan_addon["shell_commands"])
    assert plan_addon["apply_spec"]["argv"][0] == "podman"
    svc = plan_addon["generated_artifacts"]["compose_override_preview"]["services"][
        "maistro-reactor"
    ]
    assert svc["pids_limit"] == 512
    assert svc["read_only"] is True
    assert plan_addon["generated_artifacts"]["sandbox_policy"]["no_new_privileges"] is True
    assert plan_addon["generated_artifacts"]["delivery"]["source"]["enabled"] is False
    assert plan_addon["generated_artifacts"]["delivery"]["images"]["enabled"] is True
    assert plan_addon["generated_artifacts"]["identity_root"]["default"] is True
    assert plan_addon["generated_artifacts"]["identity_root"]["materialize"] is True

    # Negative / opposite branches with freshly decoded non-interned strings
    monkeypatch.setattr("maistro_bootstrap.plan.find_maistro_engine_root", lambda: None)
    plan_checkout = build_install_plan(
        parse_answers_dict(
            {
                "schema_version": "1",
                "compose_addons": [],
                "observability_backend": _fresh("none"),
                "llm_gateway": _fresh("direct"),
                "install_surface": _fresh("checkout"),
                "delivery_mode": _fresh("source_build"),
                "sandbox_profile": _fresh("developer"),
                "crypto_profile": _fresh("no_crypto"),
                "stack_bringup": _fresh("none"),
                "container_runtime": _fresh("auto"),
                "deployment_tier": _fresh("local_podman"),
            }
        ),
        repo_root=None,
    )
    assert not any("install_surface=curl:" in n for n in plan_checkout["preview_notes"])
    assert not any("observability=arize:" in n for n in plan_checkout["preview_notes"])
    assert not any("llm_gateway=other:" in n for n in plan_checkout["preview_notes"])
    assert not any("stack_bringup=root_full:" in n for n in plan_checkout["preview_notes"])
    assert not any("Phoenix fragment" in n for n in plan_checkout["preview_notes"])
    assert not any("podman" in line.lower() for line in plan_checkout["shell_commands"])
    assert plan_checkout["apply_spec"] is None
    assert plan_checkout["generated_artifacts"]["delivery"]["container_runtime"] == "podman"
    assert plan_checkout["generated_artifacts"]["delivery"]["source"]["enabled"] is True
    assert plan_checkout["generated_artifacts"]["delivery"]["images"]["enabled"] is False
    assert (
        plan_checkout["generated_artifacts"]["compose_override_preview"]["services"][
            "maistro-reactor"
        ]["read_only"]
        is False
    )
    assert plan_checkout["generated_artifacts"]["identity_root"]["default"] is False
    assert plan_checkout["generated_artifacts"]["identity_root"]["materialize"] is False
    assert any("crypto_profile=no_crypto:" in n for n in plan_checkout["preview_notes"])

    # stack_bringup=none with explicit repo_root must neither add root_full note nor build apply_spec
    plan_none_with_root = build_install_plan(
        parse_answers_dict({"schema_version": "1", "stack_bringup": _fresh("none")}),
        repo_root=Path("/tmp/maistro-root"),
    )
    assert plan_none_with_root["apply_spec"] is None
    assert not any("stack_bringup=root_full:" in n for n in plan_none_with_root["preview_notes"])

    # root_full with repo_root=None and fresh string
    plan_missing_root = build_install_plan(
        parse_answers_dict({"schema_version": "1", "stack_bringup": _fresh("root_full")}),
        repo_root=None,
    )
    assert plan_missing_root["apply_spec"] is None
    assert any("Repo root not found" in n for n in plan_missing_root["preview_notes"])

    # build_install_plan keyword-only boundary
    with pytest.raises(TypeError):
        build_install_plan(parse_answers_dict({"schema_version": "1"}), Path("/tmp/x"))  # type: ignore[misc]

    # shell_script_from_plan exact trailing newline
    assert shell_script_from_plan({"shell_commands": ["echo a", "echo b"]}) == "echo a\necho b\n"

    # run_apply_spec passes check=False and propagates non-zero exit code
    seen_calls: list[dict[str, object]] = []

    def fake_run(argv: list[str], *, cwd: str, check: bool) -> subprocess.CompletedProcess[str]:
        seen_calls.append({"argv": argv, "cwd": cwd, "check": check})
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr("maistro_bootstrap.plan.subprocess.run", fake_run)
    rc = run_apply_spec({"argv": ["docker", "compose", "build"], "cwd": "/tmp/x"})
    assert rc == 7
    assert seen_calls == [{"argv": ["docker", "compose", "build"], "cwd": "/tmp/x", "check": False}]
