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
  service/image/container ``maistro-server``, Workshop app service
  ``core-host``) and never forks a trunk service definition it must not own
  (``extends``, not a copy).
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


#: The fake `docker` the deploy tests run against. It answers only what the
#: deploy script asks (compose OK; Langfuse's runtime env for the backfill;
#: `healthy` for the liveness smoke; the provenance probe passes unless it
#: would have to cite a SHA other than STUB_REPORTS_SHA) and records every
#: `compose --env-file` it is handed — content, file mode and parent-directory
#: mode — because that env is what the stack would really boot with, and the
#: merged env itself is owner-only and removed on exit (so no test can read it
#: after the fact, which is the point).
STUB_DOCKER = r"""#!/bin/bash
set -u
n=$(cat "$STUB_COUNT" 2>/dev/null || echo 0)
prev=""
for a in "$@"; do
  if [ "$prev" = "--env-file" ]; then
    n=$((n + 1)); echo "$n" > "$STUB_COUNT"
    cp -- "$a" "$STUB_CAPTURE/env-$n" || exit 1
    stat -c '%a' -- "$a" > "$STUB_CAPTURE/env-$n.mode" || exit 1
    stat -c '%a' -- "$(dirname -- "$a")" > "$STUB_CAPTURE/env-$n.dirmode" || exit 1
  fi
  prev="$a"
done
case "${1:-}" in
  compose) exit 0 ;;
  inspect)
    if [ "${4:-}" = maistro-langfuse ] && [ -f "$STUB_LANGFUSE_ENV" ]; then
      cat "$STUB_LANGFUSE_ENV"
    elif [ "${3:-}" = '{{.State.Health.Status}}' ]; then
      echo healthy
    fi
    exit 0 ;;
  exec)
    if [ "${2:-}" = maistro-server ] && [[ "${5:-}" =~ ==\ \'([0-9a-f]+)\' ]]; then
      # the provenance probe: ...['build_sha'] == '<sha>'
      want=${BASH_REMATCH[1]}
      if [ -n "${STUB_REPORTS_SHA:-}" ] && [ "$STUB_REPORTS_SHA" != "$want" ]; then exit 1; fi
    fi
    exit 0 ;;
esac
exit 0
"""


def _bash(
    script: Path, *args: str, env: dict[str, str], umask: int | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        check=False,
        timeout=120,
        # The deployer must not depend on the caller's umask for the merged
        # env's mode; the secrets-hygiene tests run it permissive on purpose.
        preexec_fn=(lambda: os.umask(umask)) if umask is not None else None,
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


def _stub_docker(
    scratch: dict[str, Path], langfuse_env: str = "", reports_sha: str | None = None
) -> dict[str, str]:
    """Install the fake docker (STUB_DOCKER) and return the env that selects it.

    ``langfuse_env`` is what ``maistro-langfuse``'s runtime env carries (the
    backfill source); ``reports_sha`` is the build_sha the running stack cites.
    The provenance probe fails for any other SHA — how a test makes the
    forward deploy's smoke fail while the rollback's verification passes.
    """
    tmp = scratch["tmp"]
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text(STUB_DOCKER, encoding="utf-8")
    stub.chmod(0o755)
    (tmp / "captured").mkdir(exist_ok=True)
    (tmp / "langfuse.env").write_text(langfuse_env, encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "STUB_CAPTURE": str(tmp / "captured"),
        "STUB_COUNT": str(tmp / "count"),
        "STUB_LANGFUSE_ENV": str(tmp / "langfuse.env"),
    }
    if reports_sha is not None:
        env["STUB_REPORTS_SHA"] = reports_sha
    return env


def _deploy_to_stack(
    scratch: dict[str, Path],
    *args: str,
    langfuse_env: str = "",
    reports_sha: str | None = None,
    umask: int | None = None,
    smoke_timeout: str = "5",
) -> subprocess.CompletedProcess[str]:
    """Run the deployer through build, roll and smoke against the fake docker."""
    return _bash(
        DEPLOY,
        *args,
        env={
            **_deploy_env(scratch),
            **_stub_docker(scratch, langfuse_env, reports_sha),
            "STAGING_SMOKE_TIMEOUT": smoke_timeout,
        },
        umask=umask,
    )


def _captured_envs(scratch: dict[str, Path]) -> list[tuple[str, str, str]]:
    """Every compose ``--env-file`` the fake docker was handed, in order:
    ``(content, file mode, parent-directory mode)``."""
    count_file = scratch["tmp"] / "count"
    if not count_file.exists():
        return []
    capture = scratch["tmp"] / "captured"
    out = []
    for i in range(1, int(count_file.read_text(encoding="utf-8")) + 1):
        content = (capture / f"env-{i}").read_text(encoding="utf-8")
        mode = (capture / f"env-{i}.mode").read_text(encoding="utf-8").strip()
        dirmode = (capture / f"env-{i}.dirmode").read_text(encoding="utf-8").strip()
        out.append((content, mode, dirmode))
    return out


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
        "core-host",
        "langfuse",
        "litellm",
        "maistro-server",
        "postgres",
        "postgres-layout-check",
    ], "exactly one app: the Workshop core-host, never the retired hive-conductor"
    engine = doc["services"]["maistro-server"]
    assert engine["container_name"] == "maistro-server"
    assert engine["image"] == "maistro-server:local"
    assert engine["build"]["context"] == str(ROOT), (
        "the build context must resolve to the pinned tree root, not deploy/staging/"
    )
    assert "MAISTRO_BUILD_SHA" in (engine.get("environment") or {}), (
        "the engine must carry the provenance stamp for GET /health/version"
    )

    app = doc["services"]["core-host"]
    assert app["container_name"] == "maistro-core-host"
    env = app.get("environment") or {}
    assert env.get("MAISTRO_BASE_URL") == "http://maistro-server:8000"
    depends = app.get("depends_on") or {}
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


