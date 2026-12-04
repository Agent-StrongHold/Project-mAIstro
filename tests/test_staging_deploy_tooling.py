"""The staging deploy never again runs on a tree nobody pinned to trunk (#2673).

The defect: the staging UAT stack (compose project ``webui-staging``) was
built from the side worktree ``wt/staging-webui-20261128``, pinned at
14acce617c — 110 commits (6 days) behind develop. Nothing detected the drift,
so UAT ran for days against a tree that predated the Workspace route table,
and every finding described code that no longer exists as shipped. The
correct build context (``fleet-deploy-tree``, a clean checkout of the tip)
was available the whole time.

These tests hold the two committed tools to the contract that closes that
defect class:

* ``deploy/staging/docker-compose.staging.yml`` — the staging stack carries
  the ratified vocabulary (project ``maistro-staging``, engine
  service/image/container ``maistro-server``) and never forks a trunk
  service definition it must not own (``extends``, not a copy).
* ``deploy/staging/staging-drift-check.sh`` — a build context trailing the
  tip past a configurable commit count / age alerts, as does a recorded
  deploy that does not match its build context.
* ``deploy/staging/staging-deploy.sh`` — refuses a dirty tree (the #2673
  poison is uncommitted edits in a UAT tree), refuses a side-repository
  tree, refuses a non-tip tree unless ``--allow-drift`` is passed loudly,
  and stamps the pinned HEAD into ``MAISTRO_BUILD_SHA`` so the stack can
  cite what it serves (smoke-tested against ``GET /health/version``).

The bash tools run against scratch git repositories, never the canonical
clone, and never with docker: the deploy script's reachable-in-a-unit-test
paths exit before any compose invocation.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STAGING_DIR = ROOT / "deploy" / "staging"
DEPLOY = STAGING_DIR / "staging-deploy.sh"
DRIFT_CHECK = STAGING_DIR / "staging-drift-check.sh"
STAGING_COMPOSE = STAGING_DIR / "docker-compose.staging.yml"
DEV_COMPOSE = ROOT / "docker-compose.yml"

#: Everything the trunk compose requires with `:?` — the render needs values
#: for these to get as far as the names under test (same set as
#: test_llm_gateway_compose.py; placeholder values, none under test here).
DEV_REQUIRED = {
    "API_KEYS": "x",
    "ADMIN_API_KEYS": "[]",
    "DB_PASSWORD": "x",
    "LANGFUSE_NEXTAUTH_SECRET": "x",
    "LANGFUSE_SALT": "x",
    "LITELLM_MASTER_KEY": "bundled-master",
    "MAISTRO_ROUTER_API_KEY": "x",
    "ROUTER_API_KEY": "x",
    "TASK_DELEGATION_KEY": "x",
}


def _bash(script: Path, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        check=False,
        timeout=120,
    )


def _git(repo: Path, *args: str, date: str | None = None) -> str:
    env = dict(os.environ)
    if date is not None:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _commit(repo: Path, msg: str, *, date: str | None = None) -> None:
    (repo / "file.txt").write_text(msg, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg, date=date)


@pytest.fixture
def scratch(tmp_path: Path) -> dict[str, Path]:
    """A canonical repo + a worktree from it, both carrying the staging files.

    The tree starts at the tip. Tests move the tip forward or dirty the tree
    to produce the drift scenarios; the tracked staging files mirror what the
    real tree carries so the deploy script's file guard passes after a
    checkout.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.test")
    _git(repo, "config", "user.name", "t")
    (repo / "deploy" / "staging").mkdir(parents=True)
    for name in ("docker-compose.staging.yml", "staging-deploy.sh", "staging-drift-check.sh"):
        (repo / "deploy" / "staging" / name).write_text(
            (STAGING_DIR / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    # A minimal trunk compose with no required vars: the deploy script's env
    # merge must succeed without docker or secrets in a unit-test context.
    (repo / "docker-compose.yml").write_text(
        "services:\n  probe:\n    image: alpine:3.20\n", encoding="utf-8"
    )
    _commit(repo, "base")
    # Most deploy paths reach the env merge, which reads the live .env; the
    # missing-env-file case deletes this in its own test.
    (repo / ".env").write_text("DB_PASSWORD=scratch\n", encoding="utf-8")
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "--detach", str(tree), "HEAD")
    return {"repo": repo, "tree": tree, "tmp": tmp_path}


def _deploy_env(scratch: dict[str, Path], **overrides: str) -> dict[str, str]:
    env = {
        "STAGING_REPO": str(scratch["repo"]),
        "STAGING_TREE": str(scratch["tree"]),
        "STAGING_STATE": str(scratch["tmp"] / "state"),
        "STAGING_MERGED_ENV": str(scratch["tmp"] / "merged.env"),
        "STAGING_BASE_REF": "main",
        "STAGING_FETCH": "0",
        "STAGING_ALERTS": str(scratch["tmp"] / "alerts"),
    }
    env.update(overrides)
    return env


def _drift_env(scratch: dict[str, Path], **overrides: str) -> dict[str, str]:
    return _deploy_env(scratch, **overrides)


# --- the staging composition carries the ratified vocabulary -----------------


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
def test_staging_compose_renders_the_ratified_vocabulary() -> None:
    """`docker compose config` needs only the CLI, not a running daemon.

    This is the render, not a grep: extends-merge, `!override` and the
    inherited MAISTRO_BUILD_SHA all change what a container would receive,
    and only the real renderer can be trusted for that.
    """
    proc = subprocess.run(
        ["docker", "compose", "-f", str(STAGING_COMPOSE), "config", "--format", "json"],
        capture_output=True,
        text=True,
        env={**os.environ, **DEV_REQUIRED},
        check=False,
    )
    if proc.returncode != 0 and "Cannot connect" in proc.stderr:
        pytest.skip("docker compose unavailable in this environment")
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)

    assert doc["name"] == "maistro-staging", "compose project must be maistro-staging"
    assert sorted(doc["services"]) == [
        "conductor-layout-check",
        "hive-conductor",
        "langfuse",
        "litellm",
        "maistro-server",
        "postgres",
        "postgres-layout-check",
    ]
    engine = doc["services"]["maistro-server"]
    assert engine["container_name"] == "maistro-server"
    assert engine["image"] == "maistro-server:local"
    assert engine["build"]["context"] == str(ROOT), (
        "the build context must resolve to the pinned tree root, not deploy/staging/"
    )
    assert "MAISTRO_BUILD_SHA" in (engine.get("environment") or {}), (
        "the engine must carry the provenance stamp for GET /health/version"
    )

    conductor = doc["services"]["hive-conductor"]
    env = conductor.get("environment") or {}
    assert env.get("MAISTRO_BASE_URL") == "http://maistro-server:8000"
    depends = conductor.get("depends_on") or {}
    assert depends.get("maistro-server", {}).get("condition") == "service_healthy"
    assert "maistro-engine" not in depends, "no reference to the pre-rename service may remain"

    assert set(doc["volumes"]) == {"pgdata", "workspace-data", "conductor-data"}, (
        "extends pulls service definitions only; named volumes must be re-declared"
    )


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
def test_trunk_compose_stamps_build_sha_for_every_composition() -> None:
    """MAISTRO_BUILD_SHA rides the trunk engine service, so the staging
    composition (which extends it) inherits it and no composition has to
    re-declare provenance."""
    proc = subprocess.run(
        ["docker", "compose", "-f", str(DEV_COMPOSE), "config", "--format", "json"],
        capture_output=True,
        text=True,
        env={**os.environ, **DEV_REQUIRED},
        check=False,
    )
    if proc.returncode != 0 and "Cannot connect" in proc.stderr:
        pytest.skip("docker compose unavailable in this environment")
    assert proc.returncode == 0, proc.stderr
    services = json.loads(proc.stdout)["services"]
    assert "MAISTRO_BUILD_SHA" in (services["maistro-engine"].get("environment") or {})


