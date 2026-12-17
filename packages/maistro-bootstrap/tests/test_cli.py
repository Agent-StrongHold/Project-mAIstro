"""CLI output tests for maistro-install."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
import typer

from maistro_bootstrap.cli import (
    _load_raw_answers,
    _maybe_apply,
    _maybe_stage_bootstrap_credentials,
    _print_human_plan,
    _resolve_answers,
    main,
)
from maistro_bootstrap.credentials import (
    BOOTSTRAP_CREDENTIALS_FILENAME,
    ENV_CREDENTIALS_FILE,
    build_bootstrap_credentials,
    write_bootstrap_credentials,
)
from maistro_bootstrap.schema import InstallAnswersV1, parse_answers_dict


def _answers() -> InstallAnswersV1:
    return InstallAnswersV1.model_validate(
        {"admin_user": "root-admin", "daily_driver_user": "alice"}
    )


def test_human_plan_prints_copier_command_when_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    printed: list[str] = []

    def capture(value: object, **kwargs: object) -> None:
        printed.append(str(value))

    monkeypatch.setattr("maistro_bootstrap.cli.console.print", capture)

    answers = parse_answers_dict(
        {"schema_version": "1", "product": "autonoetic", "stack_bringup": "none"}
    )
    plan = {
        "shell_commands": ["# === maistro-install plan (default: print only) ==="],
        "copier_command": (
            "uv run copier copy --data product_template=autonoetic "
            "https://github.com/Agent-StrongHold/Project-mAIstro.git '../my product'"
        ),
    }

    _print_human_plan(plan, answers, repo="/tmp/maistro-root")

    joined = "\n".join(printed)
    assert "# Copier (available after `uv sync`)" in joined
    assert "uv run copier copy --data product_template=autonoetic" in joined


def _capture_cli_prints(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture `console.print` calls from the CLI module under test."""
    printed: list[str] = []

    def capture(value: object, **kwargs: object) -> None:
        printed.append(str(value))

    monkeypatch.setattr("maistro_bootstrap.cli.console.print", capture)
    monkeypatch.delenv(ENV_CREDENTIALS_FILE, raising=False)
    return printed