# --- the Workshop UI-only bind (production packaging continuity) -------------


def _published_host_ips(extra_env: dict[str, str]) -> dict[str, str]:
    """Render the trunk compose through the real Compose renderer and return
    each service's published host_ip — no daemon, no deployment."""
    proc = subprocess.run(
        ["docker", "compose", "-f", str(DEV_COMPOSE), "config", "--format", "json"],
        capture_output=True,
        text=True,
        env={**os.environ, **DEV_REQUIRED, **extra_env},
        check=False,
    )
    if proc.returncode != 0 and "Cannot connect" in proc.stderr:
        pytest.skip("docker compose unavailable in this environment")
    assert proc.returncode == 0, proc.stderr
    services = json.loads(proc.stdout)["services"]
    return {name: svc["ports"][0]["host_ip"] for name, svc in services.items() if svc.get("ports")}


def test_ui_bind_defaults_to_loopback_without_any_override() -> None:
    """With no bind variables set, the Workshop UI and the engine both stay on
    loopback — the shipped default never exposes anything to the LAN."""
    hosts = _published_host_ips({"MAISTRO_BIND_HOST": "", "CORE_HOST_UI_BIND_HOST": ""})
    assert hosts["core-host"] == "127.0.0.1"
    assert hosts["maistro-engine"] == "127.0.0.1"


def test_ui_bind_is_independent_of_the_engine_bind() -> None:
    """CORE_HOST_UI_BIND_HOST governs ONLY the app port: opening the UI to a
    private LAN must not move the engine, and pinning the UI loopback must
    not restrain an operator who deliberately exposed the engine."""
    hosts = _published_host_ips(
        {
            "MAISTRO_BIND_HOST": "0.0.0.0",
            "CORE_HOST_UI_BIND_HOST": "127.0.0.1",
        }  # DevSkim: ignore DS162092 until 2027-12-31
    )
    assert hosts["maistro-engine"] == "0.0.0.0", "engine keeps its own bind"
    assert hosts["core-host"] == "127.0.0.1", "UI pinned loopback independently"

    hosts = _published_host_ips(
        {"MAISTRO_BIND_HOST": "127.0.0.1", "CORE_HOST_UI_BIND_HOST": "192.168.1.50"}
    )
    assert hosts["maistro-engine"] == "127.0.0.1", "engine stays off the LAN"
    assert hosts["core-host"] == "192.168.1.50", "UI-only LAN exposure"


