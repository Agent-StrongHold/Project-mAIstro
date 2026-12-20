"""Tests for the `maistro-rsi` console script (maistro_rsi.cli)."""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from maistro_rsi import cli as rsi_cli
from maistro_rsi.cli import (
    _build_config,
    _default_genome,
    _print_summary,
    _resolve_models,
    _run,
    build_parser,
    main,
    normalize_litellm_env,
)

_ALL_LITELLM_VARS = (
    "LITELLM_BASE_URL",
    "LITELLM_URL",
    "LITELLM_PROXY_URL",
    "LITELLM_MASTER_KEY",
    "LITELLM_PROXY_KEY",
    "LITELLM_API_KEY",
    "LITELLM_VIRTUAL_KEY",
)


@pytest.fixture(autouse=True)
def isolate_structlog(monkeypatch):
    """main() calls configure_logging(), which binds structlog's cached loggers
    to sys.stderr AS CAPTURED BY PYTEST at that moment. That file object is
    closed when the test ends, so any later test (in any file) that logs
    through a cached logger dies with "I/O operation on closed file". Bind to
    the real stderr with caching off, and reset after."""
    import sys

    import structlog

    import maistro_rsi.cli as cli_mod

    def safe_configure(**_kwargs):
        structlog.configure(
            logger_factory=structlog.PrintLoggerFactory(file=sys.__stderr__),
            cache_logger_on_first_use=False,
        )

    monkeypatch.setattr(cli_mod, "configure_logging", safe_configure)
    yield
    structlog.reset_defaults()


@pytest.fixture(autouse=True)
def clean_litellm_env(monkeypatch):
    """Every test starts AND ends with no LiteLLM env vars set.

    The pre-test clear keeps host-environment leakage from making these tests
    order-dependent. The post-test clear is just as load-bearing:
    normalize_litellm_env() performs plain `os.environ[name] = value` writes as
    part of its real job, and monkeypatch only restores variables *it* touched —
    it has no visibility into writes made by the function under test, so without
    an explicit teardown those aliases leak into whichever test file pytest
    collects next (observed: test_builders_sandbox.py's "no LLM configured" test
    attempting a real HTTP call to a bogus gateway)."""
    for name in _ALL_LITELLM_VARS:
        monkeypatch.delenv(name, raising=False)
    yield
    import os

    for name in _ALL_LITELLM_VARS:
        os.environ.pop(name, None)


class TestNormalizeLitellmEnv:
    def test_returns_none_none_when_unconfigured(self):
        assert normalize_litellm_env() == (None, None)

    def test_reads_from_any_base_url_alias(self, monkeypatch):
        monkeypatch.setenv("LITELLM_URL", "http://gateway:4000")
        base, _key = normalize_litellm_env()
        assert base == "http://gateway:4000"

    def test_strips_trailing_v1(self, monkeypatch):
        monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway:4000/v1")
        base, _key = normalize_litellm_env()
        assert base == "http://gateway:4000"

    def test_strips_trailing_slash_and_v1(self, monkeypatch):
        monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway:4000/v1/")
        base, _key = normalize_litellm_env()
        assert base == "http://gateway:4000"

    def test_key_alias_priority_master_key_wins(self, monkeypatch):
        monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "vk-1")
        monkeypatch.setenv("LITELLM_MASTER_KEY", "mk-1")
        _base, key = normalize_litellm_env()
        assert key == "mk-1"

    def test_key_alias_falls_back_to_virtual_key(self, monkeypatch):
        monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "vk-only")
        _base, key = normalize_litellm_env()
        assert key == "vk-only"

    def test_normalizes_every_alias_to_the_same_value(self, monkeypatch):
        monkeypatch.setenv("LITELLM_URL", "http://gateway:4000/v1")
        monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "vk-only")
        import os

        normalize_litellm_env()
        for name in ("LITELLM_BASE_URL", "LITELLM_URL", "LITELLM_PROXY_URL"):
            assert os.environ[name] == "http://gateway:4000"
        for name in (
            "LITELLM_MASTER_KEY",
            "LITELLM_PROXY_KEY",
            "LITELLM_API_KEY",
            "LITELLM_VIRTUAL_KEY",
        ):
            assert os.environ[name] == "vk-only"


class TestBuildParser:
    def test_run_requires_repo_url_goal_and_test_command(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["run"])

    def test_run_parses_required_args_with_defaults(self):
        parser = build_parser()
        args = parser.parse_args(
            ["run", "--repo-url", "https://x/y", "--goal", "g", "--test-command", "pytest -q"]
        )
        assert args.repo_url == "https://x/y"
        assert args.base_branch == "main"
        assert args.workspace_root == str(Path(tempfile.gettempdir()) / "maistro-workspace" / "rsi")
        assert args.open_prs is False
        assert args.max_turns == 10

    def test_unknown_command_exits_nonzero(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["bogus"])