def test_a_valid_staging_skips_the_prompt_without_rewriting_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The "already staged" skip keys on validated staging, not bare
    existence (#809 AC-3): a parse-valid private file short-circuits the
    prompts and is reused, not re-staged."""
    printed = _capture_cli_prints(monkeypatch)
    write_bootstrap_credentials(
        tmp_path, build_bootstrap_credentials(_answers(), admin_password="a", user_password="u")
    )
    staged = tmp_path / BOOTSTRAP_CREDENTIALS_FILENAME
    before = staged.stat()

    _maybe_stage_bootstrap_credentials(_answers(), tmp_path)

    assert any("already staged" in text for text in printed)
    after = staged.stat()
    assert after.st_ino == before.st_ino  # reused, not overwritten
    assert not any("passwords now" in text for text in printed)  # never prompted


def test_without_a_staging_or_a_tty_credentials_defer_to_the_setup_wizard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nothing validly staged and no interactive stdin: the run defers
    account creation to the UI Setup wizard instead of staging a file."""
    printed = _capture_cli_prints(monkeypatch)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    _maybe_stage_bootstrap_credentials(_answers(), tmp_path)

    joined = "\n".join(printed)
    assert "No TTY" in joined
    assert not (tmp_path / BOOTSTRAP_CREDENTIALS_FILENAME).exists()


def test_cli_mutation_contracts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # L154/L158/L165/L169 main parameter defaults
    sig = inspect.signature(main)
    assert sig.parameters["dry_run"].default is True
    assert sig.parameters["json_out"].default is False
    assert sig.parameters["apply_flag"].default is False
    assert sig.parameters["yes"].default is False

    # L25 _load_raw_answers rejects non-mapping YAML and accepts mapping
    list_yaml = tmp_path / "list.yaml"
    list_yaml.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(typer.BadParameter, match="YAML mapping"):
        _load_raw_answers(list_yaml)

    valid_yaml = tmp_path / "valid.yaml"
    valid_yaml.write_text("schema_version: '1'\nstack_bringup: none\n", encoding="utf-8")
    assert _resolve_answers(valid_yaml).stack_bringup == "none"

    # L31/L34 ValidationError -> typer.BadParameter
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("schema_version: '1'\nunknown_bogus_key: 1\n", encoding="utf-8")
    with pytest.raises(typer.BadParameter):
        _resolve_answers(bad_yaml)

    # L39/L43 _resolve_answers(None): non-TTY exits 2; TTY calls collect_answers_interactive
    _capture_cli_prints(monkeypatch)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(typer.Exit) as exc_notty:
        _resolve_answers(None)
    assert exc_notty.value.exit_code == 2

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    sentinel_answers = _answers()
    monkeypatch.setattr(
        "maistro_bootstrap.cli.collect_answers_interactive", lambda: sentinel_answers
    )
    assert _resolve_answers(None) is sentinel_answers

    # L83/L85 _maybe_stage_bootstrap_credentials TTY confirm default=True; decline skips
    printed = _capture_cli_prints(monkeypatch)
    confirm_defaults: list[object] = []

    def _decline(prompt: str, *, default: bool = False) -> bool:
        confirm_defaults.append(default)
        return False

    monkeypatch.setattr("maistro_bootstrap.cli.typer.confirm", _decline)
    _maybe_stage_bootstrap_credentials(_answers(), tmp_path)
    assert confirm_defaults == [True]
    assert any("Skipped" in p for p in printed)
    assert not (tmp_path / BOOTSTRAP_CREDENTIALS_FILENAME).exists()

    # L99/L103/L104/L108/L109/L115 _print_human_plan markup/highlight kwargs, product, stack_bringup == "root_full"
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        "maistro_bootstrap.cli.console.print",
        lambda val, **kw: calls.append((str(val), dict(kw))),
    )
    ans_none_prod = InstallAnswersV1.model_construct(
        features=set(),
        compose_addons=set(),
        product=None,
        stack_bringup="".join(["root", "_full"]),
    )
    _print_human_plan(
        {"shell_commands": ["echo hi"], "copier_command": "copier copy"},
        ans_none_prod,
        repo=None,
    )
    assert any("(none)" in txt for txt, _ in calls)
    assert any(
        txt == "echo hi" and kw == {"markup": False, "highlight": False} for txt, kw in calls
    )
    assert any("# Copier" in txt and kw == {"markup": False} for txt, kw in calls)
    assert any(
        txt == "copier copy" and kw == {"markup": False, "highlight": False} for txt, kw in calls
    )
    assert any("apply_spec is missing" in txt for txt, _ in calls)

    # Non-None product does NOT print "(none)"; stack_bringup < "root_full" ("none") and > "root_full" ("zzz") do NOT warn
    for sb in ("none", "zzz"):
        calls.clear()
        ans_sb = InstallAnswersV1.model_construct(
            features=set(), compose_addons=set(), product="turing", stack_bringup=sb
        )
        _print_human_plan({"shell_commands": []}, ans_sb, repo=None)
        assert any("turing" in txt and "(none)" not in txt for txt, _ in calls)
        assert not any("apply_spec is missing" in txt for txt, _ in calls)

    # L123/L125/L126/L128/L130/L132/L134 _maybe_apply branches
    _capture_cli_prints(monkeypatch)
    with pytest.raises(typer.Exit) as exc_nospec:
        _maybe_apply({}, yes=True)
    assert exc_nospec.value.exit_code == 3

    apply_defaults: list[object] = []

    def _confirm_false(prompt: str, *, default: bool = True) -> bool:
        apply_defaults.append(default)
        return False

    monkeypatch.setattr("maistro_bootstrap.cli.typer.confirm", _confirm_false)
    with pytest.raises(typer.Exit) as exc_abort:
        _maybe_apply({"apply_spec": {"cwd": ".", "argv": ["echo"]}}, yes=False)
    assert apply_defaults == [False]
    assert exc_abort.value.exit_code == 0

    # yes=False + confirm True + rc=0 completes
    monkeypatch.setattr("maistro_bootstrap.cli.typer.confirm", lambda *a, **k: True)
    monkeypatch.setattr("maistro_bootstrap.cli.run_apply_spec", lambda spec: 0)
    _maybe_apply({"apply_spec": {"cwd": ".", "argv": ["echo"]}}, yes=False)

    # yes=True skips confirm; rc=1 -> exit 1; rc=-1 -> exit -1
    def _must_not_confirm(*a: object, **k: object) -> bool:
        raise AssertionError("confirm should not be called when yes=True")

    monkeypatch.setattr("maistro_bootstrap.cli.typer.confirm", _must_not_confirm)
    for rc in (1, -1):
        monkeypatch.setattr("maistro_bootstrap.cli.run_apply_spec", lambda spec, _rc=rc: _rc)
        with pytest.raises(typer.Exit) as exc_rc:
            _maybe_apply({"apply_spec": {"cwd": ".", "argv": ["echo"]}}, yes=True)
        assert exc_rc.value.exit_code == rc

    # L199/L202/L207/L209/L211/L216/L219/L220 main() branches
    seen_roots: list[object] = []
    materialized: list[Path] = []
    applied: list[bool] = []
    json_printed: list[object] = []

    monkeypatch.setattr("maistro_bootstrap.cli.find_maistro_engine_root", lambda: tmp_path / "auto")
    monkeypatch.setattr(
        "maistro_bootstrap.cli.build_install_plan",
        lambda ans, *, repo_root, copier_dest: (
            seen_roots.append(repo_root),
            {
                "repo_root": str(repo_root),
                "shell_commands": [],
                "apply_spec": {"cwd": ".", "argv": ["x"]},
            },
        )[1],
    )
    monkeypatch.setattr(
        "maistro_bootstrap.cli.materialize_install_artifacts",
        lambda plan, d: (materialized.append(d), [d / "a"])[1],
    )
    monkeypatch.setattr(
        "maistro_bootstrap.cli._maybe_stage_bootstrap_credentials", lambda ans, d: None
    )
    monkeypatch.setattr("maistro_bootstrap.cli._maybe_apply", lambda plan, y: applied.append(y))
    monkeypatch.setattr(
        "maistro_bootstrap.cli.console.print_json", lambda *, data: json_printed.append(data)
    )

    # explicit maistro_root + materialize_dir + json_out=False + apply_flag=False
    printed = _capture_cli_prints(monkeypatch)
    explicit_root = tmp_path / "explicit"
    mat_dir = tmp_path / "mat"
    main(
        answers_file=valid_yaml,
        dry_run=True,
        json_out=False,
        apply_flag=False,
        yes=False,
        maistro_root=explicit_root,
        materialize_dir=mat_dir,
    )
    assert seen_roots[-1] == explicit_root
    assert materialized == [mat_dir]
    assert any("Materialized artifacts" in p for p in printed)
    assert any("Print-only" in p for p in printed)
    assert not applied

    # maistro_root=None + materialize_dir=None + json_out=True + apply_flag=False + dry_run=False
    printed = _capture_cli_prints(monkeypatch)
    materialized.clear()
    json_printed.clear()
    main(
        answers_file=valid_yaml,
        dry_run=False,
        json_out=True,
        apply_flag=False,
        yes=False,
        maistro_root=None,
        materialize_dir=None,
    )
    assert seen_roots[-1] == tmp_path / "auto"
    assert not materialized
    assert len(json_printed) == 1
    assert not applied
    assert not any("ignored" in p for p in printed)

    # json_out=True + apply_flag=True + dry_run=True -> ignored, not applied
    printed = _capture_cli_prints(monkeypatch)
    main(answers_file=valid_yaml, dry_run=True, json_out=True, apply_flag=True, yes=False)
    assert not applied
    assert any("ignored" in p for p in printed)

    # json_out=True + apply_flag=False + dry_run=True -> NOT ignored and NOT applied (kills L211 `and -> or`)
    printed = _capture_cli_prints(monkeypatch)
    main(answers_file=valid_yaml, dry_run=True, json_out=True, apply_flag=False, yes=False)
    assert not applied
    assert not any("ignored" in p for p in printed)

    # json_out=True + apply_flag=True + dry_run=False -> applied
    main(answers_file=valid_yaml, dry_run=False, json_out=True, apply_flag=True, yes=True)
    assert applied == [True]

    # json_out=False + apply_flag=True + dry_run=True -> ignored; dry_run=False -> applied
    applied.clear()
    printed = _capture_cli_prints(monkeypatch)
    main(answers_file=valid_yaml, dry_run=True, json_out=False, apply_flag=True, yes=False)
    assert not applied
    assert any("ignored" in p for p in printed)

    main(answers_file=valid_yaml, dry_run=False, json_out=False, apply_flag=True, yes=False)
    assert applied == [False]