def test_ui_bind_falls_back_to_the_legacy_bind_host_for_continuity() -> None:
    """Unset CORE_HOST_UI_BIND_HOST falls back to MAISTRO_BIND_HOST so every
    existing .env that set MAISTRO_BIND_HOST keeps its prior behavior — the
    same continuity contract as HIVE_PORT. Explicit values always win."""
    hosts = _published_host_ips(
        {"MAISTRO_BIND_HOST": "0.0.0.0"}
    )  # DevSkim: ignore DS162092 until 2027-12-31
    assert hosts["core-host"] == "0.0.0.0"
    assert hosts["maistro-engine"] == "0.0.0.0"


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


def test_deployer_hands_the_stack_an_env_stamped_with_the_pin(scratch: dict[str, Path]) -> None:
    """AC-3's plumbing, end to end: the env compose boots the stack with
    (`--env-file`) carries MAISTRO_BUILD_SHA == the pinned HEAD, so
    /health/version can cite it, and a stale stamp remembered by the live
    .env is replaced, never duplicated. The merged env is owner-only and
    removed on exit, so the env the stack was handed — recorded by the fake
    docker — is the only honest place to assert this."""
    _commit(scratch["repo"], "tip-advances")
    (scratch["repo"] / ".env").write_text(
        "DB_PASSWORD=x\nMAISTRO_BUILD_SHA=stale-stamp-in-live-env\n", encoding="utf-8"
    )
    proc = _deploy_to_stack(scratch)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    envs = _captured_envs(scratch)
    assert len(envs) == 2, "build and up each hand compose the env file"
    for content, _, _ in envs:
        assert f"MAISTRO_BUILD_SHA={_tip_of(scratch['repo'])}" in content
        assert content.count("MAISTRO_BUILD_SHA=") == 1, (
            "a stale stamp in .env must be replaced, not duplicated"
        )
        assert "DB_PASSWORD=x" in content, "the live secrets ride along"
    recorded = (scratch["tmp"] / "state").read_text(encoding="utf-8").strip()
    assert recorded == _tip_of(scratch["repo"]), "a verified deploy records its pin"


def test_allow_drift_stamps_the_built_head_not_the_tip(scratch: dict[str, Path]) -> None:
    """Provenance regression: under --allow-drift the tree stays at a stale
    head, and the stamp must name THAT commit — a stamp citing the tip while
    building an older tree is precisely the #2673 defect wearing a new hat."""
    _commit(scratch["repo"], "tip-advances")
    stale = _tip_of(scratch["tree"])
    proc = _deploy_to_stack(scratch, "--allow-drift")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tip = _tip_of(scratch["repo"])
    for content, _, _ in _captured_envs(scratch):
        assert f"MAISTRO_BUILD_SHA={stale}" in content
        assert f"MAISTRO_BUILD_SHA={tip}" not in content
    assert (scratch["tmp"] / "state").read_text(encoding="utf-8").strip() == stale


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
    proc = _deploy_to_stack(scratch, "--allow-drift")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "already deployed" not in proc.stdout, (
        "the requested older-build deploy must not be skipped as a no-op"
    )
    for content, _, _ in _captured_envs(scratch):
        assert f"MAISTRO_BUILD_SHA={stale}" in content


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