class TestRunExitPaths:
    def test_exits_2_when_litellm_unconfigured_and_not_allowed_stub(self, capsys):
        code = main(["run", "--repo-url", "x", "--goal", "g", "--test-command", "true"])
        assert code == 2
        assert "LiteLLM is not configured" in capsys.readouterr().err


def _init_repo(root) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / "README.md").write_text("hello\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=root, check=True)


class _FakeMicroVmSandbox:
    def __init__(self) -> None:
        self.destroyed = False

    async def exec(self, command, timeout=60):
        return 0, "ok"

    async def destroy(self):
        self.destroyed = True


class TestCliWiringSmoke:
    """No Docker daemon in this environment: fake the nested MicroVmSandbox and
    keep the LLM in stub mode (no LITELLM_* env — LiteLLMCallable's own
    unconfigured check returns a canned response, no network call), while
    everything else (clone, branch, commit, diff, harness, tournament, JSON
    output) runs for real against a `file://` repo."""

    def test_full_cli_run_completes_and_reports_tests_passed(self, tmp_path, monkeypatch, capsys):
        origin = tmp_path / "origin"
        origin.mkdir()
        _init_repo(origin)

        workspace_root = tmp_path / "maistro-workspace"
        monkeypatch.setattr("maistro.tools.sandbox.workspace.ALLOWED_HOST_ROOTS", (workspace_root,))
        # The scrub hardened `git_clone` with a source policy so an agent
        # cannot hand git a local path, `git://`, or a `-`-prefixed flag.
        # Production clones over https; a hermetic test of *real* git needs a
        # local origin, so it opts into `file://` explicitly AND registers the
        # origin as a verified local source root (empty by default in
        # production) -- the same shape as the ALLOWED_HOST_ROOTS relaxation
        # just above.
        monkeypatch.setattr(
            "maistro.tools.git.server._ALLOWED_CLONE_SCHEMES",
            ("https://", "ssh://", "file://"),
        )
        monkeypatch.setattr(
            "maistro.tools.git.server._ALLOWED_LOCAL_SOURCE_ROOTS",
            (str(tmp_path),),
        )

        async def fake_create_rsi_sandbox(workspace, settings=None, env=None, backend=None):
            return _FakeMicroVmSandbox()

        monkeypatch.setattr("maistro_rsi.runner.create_rsi_sandbox", fake_create_rsi_sandbox)

        code = main(
            [
                "run",
                "--repo-url",
                f"file://{origin}",
                "--goal",
                "no-op goal (LLM is stubbed)",
                "--test-command",
                "true",
                "--workspace-root",
                str(workspace_root),
                "--models",
                "fake/model-1",
                "--allow-stub-llm",
                "--json",
            ]
        )

        assert code == 0
        import json

        # main() routes structlog to stderr (configure_logging) specifically so
        # --json output on stdout is never interleaved with log lines — proven
        # here by parsing stdout directly with no line-stripping needed.
        summary = json.loads(capsys.readouterr().out)
        assert summary["tests_passed"] is True
        assert summary["model_used"] == "fake/model-1"
        assert summary["pr_url"] is None
        assert summary["error"] is None


class TestCliNewWiring:
    """The CLI must wire RsiCycle correctly when LiteLLM is configured,
    and must fail closed on --open-prs if the quarantine gate can't be built."""

    def test_rsi_cycle_receives_llm_call_and_quarantine_when_configured(self, monkeypatch):
        monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway:4000")
        monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "vk-1")

        captured: dict = {}
        import maistro_rsi.cli as cli_mod

        class SpyCycle:
            def __init__(self, *args, **kwargs):
                captured["llm_call"] = kwargs.get("llm_call")
                captured["quarantine_check"] = kwargs.get("quarantine_check")

            async def run(self, baseline, candidate, models):
                from types import SimpleNamespace

                captured["models"] = models
                return SimpleNamespace(
                    run_id="test-run",
                    model_used=models[0],
                    branch_result=SimpleNamespace(tests_passed=True, pr_url=None, error=None),
                    benchmarks_won=0,
                    battles=(),
                    improved=False,
                )

        monkeypatch.setattr(cli_mod, "RsiCycle", SpyCycle)

        code = main(
            [
                "run",
                "--repo-url",
                "https://example.com/unused",
                "--goal",
                "g",
                "--test-command",
                "true",
                "--models",
                "fake/m",
                "--open-prs",
                "--json",
            ]
        )

        # This is a construction-wiring test. The separate CLI smoke test above
        # owns clone/workspace/cycle execution. Keeping this boundary hermetic
        # means a Git, sandbox, DNS, or gateway failure cannot masquerade as a
        # regression in the constructor contract asserted here.
        assert captured["llm_call"] is None
        assert captured["quarantine_check"] is not None
        assert captured["models"] == ["fake/m"]
        assert code == 0

    def test_open_prs_fails_closed_when_quarantine_unbuildable(self, monkeypatch, capsys):
        monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway:4000")
        monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "vk-1")

        import maistro_rsi.cli as cli_mod

        def boom():
            raise RuntimeError("no warden here")

        monkeypatch.setattr(cli_mod, "_build_quarantine_check", boom)

        code = main(
            [
                "run",
                "--repo-url",
                "https://example.com/x",
                "--goal",
                "g",
                "--test-command",
                "true",
                "--models",
                "fake/m",
                "--open-prs",
            ]
        )
        assert code == 2
        assert "quarantine" in capsys.readouterr().err


