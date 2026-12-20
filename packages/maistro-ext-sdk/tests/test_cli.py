"""The SDK's console validator — the author-facing face of M9-A1.

`maistro-ext-sdk validate <dir>` must reject a manifest without importing the
extension, from any shell, with a non-zero exit and the offending token on
stderr. These tests drive `main()` directly (exit codes, output) and the
console-script wiring through the built metadata when available.
"""

from __future__ import annotations

import json
import runpy
import shutil
import sys
from pathlib import Path

import pytest

from maistro_ext_sdk import cli as cli_mod
from maistro_ext_sdk import public_json_schema
from maistro_ext_sdk.cli import build_parser, main


@pytest.fixture
def ext_copy(tmp_path: Path, example_dir: Path) -> Path:
    dest = tmp_path / "ext"
    shutil.copytree(example_dir, dest)
    return dest


class TestValidateCommand:
    def test_valid_extension_prints_summary_and_exits_zero(
        self, ext_copy: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["validate", str(ext_copy)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["id"] == "acme.weather"
        assert payload["entrypoint"] == "acme_weather.plugin:PLUGIN"

    def test_unknown_authority_exits_nonzero_and_names_the_token(
        self, ext_copy: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = json.loads((ext_copy / "extension.json").read_text(encoding="utf-8"))
        manifest["capabilities"] = ["host.kernel"]
        (ext_copy / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
        assert main(["validate", str(ext_copy)]) == 1
        err = capsys.readouterr().err
        assert "REJECTED" in err
        assert "host.kernel" in err

    def test_rejection_does_not_import_the_extension(
        self, ext_copy: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (ext_copy / "acme_weather" / "plugin.py").write_text(
            'raise RuntimeError("imported during CLI validation")\n', encoding="utf-8"
        )
        assert main(["validate", str(ext_copy)]) == 0
        assert "imported" not in capsys.readouterr().out

    def test_missing_directory_exits_nonzero(self, tmp_path: Path) -> None:
        assert main(["validate", str(tmp_path / "nope")]) == 1


class TestSchemaAndVersionCommands:
    def test_schema_command_prints_the_public_schema(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["schema"]) == 0
        schema = json.loads(capsys.readouterr().out)
        assert schema["additionalProperties"] is False
        assert schema["$schema"].endswith("2020-12/schema")

    def test_schema_command_writes_to_a_file(self, tmp_path: Path) -> None:
        out = tmp_path / "schema.json"
        assert main(["schema", "--out", str(out)]) == 0
        assert json.loads(out.read_text(encoding="utf-8"))["type"] == "object"

    def test_contract_version_flag_is_queryable(self, capsys: pytest.CaptureFixture[str]) -> None:
        from maistro_ext_sdk import contract_version

        assert main(["--contract-version"]) == 0
        assert capsys.readouterr().out.strip() == contract_version()


class TestConsoleScriptWiring:
    def test_console_script_is_declared(self) -> None:
        import tomllib
        from pathlib import Path as P

        data = tomllib.loads(
            (P(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
        )
        assert data["project"]["scripts"] == {"maistro-ext-sdk": "maistro_ext_sdk.cli:main"}

    def test_parser_rejects_unknown_subcommand(self, capsys: pytest.CaptureFixture[str]) -> None:
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["frobnicate"])


class TestNoCommand:
    def test_no_command_prints_help_and_exits_2(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Reaching the dispatcher without a subcommand is a usage error, not
        a crash and not a silent success."""
        assert main([]) == 2
        assert "usage:" in capsys.readouterr().out


class TestCliMutationContracts:
    def test_new_command_requires_publisher_and_scaffolds_and_handles_error(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # L60 (required=True on --publisher)
        with pytest.raises(SystemExit):
            main(["new", "widget"])
        capsys.readouterr()

        # L128 (non-interned "new"), L143 (root / "extension.json"), L158 (indent=2), L161 (return 0)
        out_dir = tmp_path / "widget"
        cmd_new = "".join(["n", "ew"])
        rc = main([cmd_new, "widget", "--publisher", "acme", "--out", str(out_dir)])
        assert rc == 0
        raw_new = capsys.readouterr().out
        parsed_new = json.loads(raw_new)
        assert raw_new == json.dumps(parsed_new, indent=2) + "\n"
        assert parsed_new["id"] == "acme.widget"

        # L140 (except ScaffoldError) & L142 (return 1) on non-empty dir without --force
        rc_err = main(["new", "widget", "--publisher", "acme", "--out", str(out_dir)])
        assert rc_err == 1
        assert "SCAFFOLD-REJECTED" in capsys.readouterr().err

        # L100 (non-interned "schema"), L101 (indent=2, sort_keys=True), L102 (out <= "-")
        cmd_schema = "".join(["sch", "ema"])
        assert main([cmd_schema]) == 0
        raw_schema = capsys.readouterr().out
        assert raw_schema == json.dumps(public_json_schema(), indent=2, sort_keys=True) + "\n"

        # Relative filename starting with '!' (< '-') kills args.out <= "-"
        monkeypatch.chdir(tmp_path)
        assert main(["schema", "--out", "!schema.json"]) == 0
        assert (tmp_path / "!schema.json").exists()
        assert capsys.readouterr().out == ""

        # L108 (non-interned "validate") & L123 (indent=2)
        cmd_val = "".join(["val", "idate"])
        assert main([cmd_val, str(out_dir)]) == 0
        raw_val = capsys.readouterr().out
        parsed_val = json.loads(raw_val)
        assert raw_val == json.dumps(parsed_val, indent=2) + "\n"

        # L167 (if __name__ == "__main__": sys.exit(main()) — kills Eq_Lt)
        monkeypatch.setattr(sys, "argv", ["maistro-ext-sdk", "--contract-version"])
        with pytest.raises(SystemExit) as exc_info:
            runpy.run_path(str(Path(cli_mod.__file__)), run_name="__main__")
        assert exc_info.value.code == 0