def test_backfill_maps_langfuse_runtime_names_to_compose_inputs(
    scratch: dict[str, Path],
) -> None:
    """Langfuse receives two required compose inputs under different runtime
    names (NEXTAUTH_SECRET, SALT), so the running-stack backfill must inspect
    maistro-langfuse and map the names back — a live .env without them must
    not exit 3 while the stack already runs those credentials."""
    _require_langfuse(scratch)
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _deploy_to_stack(
        scratch, langfuse_env="NEXTAUTH_SECRET=lf-nextauth\nSALT=lf-salt\nNEXTAUTH_URL=http://x\n"
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for content, _, _ in _captured_envs(scratch):
        assert "LANGFUSE_NEXTAUTH_SECRET=lf-nextauth" in content
        assert "LANGFUSE_SALT=lf-salt" in content
        assert not any(
            line.startswith(("NEXTAUTH_SECRET=", "SALT=", "NEXTAUTH_URL="))
            for line in content.splitlines()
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


# --- secrets hygiene: the merged env is owner-only and never outlives the run ---


def _assert_no_merged_env_left(scratch: dict[str, Path]) -> None:
    tmp = scratch["tmp"]
    assert not (tmp / "merged.env").exists(), (
        "the merged env — a copy of the live secrets — outlived the run"
    )
    assert not (tmp / "merged.env.tmp").exists()


@pytest.mark.parametrize(
    ("scenario", "expected_rc"),
    [
        ("check", 0),
        ("success", 0),
        ("dirty-tree", 4),
        ("require-current", 5),
        ("foreign-repo", 6),
        ("missing-env", 3),
        ("failed-smoke", 1),
    ],
)
def test_merged_env_is_removed_on_every_exit_path(
    scratch: dict[str, Path], scenario: str, expected_rc: int
) -> None:
    """The merged env is the live .env plus backfilled credentials, so no exit
    path may leave it behind — least of all --check, the mode an operator runs
    by hand to look at a plan, and the refusals, which exit before anyone is
    watching. The failed-smoke path exits through rollback."""
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    match scenario:
        case "check":
            proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
        case "success":
            proc = _deploy_to_stack(scratch)
        case "dirty-tree":
            (scratch["tree"] / "uncommitted.txt").write_text("poison", encoding="utf-8")
            proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
        case "require-current":
            _commit(scratch["repo"], "tip-advances")
            proc = _bash(DEPLOY, "--check", "--require-current", env=_deploy_env(scratch))
        case "foreign-repo":
            other = scratch["tmp"] / "unrelated"
            other.mkdir()
            _git(other, "init", "-q", "-b", "main")
            _git(other, "config", "user.email", "t@example.test")
            _git(other, "config", "user.name", "t")
            _commit(other, "unrelated")
            proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch, STAGING_TREE=str(other)))
        case "missing-env":
            (scratch["repo"] / ".env").unlink()
            proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch))
        case "failed-smoke":
            # smoke_timeout 0: the liveness probe times out at once -> rollback
            proc = _deploy_to_stack(scratch, smoke_timeout="0")
        case _:
            pytest.fail(f"unknown merged-env scenario: {scenario}")
    assert proc.returncode == expected_rc, (scenario, proc.stdout + proc.stderr)
    _assert_no_merged_env_left(scratch)


@pytest.mark.parametrize("umask", [0o022, 0o000], ids=["umask-022", "umask-000"])
def test_merged_env_is_owner_only_whatever_the_callers_umask(
    scratch: dict[str, Path], umask: int
) -> None:
    """A copy of the live secrets in a shared temp directory must be 0600 in a
    0700 directory by construction — not by inheritance from the deployer's
    umask, which is 022 on a default host and 000 on a careless one. The
    default path is exercised (no STAGING_MERGED_ENV): a private mktemp
    directory under TMPDIR, gone when the run ends. The deploy script's own
    checkouts are not under that umask: git writes worktree files as
    0666 & ~umask and the engine image COPYs them verbatim for USER 65532."""
    tmpdir = scratch["tmp"] / "tmp"
    tmpdir.mkdir()
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    env = {
        **_deploy_env(scratch),
        **_stub_docker(scratch),
        "STAGING_SMOKE_TIMEOUT": "5",
        "TMPDIR": str(tmpdir),
    }
    env.pop("STAGING_MERGED_ENV")
    proc = _bash(DEPLOY, env=env, umask=umask)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    envs = _captured_envs(scratch)
    assert envs, "the stack must have been handed an env file"
    for content, mode, dirmode in envs:
        assert "DB_PASSWORD=x" in content
        assert mode == "600", mode
        assert dirmode == "700", dirmode
    assert not list(tmpdir.iterdir()), "the private env directory outlived the run"


def test_converging_the_context_leaves_worktree_file_modes_alone(
    scratch: dict[str, Path],
) -> None:
    """The converge step checks files out in the shared build context. git
    creates them as 0666 & ~umask and the engine image COPYs packages/
    verbatim for USER 65532, so the deployer must never impose a restrictive
    umask on its own checkouts: a 0600 source file is unreadable by the
    non-root runtime and `git status` never shows it. Secrets hygiene is
    applied to the merged env file itself, not to the process."""
    _commit(scratch["repo"], "tip-advances")  # rewrites file.txt in the tree
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch), umask=0o022)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _tip_of(scratch["tree"]) == _tip_of(scratch["repo"])
    mode = (scratch["tree"] / "file.txt").stat().st_mode & 0o777
    assert mode == 0o644, f"the context's files were re-created {oct(mode)} by the converge"