class TestTestArgv:
    """`--test-argv` carries the vector a dispatching caller already resolved
    against the policy (#305, consumed by the #509 container dispatch). The
    launcher must refuse anything else loudly and early: a malformed vector is
    a caller bug, and quietly falling back to the shell string would re-open
    the exact door the vector exists to close."""

    def test_empty_means_no_vector(self):
        from maistro_rsi.__main__ import _test_argv

        assert _test_argv("") == ()

    def test_a_json_array_of_strings_becomes_a_tuple(self):
        from maistro_rsi.__main__ import _test_argv

        assert _test_argv('["python", "-m", "pytest", "-q"]') == (
            "python",
            "-m",
            "pytest",
            "-q",
        )

    def test_malformed_json_refuses_at_exit_2(self, capsys):
        from maistro_rsi.__main__ import _test_argv

        with pytest.raises(SystemExit) as excinfo:
            _test_argv("python -m pytest")

        assert excinfo.value.code == 2
        assert "JSON array of strings" in capsys.readouterr().err

    def test_a_non_array_refuses_at_exit_2(self, capsys):
        from maistro_rsi.__main__ import _test_argv

        with pytest.raises(SystemExit) as excinfo:
            _test_argv('"python -m pytest"')

        assert excinfo.value.code == 2
        assert "non-empty strings" in capsys.readouterr().err

    def test_non_string_entries_refuse_at_exit_2(self, capsys):
        from maistro_rsi.__main__ import _test_argv

        with pytest.raises(SystemExit) as excinfo:
            _test_argv('["python", 3]')

        assert excinfo.value.code == 2

    def test_empty_string_entries_refuse_at_exit_2(self, capsys):
        from maistro_rsi.__main__ import _test_argv

        with pytest.raises(SystemExit) as excinfo:
            _test_argv('["python", ""]')

        assert excinfo.value.code == 2