def test_trunk_compose_stamp_defaults_to_honest_absence() -> None:
    """`${MAISTRO_BUILD_SHA:-}` — unset renders empty, never an error and
    never a fabricated identity (#367)."""
    import yaml

    doc = yaml.safe_load(DEV_COMPOSE.read_text(encoding="utf-8"))
    env_list = doc["services"]["maistro-engine"]["environment"]
    stamp = [line for line in env_list if line.startswith("MAISTRO_BUILD_SHA=")]
    assert stamp == ["MAISTRO_BUILD_SHA=${MAISTRO_BUILD_SHA:-}"], stamp


# --- the drift check: commit-count, age, and stack-lag predicates ------------


def _tip_of(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def test_commit_drift_fires_past_the_configured_threshold(scratch: dict[str, Path]) -> None:
    """The 110-commit property: a context N commits behind the tip past the
    threshold alerts with the count named."""
    for i in range(11):
        _commit(scratch["repo"], f"tip-advances-{i}")

    proc = _bash(DRIFT_CHECK, env=_drift_env(scratch, STAGING_MAX_DRIFT_COMMITS="10"))
    assert proc.returncode == 1, proc.stdout + proc.stderr

    alerts = list((scratch["tmp"] / "alerts").glob("MONITOR-STAGING-COMMIT-DRIFT-*.json"))
    assert len(alerts) == 1
    payload = json.loads(alerts[0].read_text(encoding="utf-8"))
    assert payload["severity"] == "high"
    assert payload["source"] == "staging-drift-check"
    assert "11 commits behind" in payload["message"]
    assert payload["type"] == "MONITOR-STAGING-COMMIT-DRIFT"


def test_commit_drift_threshold_is_configurable_both_ways(scratch: dict[str, Path]) -> None:
    """Two commits of drift alert at threshold 1 and stay silent at 5 — the
    threshold is policy, not a hardcoded number. The state file is written
    first so only the commit-drift predicate can move the exit code."""
    _commit(scratch["repo"], "tip-1")
    _commit(scratch["repo"], "tip-2")
    (scratch["tmp"] / "state").write_text(_tip_of(scratch["tree"]), encoding="utf-8")

    hot = _bash(DRIFT_CHECK, env=_drift_env(scratch, STAGING_MAX_DRIFT_COMMITS="1"))
    assert hot.returncode == 1
    assert list((scratch["tmp"] / "alerts").glob("*COMMIT-DRIFT*.json"))

    for alert in (scratch["tmp"] / "alerts").glob("*.json"):
        alert.unlink()
    quiet = _bash(DRIFT_CHECK, env=_drift_env(scratch, STAGING_MAX_DRIFT_COMMITS="5"))
    assert quiet.returncode == 0, quiet.stdout + quiet.stderr
    assert not list((scratch["tmp"] / "alerts").glob("*.json"))


def test_age_drift_fires_when_the_context_head_is_old(scratch: dict[str, Path]) -> None:
    """The 6-days property: an old context HEAD alerts even when the tip has
    barely moved, so a dormant trunk cannot hide a stale staging tree. The
    tip is left identical to the context HEAD, isolating age from commit
    drift."""
    # GIT_*_DATE needs a strict format; "10 days ago" is approxidate and git
    # rejects it in env vars.
    backdated = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    _git(
        scratch["repo"],
        "commit",
        "-q",
        "--amend",
        "-m",
        "base, backdated",
        date=backdated,
    )
    # The worktree detached at the pre-amend commit (a fresh one); move it to
    # the backdated head so commits-behind is 0 and only age can fire.
    _git(scratch["tree"], "checkout", "--detach", "-q", "main")
    assert _tip_of(scratch["tree"]) == _tip_of(scratch["repo"])

    proc = _bash(DRIFT_CHECK, env=_drift_env(scratch, STAGING_MAX_DRIFT_AGE_SECS="86400"))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    alerts = list((scratch["tmp"] / "alerts").glob("MONITOR-STAGING-AGE-DRIFT-*.json"))
    assert len(alerts) == 1
    assert "86400" in json.loads(alerts[0].read_text(encoding="utf-8"))["message"]


def test_stack_lag_fires_when_the_recorded_deploy_is_not_the_context(
    scratch: dict[str, Path],
) -> None:
    state = scratch["tmp"] / "state"
    state.write_text("0" * 40, encoding="utf-8")
    proc = _bash(DRIFT_CHECK, env=_drift_env(scratch))
    assert proc.returncode == 1
    alerts = list((scratch["tmp"] / "alerts").glob("MONITOR-STAGING-STACK-LAG-*.json"))
    assert len(alerts) == 1, "recorded deploy != context HEAD must alert"


def test_no_drift_is_silent_and_exits_zero(scratch: dict[str, Path]) -> None:
    state = scratch["tmp"] / "state"
    state.write_text(_tip_of(scratch["tree"]), encoding="utf-8")
    proc = _bash(DRIFT_CHECK, env=_drift_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not list((scratch["tmp"] / "alerts").glob("*.json"))
    assert "no drift" in proc.stdout


def test_check_mode_reports_drift_without_writing_alerts(scratch: dict[str, Path]) -> None:
    _commit(scratch["repo"], "tip-advances")
    proc = _bash(DRIFT_CHECK, "--check", env=_drift_env(scratch, STAGING_MAX_DRIFT_COMMITS="0"))
    assert proc.returncode == 1
    assert "WOULD ALERT" in proc.stdout
    assert not (scratch["tmp"] / "alerts").exists() or not list(
        (scratch["tmp"] / "alerts").glob("*.json")
    )


# --- the deployer: guards that keep staging off dated side worktrees ---------


def test_deployer_refuses_a_dirty_build_context(scratch: dict[str, Path]) -> None:
    """Uncommitted edits in a UAT tree ARE the #2673 defect class — refused,
    never auto-stashed (a stash silently changes what UAT tests)."""
    (scratch["tree"] / "uncommitted.txt").write_text("poison", encoding="utf-8")
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
    assert proc.returncode == 4, proc.stdout + proc.stderr
    assert "dirty" in proc.stderr


def test_deployer_converges_a_non_tip_context_by_default(
    scratch: dict[str, Path],
) -> None:
    """The healing path: a clean context left behind the tip is converged to
    the tip, loudly — the 110-commit defect survived because nothing pinned
    and nothing noticed; this does both."""
    _commit(scratch["repo"], "tip-advances")
    behind = _tip_of(scratch["tree"])
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "WARNING" in proc.stdout
    assert behind in proc.stdout, "the warning must name the stale head"
    assert _tip_of(scratch["tree"]) == _tip_of(scratch["repo"]), (
        "the default mode pins the tree to the tip"
    )


def test_deployer_require_current_refuses_a_non_tip_context(
    scratch: dict[str, Path],
) -> None:
    """--require-current is the paranoid variant: converge nothing, refuse."""
    _commit(scratch["repo"], "tip-advances")
    proc = _bash(DEPLOY, "--check", "--require-current", env=_deploy_env(scratch))
    assert proc.returncode == 5, proc.stdout + proc.stderr
    assert "--require-current" in proc.stderr
    assert _tip_of(scratch["tree"]) != _tip_of(scratch["repo"]), (
        "require-current must not move the tree"
    )


def test_deployer_with_allow_drift_pins_where_the_tree_is(
    scratch: dict[str, Path],
) -> None:
    """--allow-drift deploys from the tree's current head — the deliberate
    older-build path — and names the SHA a UAT session must cite."""
    _commit(scratch["repo"], "tip-advances")
    stale = _tip_of(scratch["tree"])
    proc = _bash(DEPLOY, "--check", "--allow-drift", env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "WARNING" in proc.stdout
    assert stale in proc.stdout
    assert _tip_of(scratch["tree"]) == stale, "allow-drift must not converge"


def test_deployer_refuses_a_tree_from_another_repository(
    scratch: dict[str, Path], tmp_path: Path
) -> None:
    """A checkout of some other repository is never a staging build context,
    however clean or current it looks."""
    other = tmp_path / "unrelated"
    other.mkdir()
    _git(other, "init", "-q", "-b", "main")
    _git(other, "config", "user.email", "t@example.test")
    _git(other, "config", "user.name", "t")
    _commit(other, "unrelated")

    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch, STAGING_TREE=str(other)))
    assert proc.returncode == 6, proc.stdout + proc.stderr
    assert "side worktree" in proc.stderr


def test_deployer_fails_cleanly_without_an_env_file(scratch: dict[str, Path]) -> None:
    (scratch["repo"] / ".env").unlink(missing_ok=True)
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "FATAL" in proc.stderr


def test_deployer_stamps_the_pin_into_the_deploy_env(scratch: dict[str, Path]) -> None:
    """AC-3's plumbing: the merged env the stack boots with carries
    MAISTRO_BUILD_SHA == the pinned HEAD, so /health/version can cite it."""
    _commit(scratch["repo"], "tip-advances")
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    merged = (scratch["tmp"] / "merged.env").read_text(encoding="utf-8")
    assert f"MAISTRO_BUILD_SHA={_tip_of(scratch['repo'])}" in merged
    assert merged.count("MAISTRO_BUILD_SHA=") == 1, (
        "a stale stamp in .env must be replaced, not duplicated"
    )


def test_allow_drift_stamps_the_built_head_not_the_tip(scratch: dict[str, Path]) -> None:
    """Provenance regression: under --allow-drift the tree stays at a stale
    head, and the stamp must name THAT commit — a stamp citing the tip while
    building an older tree is precisely the #2673 defect wearing a new hat."""
    _commit(scratch["repo"], "tip-advances")
    stale = _tip_of(scratch["tree"])
    proc = _bash(DEPLOY, "--check", "--allow-drift", env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    merged = (scratch["tmp"] / "merged.env").read_text(encoding="utf-8")
    assert f"MAISTRO_BUILD_SHA={stale}" in merged
    tip = _tip_of(scratch["repo"])
    assert tip not in merged or f"MAISTRO_BUILD_SHA={tip}" not in merged


def test_deployer_is_a_noop_when_the_state_already_matches(scratch: dict[str, Path]) -> None:
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    first = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
    assert first.returncode == 0
    state = scratch["tmp"] / "state"
    state.write_text(_tip_of(scratch["repo"]), encoding="utf-8")
    again = _bash(DEPLOY, env=_deploy_env(scratch))
    assert again.returncode == 0
    assert "already deployed" in again.stdout


def _write_state(scratch: dict[str, Path], sha: str) -> None:
    (scratch["tmp"] / "state").write_text(sha, encoding="utf-8")


def test_state_matching_tip_never_masks_a_stale_context(scratch: dict[str, Path]) -> None:
    """The state file recording the tip is not proof the build context is at
    the tip: the no-op short-circuit used to fire before the AC-1 guards, so
    a stale tree stayed stale and the drift checker's "re-run
    staging-deploy.sh" advice could not repair it. The re-run must converge."""
    _commit(scratch["repo"], "tip-advances")
    _write_state(scratch, _tip_of(scratch["repo"]))  # state == tip, tree stale
    stale = _tip_of(scratch["tree"])
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _bash(DEPLOY, env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _tip_of(scratch["tree"]) == _tip_of(scratch["repo"]), (
        "the no-op path must still converge a stale context to the tip"
    )
    assert stale in proc.stdout, "the run must name the stale head it converged"


def test_state_matching_tip_does_not_weaken_require_current(
    scratch: dict[str, Path],
) -> None:
    """--require-current must refuse a non-tip context even when the state
    file already records the tip — success on a drifted tree is the lie that
    hid the 110-commit defect."""
    _commit(scratch["repo"], "tip-advances")
    _write_state(scratch, _tip_of(scratch["repo"]))
    proc = _bash(DEPLOY, "--require-current", env=_deploy_env(scratch))
    assert proc.returncode == 5, proc.stdout + proc.stderr
    assert "--require-current" in proc.stderr
    assert _tip_of(scratch["tree"]) != _tip_of(scratch["repo"]), (
        "the refusal must not converge the tree"
    )


def test_state_matching_tip_does_not_skip_a_requested_allow_drift_deploy(
    scratch: dict[str, Path],
) -> None:
    """--allow-drift explicitly requests the older build the tree sits on;
    a state file holding the tip must not silently skip that deploy."""
    _commit(scratch["repo"], "tip-advances")
    _write_state(scratch, _tip_of(scratch["repo"]))
    stale = _tip_of(scratch["tree"])
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _bash(DEPLOY, "--check", "--allow-drift", env=_deploy_env(scratch))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "already deployed" not in proc.stdout, (
        "the requested older-build deploy must not be skipped as a no-op"
    )
    merged = (scratch["tmp"] / "merged.env").read_text(encoding="utf-8")
    assert f"MAISTRO_BUILD_SHA={stale}" in merged


def _require_langfuse(scratch: dict[str, Path]) -> None:
    """Commit a trunk compose that requires the Langfuse credentials with
    `:?`, so the env merge must produce them or exit 3."""
    (scratch["repo"] / "docker-compose.yml").write_text(
        "services:\n"
        "  langfuse:\n"
        "    image: langfuse/langfuse:2\n"
        "    environment:\n"
        "      - NEXTAUTH_SECRET=${LANGFUSE_NEXTAUTH_SECRET:?Set LANGFUSE_NEXTAUTH_SECRET in .env}\n"
        "      - SALT=${LANGFUSE_SALT:?Set LANGFUSE_SALT in .env}\n"
        "  probe:\n"
        "    image: alpine:3.20\n",
        encoding="utf-8",
    )
    _commit(scratch["repo"], "langfuse-required")


def _stub_docker(scratch: dict[str, Path], langfuse_env: str) -> dict[str, str]:
    """A fake `docker` whose `inspect` reports only what the named running
    container would carry; returns the PATH override that selects it."""
    bin_dir = scratch["tmp"] / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text(
        "#!/bin/bash\n"
        "name=$4\n"
        'if [ "$1" = inspect ] && [ "$name" = maistro-langfuse ]; then\n'
        "  cat <<'STUB_EOF'\n"
        f"{langfuse_env}\n"
        "STUB_EOF\n"
        "fi\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def test_backfill_maps_langfuse_runtime_names_to_compose_inputs(
    scratch: dict[str, Path],
) -> None:
    """Langfuse receives two required compose inputs under different runtime
    names (NEXTAUTH_SECRET, SALT), so the running-stack backfill must inspect
    maistro-langfuse and map the names back — a live .env without them must
    not exit 3 while the stack already runs those credentials."""
    _require_langfuse(scratch)
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    path_env = _stub_docker(
        scratch, "NEXTAUTH_SECRET=lf-nextauth\nSALT=lf-salt\nNEXTAUTH_URL=http://x\n"
    )
    proc = _bash(DEPLOY, "--check", env={**_deploy_env(scratch), **path_env})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    merged = (scratch["tmp"] / "merged.env").read_text(encoding="utf-8")
    assert "LANGFUSE_NEXTAUTH_SECRET=lf-nextauth" in merged
    assert "LANGFUSE_SALT=lf-salt" in merged
    assert not any(
        line.startswith(("NEXTAUTH_SECRET=", "SALT=", "NEXTAUTH_URL="))
        for line in merged.splitlines()
    ), "raw container runtime names must not leak into the merged env"


def test_backfill_still_exits_3_when_langfuse_is_not_running(
    scratch: dict[str, Path],
) -> None:
    """The mapping is not a synonym for success: with no running langfuse
    container there is nothing to backfill from, so the merge must fail
    loudly naming the missing credentials."""
    _require_langfuse(scratch)
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    path_env = _stub_docker(scratch, "")
    proc = _bash(DEPLOY, "--check", env={**_deploy_env(scratch), **path_env})
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "LANGFUSE_NEXTAUTH_SECRET" in proc.stderr
    assert "LANGFUSE_SALT" in proc.stderr