def test_a_preexisting_world_readable_merged_env_is_not_trusted(scratch: dict[str, Path]) -> None:
    """open(2) keeps the mode of a file that already exists, so a merged env
    left behind by an older, leaky revision of this script (0644) must be
    tightened on write rather than inherited — and its stale content gone."""
    merged = scratch["tmp"] / "merged.env"
    merged.write_text("OLD_SECRET=stale\n", encoding="utf-8")
    merged.chmod(0o644)
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _deploy_to_stack(scratch)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for content, mode, _ in _captured_envs(scratch):
        assert mode == "600", mode
        assert "OLD_SECRET" not in content
        assert "DB_PASSWORD=x" in content
    _assert_no_merged_env_left(scratch)


def test_refuses_a_merged_env_that_is_the_live_env_file(scratch: dict[str, Path]) -> None:
    """The merged env is rewritten and then removed on exit, so pointing
    STAGING_MERGED_ENV at the live .env would destroy the deploy's own
    secrets source — refused before anything is written."""
    live = scratch["repo"] / ".env"
    live.write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _bash(DEPLOY, "--check", env=_deploy_env(scratch, STAGING_MERGED_ENV=str(live)))
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "STAGING_MERGED_ENV" in proc.stderr
    assert live.read_text(encoding="utf-8") == "DB_PASSWORD=x\n"


def test_rollback_restamps_and_verifies_the_restored_revision(
    scratch: dict[str, Path],
) -> None:
    """The rollback half of AC-3. A forward deploy whose /health/version does
    not echo the pin rolls the tree back to the recorded revision — and the
    env the restored stack boots with must cite THAT revision, not the failed
    one: a rollback still stamped with the failed SHA is the wrong-tree defect
    with a rollback's name on it. The restored stack is verified through the
    same endpoint before the script exits non-zero."""
    old = _tip_of(scratch["tree"])
    _write_state(scratch, old)
    _commit(scratch["repo"], "tip-advances")
    tip = _tip_of(scratch["repo"])
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    # The running stack keeps citing the revision it was built from, so the
    # forward deploy's provenance smoke fails and the rollback's passes.
    proc = _deploy_to_stack(scratch, reports_sha=old)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert _tip_of(scratch["tree"]) == old, "the tree must return to the recorded revision"
    envs = _captured_envs(scratch)
    assert len(envs) == 4, "forward build+up, then rollback build+up"
    forward, restored = envs[0][0], envs[-1][0]
    assert f"MAISTRO_BUILD_SHA={tip}" in forward
    assert f"MAISTRO_BUILD_SHA={old}" in restored
    assert restored.count("MAISTRO_BUILD_SHA=") == 1, "the failed stamp is replaced, not kept"
    assert f"rollback verified: /health/version reports {old}" in proc.stdout
    recorded = (scratch["tmp"] / "state").read_text(encoding="utf-8").strip()
    assert recorded == old, "a failed deploy must not be recorded as deployed"
    _assert_no_merged_env_left(scratch)


def test_rollback_warns_when_the_restored_stack_cannot_be_verified(
    scratch: dict[str, Path],
) -> None:
    """If the restored stack still does not cite the restored revision, the
    rollback must say so rather than claim success — the operator is told to
    cite the running tree by hand before raising a UAT finding."""
    old = _tip_of(scratch["tree"])
    _write_state(scratch, old)
    _commit(scratch["repo"], "tip-advances")
    (scratch["repo"] / ".env").write_text("DB_PASSWORD=x\n", encoding="utf-8")
    proc = _deploy_to_stack(scratch, reports_sha="0" * 40)  # cites neither revision
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"rollback WARNING: could not confirm /health/version reports {old}" in proc.stdout
    assert "rollback verified" not in proc.stdout
    _assert_no_merged_env_left(scratch)
