"""Behavioral and security tests for Slice 2D local CI check-map runner."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from maistro.builders.local_ci import (
    CheckResult,
    CheckSpec,
    LocalCiConfigError,
    load_check_map,
    run_local_ci,
)


class TestLoadCheckMap:
    def test_loads_valid_wrapped_and_top_level_check_maps(self, tmp_path: Path) -> None:
        sub = tmp_path / "pkg"
        sub.mkdir()
        wrapped = tmp_path / "ci-check-map.json"
        wrapped.write_text(
            json.dumps(
                {
                    "version": 1,
                    "checks": {
                        "lint": {
                            "cwd": "pkg",
                            "cmd": [sys.executable, "-c", "print('ok')"],
                            "timeout_s": 30,
                        },
                        "e2e": {
                            "cwd": ".",
                            "blocked": True,
                            "reason": "requires live postgres",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        specs = load_check_map(wrapped, repo_root=tmp_path)
        assert set(specs) == {"lint", "e2e"}
        assert specs["lint"].cwd == Path(os.path.realpath(sub))
        assert specs["lint"].cmd == (sys.executable, "-c", "print('ok')")
        assert specs["e2e"].blocked is True
        assert specs["e2e"].cmd == ()
        assert specs["e2e"].reason == "requires live postgres"

        # Top-level check map without "checks" wrapper
        flat = tmp_path / "flat-map.json"
        flat.write_text(
            json.dumps({"unit": {"cmd": [sys.executable, "-c", "print(1)"]}}),
            encoding="utf-8",
        )
        flat_specs = load_check_map(flat, repo_root=tmp_path)
        assert "unit" in flat_specs
        assert flat_specs["unit"].cwd == Path(os.path.realpath(tmp_path))

    def test_fails_closed_on_cwd_escape_symlink_escape_and_invalid_schemas(
        self, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        os.symlink(outside, repo / "escape_link")

        cases = [
            {"bad": {"cwd": "../outside", "cmd": ["echo", "hi"]}},
            {"bad": {"cwd": str(outside), "cmd": ["echo", "hi"]}},
            {"bad": {"cwd": "escape_link", "cmd": ["echo", "hi"]}},
            {"bad": {"cwd": "bad\x00dir", "cmd": ["echo", "hi"]}},
            {"bad": {"cwd": "", "cmd": ["echo", "hi"]}},
            {"bad": {"cmd": "pytest -q"}},  # string shell command forbidden
            {"bad": {"cmd": []}},
            {"bad": {"cmd": ["pytest", ""]}},
            {"bad": {"cmd": None}},
            {"bad": {"cmd": ["pytest"], "timeout_s": 0}},
            {"bad": {"cmd": ["pytest"], "timeout_s": True}},
            {"bad": {"cmd": ["pytest"], "blocked": "yes"}},
            {"bad": {"cmd": ["pytest"], "reason": 123}},
            {"   ": {"cmd": ["pytest"]}},
            {"bad": "not-an-object"},
        ]
        for idx, payload in enumerate(cases):
            cfg = tmp_path / f"bad-{idx}.json"
            cfg.write_text(json.dumps(payload), encoding="utf-8")
            with pytest.raises(LocalCiConfigError):
                load_check_map(cfg, repo_root=repo)

        not_json = tmp_path / "corrupt.json"
        not_json.write_text("{broken", encoding="utf-8")
        with pytest.raises(LocalCiConfigError):
            load_check_map(not_json, repo_root=repo)

        list_root = tmp_path / "list.json"
        list_root.write_text("[]", encoding="utf-8")
        with pytest.raises(LocalCiConfigError, match="JSON object"):
            load_check_map(list_root, repo_root=repo)

        bad_checks = tmp_path / "bad_checks.json"
        bad_checks.write_text(json.dumps({"checks": []}), encoding="utf-8")
        with pytest.raises(LocalCiConfigError, match="checks"):
            load_check_map(bad_checks, repo_root=repo)

        with pytest.raises(LocalCiConfigError, match="repo_root"):
            load_check_map(list_root, repo_root=tmp_path / "missing-repo")


class TestRunLocalCi:
    def test_real_subprocess_pass_fail_timeout_oserror_and_truncation(self, tmp_path: Path) -> None:
        specs = [
            CheckSpec(
                name="pass_check",
                cwd=tmp_path,
                cmd=(sys.executable, "-c", "print('hello' * 600)"),
                timeout_s=10.0,
            ),
            CheckSpec(
                name="fail_check",
                cwd=tmp_path,
                cmd=(sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(2)"),
                timeout_s=10.0,
            ),
            CheckSpec(
                name="timeout_check",
                cwd=tmp_path,
                cmd=(sys.executable, "-c", "import time; time.sleep(5)"),
                timeout_s=0.1,
            ),
            CheckSpec(
                name="missing_bin",
                cwd=tmp_path,
                cmd=("definitely-nonexistent-binary-maistro-xyz",),
                timeout_s=5.0,
            ),
        ]
        report = run_local_ci(specs, profile="smoke")
        assert report.profile == "smoke"
        assert report.ok is False

        by_name = {res.name: res for res in report.results}
        assert by_name["pass_check"].status == "pass"
        assert by_name["pass_check"].returncode == 0
        assert by_name["pass_check"].message.endswith("...[truncated]")

        assert by_name["fail_check"].status == "fail"
        assert by_name["fail_check"].returncode == 2
        assert "boom" in by_name["fail_check"].message

        assert by_name["timeout_check"].status == "timeout"
        assert by_name["timeout_check"].returncode is None

        assert by_name["missing_bin"].status == "fail"
        assert by_name["missing_bin"].returncode is None

    def test_blocked_fails_closed_unless_explicitly_allowed_and_runner_seam(
        self, tmp_path: Path
    ) -> None:
        called: list[str] = []

        def fake_runner(spec: CheckSpec) -> CheckResult:
            called.append(spec.name)
            return CheckResult(
                name=spec.name,
                status="skip" if spec.name == "optional" else "pass",
                duration_s=0.01,
                returncode=0,
                message="ok",
            )

        specs = {
            "lint": CheckSpec(name="lint", cwd=tmp_path, cmd=("ruff", "check")),
            "optional": CheckSpec(name="optional", cwd=tmp_path, cmd=("echo", "skip")),
            "blocked_e2e": CheckSpec(
                name="blocked_e2e",
                cwd=tmp_path,
                cmd=(),
                blocked=True,
                reason="docker daemon unavailable",
            ),
        }

        strict_report = run_local_ci(specs, profile="pr", runner=fake_runner)
        assert called == ["lint", "optional"]  # blocked check never executed
        assert strict_report.ok is False

        permissive_report = run_local_ci(
            specs,
            profile="pr",
            runner=fake_runner,
            allow_blocked=True,
        )
        assert permissive_report.ok is True