async def test_rsi_cli_mutation_contracts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # L59 normalize_litellm_env: first set alias wins (kills break -> continue)
    for var in _ALL_LITELLM_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LITELLM_BASE_URL", "http://first:4000/v1")
    monkeypatch.setenv("LITELLM_URL", "http://second:4000")
    monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-first")
    base_url, api_key = normalize_litellm_env()
    assert base_url == "http://first:4000"
    assert api_key == "sk-first"

    # L93/L94/L96/L101/L102/L103 _default_genome exact field defaults
    g = _default_genome("gid", "gname")
    n = g.topology.nodes[0]
    assert n.temperature == 0.3
    assert n.max_tokens == 4096
    assert n.max_tool_rounds == 5
    assert g.topology.max_cycles == 3
    assert g.topology.beam_width == 1
    assert g.topology.use_scout is False

    # L113/L116/L117/L119 required subcommand & required flags on `run`
    parser = build_parser()
    for bad_argv in (
        [],
        ["run", "--goal", "g", "--test-command", "pytest"],
        ["run", "--repo-url", "https://r", "--test-command", "pytest"],
        ["run", "--repo-url", "https://r", "--goal", "g"],
    ):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(bad_argv)
        assert exc.value.code == 2

    # L182/L183 _resolve_models exception handling: allow_stub_llm=True -> []; False -> None
    async def _fail_discover() -> list[str]:
        raise RuntimeError("offline")

    monkeypatch.setattr(rsi_cli, "discover_models", _fail_discover)
    args_stub = parser.parse_args(
        [
            "run",
            "--repo-url",
            "https://r",
            "--goal",
            "g",
            "--test-command",
            "pytest",
            "--allow-stub-llm",
        ]
    )
    assert await _resolve_models(args_stub) == []
    args_nostub = parser.parse_args(
        ["run", "--repo-url", "https://r", "--goal", "g", "--test-command", "pytest"]
    )
    assert await _resolve_models(args_nostub) is None

    # L198 _build_config sets benchmarks only when args.benchmarks is provided
    args_bench = parser.parse_args(
        [
            "run",
            "--repo-url",
            "https://r",
            "--goal",
            "g",
            "--test-command",
            "pytest",
            "--benchmark",
            "bfcl",
        ]
    )
    assert _build_config(args_bench).benchmarks == ["bfcl"]
    assert _build_config(args_nostub).benchmarks != []

    # L212/L214 _print_summary prints pr_url and error iff truthy
    _print_summary(
        {
            "run_id": "r1",
            "model_used": "m",
            "tests_passed": True,
            "benchmarks_won": 1,
            "benchmarks_total": 1,
            "improved": True,
            "pr_url": "https://pr/1",
            "error": "oops",
        },
        as_json=False,
    )
    out_with = capsys.readouterr().out
    assert "pr_url:" in out_with and "error:" in out_with

    _print_summary(
        {
            "run_id": "r2",
            "model_used": "m",
            "tests_passed": True,
            "benchmarks_won": 0,
            "benchmarks_total": 0,
            "improved": False,
            "pr_url": None,
            "error": None,
        },
        as_json=False,
    )
    out_without = capsys.readouterr().out
    assert "pr_url:" not in out_without and "error:" not in out_without

    # L220/L231 _run rejects partial LiteLLM env BEFORE _resolve_models (kills `and -> or`)
    # and returns 2 when models is None
    orig_resolve = rsi_cli._resolve_models
    resolve_calls: list[int] = []

    async def _ok_models_probe(_args: object) -> list[str]:
        resolve_calls.append(1)
        return ["m1"]

    monkeypatch.setattr(rsi_cli, "_resolve_models", _ok_models_probe)
    monkeypatch.setattr(rsi_cli, "normalize_litellm_env", lambda: ("http://only-url", None))
    assert await _run(args_nostub) == 2
    assert resolve_calls == []
    monkeypatch.setattr(rsi_cli, "normalize_litellm_env", lambda: (None, "sk-only-key"))
    assert await _run(args_nostub) == 2
    assert resolve_calls == []

    monkeypatch.setattr(rsi_cli, "_resolve_models", orig_resolve)
    monkeypatch.setattr(rsi_cli, "normalize_litellm_env", lambda: ("http://ok", "sk-ok"))
    assert await _run(args_nostub) == 2  # discover_models failed -> models is None -> returns 2

    # L282 _run returns 1 (not 0 or 2) when tests_passed is False
    async def _ok_models(_args: object) -> list[str]:
        return ["m1"]

    class _FailCycle:
        def __init__(self, *a: object, **k: object) -> None:
            pass

        async def run(self, baseline: object, candidate: object, models: object) -> object:
            return SimpleNamespace(
                run_id="r-fail",
                model_used="m1",
                branch_result=SimpleNamespace(tests_passed=False, pr_url=None, error="boom"),
                benchmarks_won=0,
                battles=[],
                improved=False,
            )

    monkeypatch.setattr(rsi_cli, "_resolve_models", _ok_models)
    monkeypatch.setattr(rsi_cli, "RsiCycle", _FailCycle)
    assert await _run(args_nostub) == 1


def test_rsi_cli_main_command_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    # L292 main() checks args.command == "run" with non-interned "run", and rejects < "run" ("aaa") and > "run" ("zzz")
    ran_cmds: list[str] = []

    async def _fake_run(a: argparse.Namespace) -> int:
        ran_cmds.append(str(a.command))
        return 0

    monkeypatch.setattr(rsi_cli, "_run", _fake_run)
    monkeypatch.setattr(rsi_cli, "configure_logging", lambda: None)
    fake_parser = argparse.ArgumentParser()
    monkeypatch.setattr(rsi_cli, "build_parser", lambda: fake_parser)

    monkeypatch.setattr(
        fake_parser, "parse_args", lambda _argv: argparse.Namespace(command="".join(["r", "un"]))
    )
    assert main([]) == 0
    assert ran_cmds == ["run"]

    for bad_cmd in ("aaa", "zzz"):
        monkeypatch.setattr(
            fake_parser, "parse_args", lambda _argv, _c=bad_cmd: argparse.Namespace(command=_c)
        )
        with pytest.raises(SystemExit) as exc_cmd:
            main([])
        assert exc_cmd.value.code == 2
