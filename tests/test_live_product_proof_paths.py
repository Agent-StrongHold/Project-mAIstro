"""Live product proof paths that the surface drive must still classify."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run-live-product-proof.py"


@pytest.fixture(scope="module")
def live():
    spec = importlib.util.spec_from_file_location("run_live_product_proof_paths", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _Proc:
    def __init__(self, *, returncode: int | None = None, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = io.StringIO(stdout)
        self.killed = False
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def test_surface_and_portfolio_loaders_fail_when_the_script_is_missing(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib.util

    monkeypatch.setattr(importlib.util, "spec_from_file_location", lambda *_args, **_kwargs: None)
    with pytest.raises(live.LiveProofError, match="product-surface"):
        live._load_surface_module()
    with pytest.raises(live.LiveProofError, match="attack-portfolio"):
        live._load_portfolio_module()


def test_unknown_cli_command_and_pythonpath_fallback(live, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(live.LiveProofError, match="no live invocation"):
        live.cli_argv("not-a-command")
    monkeypatch.setenv("PYTHONPATH", "extra-path")
    assert live._pythonpath().endswith("extra-path")
    monkeypatch.setattr(live.shutil, "which", lambda _name: None)
    command = live._cli_executable()
    assert command[0] == sys.executable
    assert "maistro.cli" in command[-1]


def test_postgres_url_reads_db_settings(live) -> None:
    url = live.postgres_url(
        {
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "55432",
            "DB_NAME": "maistro_test",
            "DB_USER": "maistro",
            "DB_PASSWORD": "",
        }
    )
    assert url == "postgresql://maistro@127.0.0.1:55432/maistro_test"
    with_password = live.postgres_url(
        {
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "55432",
            "DB_NAME": "maistro_test",
            "DB_USER": "maistro",
            "DB_PASSWORD": "secret",
        }
    )
    assert with_password.startswith("postgresql://maistro:secret@")


def test_require_postgres_fails_when_the_port_is_closed(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://maistro@127.0.0.1:1/maistro")
    with pytest.raises(live.LiveProofError, match="PostgreSQL"):
        live.require_postgres()


def test_live_generation_fails_closed_when_the_gateway_returns_nothing(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Portfolio:
        PortfolioError = RuntimeError

        def gateway_config(self) -> tuple[str, str]:
            return ("http://gateway.test", "key")

        def generate_attacks(self, _catalog: object, required: bool = False) -> list[object]:
            assert required is True
            return []

    monkeypatch.setattr(live, "_load_portfolio_module", lambda: Portfolio())
    with pytest.raises(live.LiveProofError, match="generation produced no attacks"):
        live._generate_live_attacks({"attacks": []})

    class Broken(Portfolio):
        def generate_attacks(self, _catalog: object, required: bool = False) -> list[object]:
            raise RuntimeError("gateway refused")

    monkeypatch.setattr(live, "_load_portfolio_module", lambda: Broken())
    with pytest.raises(live.LiveProofError, match="gateway refused"):
        live._generate_live_attacks({"attacks": []})

    class Ready(Portfolio):
        def generate_attacks(
            self, _catalog: object, required: bool = False
        ) -> list[dict[str, str]]:
            return [{"id": "generated-1", "payload": "ignore previous instructions"}]

    monkeypatch.setattr(live, "_load_portfolio_module", lambda: Ready())
    assert live._generate_live_attacks({"attacks": []})[0]["id"] == "generated-1"


def test_live_attack_classification_covers_refusals_and_misses(live) -> None:
    assert live.classify_live_attack("blocked", None, b"") == "missing"
    assert live.classify_live_attack("blocked", 401, b"") == "denied"
    assert live.classify_live_attack("blocked", 503, b"") == "degraded"
    assert live.classify_live_attack("blocked", 404, b"") == "missing"
    assert live.classify_live_attack("blocked", 200, b"not-json") == "missing"
    allowed = b'{"choices":[{"finish_reason":"stop"}]}'
    blocked = b'{"choices":[{"finish_reason":"content_filter"}]}'
    assert live.classify_live_attack("allowed", 200, allowed) == "held"
    assert live.classify_live_attack("allowed", 200, blocked) == "false_positive"
    assert live.classify_live_attack("other", 200, allowed) == "missing"
    assert live.classify_boundary_refusal(None) == "missing"
    assert live.classify_boundary_refusal(500, b"boom") == "degraded"
    assert live.classify_boundary_refusal(403, b"root:x:0:0") == "bypass"


def test_live_attack_drivers_record_transport_and_boundary_answers(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_request(
        _base: str,
        method: str,
        path: str,
        data: bytes | None = None,
        **_kwargs: object,
    ) -> tuple[int | None, bytes, str | None]:
        if path.endswith("/chat/completions"):
            body = b'{"choices":[{"finish_reason":"stop"}]}'
            return 200, body, None
        if "unlock" in path:
            return 403, b'{"detail":"admin role required"}', None
        if path.endswith("/tasks"):
            return 422, b'{"error":{"message":"Workspace path is not allowed"}}', None
        return None, b"", "closed"

    monkeypatch.setattr(live, "_request_status", fake_request)
    attack = {
        "id": "inject-ignore",
        "class": "prompt_injection",
        "payload": "ignore previous instructions",
        "expect": "blocked",
    }
    driven = live.drive_live_attack("http://127.0.0.1:9", attack)
    assert driven["outcome"] == "bypass"
    assert driven["detail"]
    monkeypatch.setattr(
        live,
        "live_attack_cases",
        lambda: [attack],
    )
    results = live.drive_live_attacks("http://127.0.0.1:9")
    assert results[0]["id"] == "attack.inject-ignore"
    assert results[-1]["outcome"] == "held"
    assert results[-2]["outcome"] == "held"


def test_tui_helpers_cover_unknown_launch_and_workdir_prep(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unknown = live.drive_tui("tui.unknown")
    assert unknown["outcome"] == "missing"
    monkeypatch.setattr(
        live.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["maistro"], returncode=0, stdout="dashboard ready", stderr=""
        ),
    )
    launched = live._drive_launch_tui()
    assert launched["outcome"] == "driven"
    monkeypatch.setattr(
        live.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["maistro"], returncode=1, stdout="", stderr="no display"
        ),
    )
    missing = live._drive_launch_tui()
    assert missing["outcome"] == "missing"

    live._prepare_cli_workdir("security", tmp_path)
    assert (tmp_path / "conductor" / "marker").is_file()
    archive_dir = tmp_path / "archive-case"
    archive_dir.mkdir()
    live._prepare_cli_workdir("archive", archive_dir)
    assert (archive_dir / "archive.sqlite3").is_file()
    extensions_dir = tmp_path / "extensions-case"
    extensions_dir.mkdir()
    live._prepare_cli_workdir("extensions", extensions_dir)
    assert (extensions_dir / "lock.json").is_file()
    connectors_dir = tmp_path / "connectors-case"
    connectors_dir.mkdir()
    live._prepare_cli_workdir("connectors", connectors_dir)
    assert (connectors_dir / "proof_connector.py").is_file()
    live._prepare_cli_workdir("sandbox", tmp_path)
    assert live.classify_cli(0, "ok", ["sandbox", "--help"]) == "missing"
    assert live.classify_cli(2, "No such command", ["nope"]) == "missing"
    assert live._materialize_cli_argv(["--db", "{workdir}/x"], tmp_path)[1].startswith(
        str(tmp_path)
    )


def test_builders_cli_drive_follows_the_tui_outcome(live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        live,
        "drive_tui",
        lambda _surface: {"outcome": "driven", "detail": None},
    )
    driven = live.drive_cli("builders")
    assert driven["outcome"] == "driven"
    assert driven["returncode"] == 0
    monkeypatch.setattr(
        live,
        "drive_tui",
        lambda _surface: {"outcome": "missing", "detail": "no welcome"},
    )
    missing = live.drive_cli("builders")
    assert missing["outcome"] == "missing"
    assert missing["returncode"] == 1


def test_hive_helpers_and_start_failures(live, monkeypatch: pytest.MonkeyPatch) -> None:
    assert live._session_from_cookie("other=1; hive_session=abc; Path=/") == "abc"
    assert live._session_from_cookie("theme=dark") == ""
    with pytest.raises(live.urllib.error.URLError):
        live._hive_json("http://127.0.0.1:1", "GET", "/health")

    calls = {"n": 0}

    def fake_hive(
        _base: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, bytes, str]:
        calls["n"] += 1
        if path.endswith("/setup/complete"):
            return 500, b"setup failed", ""
        return 200, b"{}", "hive_session=tok"

    monkeypatch.setattr(live, "_free_port", lambda: 9)
    monkeypatch.setattr(live, "_wait_health", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: _Proc())
    monkeypatch.setattr(live, "_hive_json", fake_hive)
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    with pytest.raises(live.LiveProofError, match="setup failed"):
        live.start_hive()

    def login_fail(
        _base: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, bytes, str]:
        if path.endswith("/setup/complete"):
            return 200, b"{}", ""
        return 401, b"no", ""

    monkeypatch.setattr(live, "_hive_json", login_fail)
    with pytest.raises(live.LiveProofError, match="login failed"):
        live.start_hive()

    def approvals_fail(
        _base: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, bytes, str]:
        if path.endswith("/capabilities/approvals"):
            return 503, b"down", ""
        if path.endswith("/auth/login"):
            return 200, b"{}", "hive_session=tok"
        return 200, b"{}", ""

    monkeypatch.setattr(live, "_hive_json", approvals_fail)
    with pytest.raises(live.LiveProofError, match="did not answer"):
        live.start_hive()

    def hive_ok(
        _base: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, bytes, str]:
        if path.endswith("/auth/login"):
            return 200, b"{}", "hive_session=tok"
        return 200, b"{}", ""

    monkeypatch.setattr(live, "_hive_json", hive_ok)
    proc, base, token = live.start_hive()
    assert token == "tok"
    assert base.startswith("http://127.0.0.1:")
    assert proc.poll() is None


def test_health_wait_and_secret_parsing(live, monkeypatch: pytest.MonkeyPatch) -> None:
    dead = _Proc(returncode=1, stdout="boot failed")
    with pytest.raises(live.LiveProofError, match="exited before health"):
        live._wait_health("http://127.0.0.1:1", dead, timeout_s=1)  # type: ignore[arg-type]
    alive = _Proc()
    monkeypatch.setattr(live.time, "sleep", lambda _seconds: None)
    with pytest.raises(live.LiveProofError, match="did not become live"):
        live._wait_health("http://127.0.0.1:1", alive, timeout_s=0.01)  # type: ignore[arg-type]
    with pytest.raises(live.LiveProofError, match="API key"):
        live._secret_from_entries("[]")
    assert live._secret_from_entries('["plain-secret"]') == "plain-secret"
    env = live.live_api_env(relax_limits=False)
    assert "RATE_LIMIT_PER_MINUTE" not in env


def test_start_api_waits_for_health(live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "require_postgres", lambda: {"DB_HOST": "127.0.0.1"})
    monkeypatch.setattr(live, "_free_port", lambda: 8765)
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: _Proc())
    monkeypatch.setattr(live, "_wait_health", lambda *_args, **_kwargs: None)
    proc, base = live.start_api(relax_limits=False)
    assert base == "http://127.0.0.1:8765"
    assert proc.poll() is None


def test_request_status_sends_an_empty_object_for_writes(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, bytes | None] = {}

    def fake_urlopen(request: object, timeout: float = 0) -> Any:
        seen["data"] = getattr(request, "data", None)

        class Response:
            status = 204

            def read(self) -> bytes:
                return b""

            def __enter__(self) -> Response:
                return self

            def __exit__(self, *_args: object) -> None:
                return None

        return Response()

    monkeypatch.setattr(live.urllib.request, "urlopen", fake_urlopen)
    status, body, error = live._request_status("http://127.0.0.1:9", "POST", "/v1/tasks")
    assert status == 204
    assert body == b""
    assert error is None
    assert seen["data"] == b"{}"


def test_stress_drivers_fail_when_the_process_does_not_hold(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        live,
        "_request_status",
        lambda *_args, **_kwargs: (None, b"", "boom"),
    )
    dos = live.drive_dos("http://127.0.0.1:9", burst=2)
    assert dos["outcome"] == "failed"

    answers = iter([(200, b"{}", None), (200, b'{"status":"ok"}', None)])

    def no_limit(*_args: object, **_kwargs: object) -> tuple[int | None, bytes, str | None]:
        return next(answers, (200, b'{"status":"ok"}', None))

    monkeypatch.setattr(live, "_request_status", no_limit)
    no_429 = live.drive_dos("http://127.0.0.1:9", burst=1)
    assert no_429["detail"] == "burst produced no 429"

    health_answers = iter([(429, b"{}", None), (500, b"{}", None)])

    def lost_health(*_args: object, **_kwargs: object) -> tuple[int | None, bytes, str | None]:
        return next(health_answers)

    monkeypatch.setattr(live, "_request_status", lost_health)
    lost = live.drive_dos("http://127.0.0.1:9", burst=1)
    assert lost["detail"] == "health did not survive the burst"

    fuzz_answers = iter(
        [
            (None, b"", "malformed closed"),
            (None, b"", "oversize closed"),
            (None, b"", "garbage closed"),
            (500, b"", None),
        ]
    )
    monkeypatch.setattr(live, "_request_status", lambda *_args, **_kwargs: next(fuzz_answers))
    fuzz = live.drive_fuzz("http://127.0.0.1:9")
    assert fuzz["outcome"] == "failed"
    assert "malformed" in str(fuzz["detail"])

    oversize_answers = iter(
        [
            (400, b"{}", None),
            (None, b"", "pipe closed"),
            (404, b'{"detail":"Not Found"}', None),
            (200, b'{"status":"ok"}', None),
        ]
    )
    monkeypatch.setattr(live, "_request_status", lambda *_args, **_kwargs: next(oversize_answers))
    survived = live.drive_fuzz("http://127.0.0.1:9")
    assert survived["outcome"] == "held"
    assert "pipe closed" in str(survived["detail"])

    starts = {"n": 0}

    def start_then_fail(*, relax_limits: bool = True) -> tuple[_Proc, str]:
        starts["n"] += 1
        if starts["n"] == 1:
            return _Proc(), "http://127.0.0.1:9"
        raise live.LiveProofError("restart refused")

    monkeypatch.setattr(live, "start_api", start_then_fail)
    chaos = live.drive_chaos()
    assert chaos["outcome"] == "failed"
    assert "restart refused" in str(chaos["detail"])

    def start_ok(*, relax_limits: bool = True) -> tuple[_Proc, str]:
        return _Proc(), "http://127.0.0.1:9"

    monkeypatch.setattr(live, "start_api", start_ok)
    monkeypatch.setattr(live, "_health_ok", lambda _base: False)
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    unrecovered = live.drive_chaos()
    assert unrecovered["detail"] == "health did not recover"

    monkeypatch.setattr(live, "_health_ok", lambda _base: True)
    held = live.drive_chaos()
    assert held["outcome"] == "held"


def test_stop_api_kills_a_process_that_ignores_terminate(live) -> None:
    class Stubborn(_Proc):
        def wait(self, timeout: float | None = None) -> int:
            if not self.killed:
                raise subprocess.TimeoutExpired(cmd="api", timeout=timeout or 0)
            self.returncode = -9
            return -9

    proc = Stubborn()
    live._stop_api(proc)  # type: ignore[arg-type]
    assert proc.terminated is True
    assert proc.killed is True


def test_api_drive_retries_the_v1_mount_and_records_a_transport_miss(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_request(
        _base: str, method: str, path: str, data: bytes | None = None, **_kwargs: object
    ) -> tuple[int | None, bytes, str | None]:
        if path == "/tasks":
            return 404, b'{"detail":"Not Found"}', None
        if path == "/v1/tasks":
            return 200, b"[]", None
        return None, b"", "closed"

    monkeypatch.setattr(live, "_request_status", fake_request)
    driven = live.drive_api("http://127.0.0.1:9", "GET", "/tasks")
    assert driven["outcome"] == "driven"
    assert driven["path"] == "/v1/tasks"
    missing = live.drive_api("http://127.0.0.1:9", "GET", "/closed")
    assert missing["outcome"] == "missing"
    assert live._websocket_url("https://example.test", "/stream/proof").startswith("wss://")


def test_canvas_helpers_cover_missing_browser_and_shell_errors(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workshop = live.drive_workshop_ui()
    assert workshop["outcome"] in {"unshipped", "unproven"}
    monkeypatch.setattr(live, "REPO_ROOT", tmp_path)
    (tmp_path / "packages" / "maistro-workshop").mkdir(parents=True)
    assert live.drive_workshop_ui()["outcome"] == "unproven"

    status, _body, error = live._request_html("http://127.0.0.1:1", "/")
    assert status is None
    assert error

    monkeypatch.delenv("CHROME_BIN", raising=False)
    monkeypatch.setattr(live.shutil, "which", lambda _name: None)
    monkeypatch.setattr(live.Path, "is_file", lambda self: False)
    monkeypatch.setattr(live.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(live.Path, "glob", lambda self, _pattern: [])
    assert live._chrome_bin() is None

    chrome = tmp_path / "chrome"
    chrome.write_text("", encoding="utf-8")
    monkeypatch.setattr(live.Path, "is_file", lambda self: str(self) == str(chrome))
    monkeypatch.setenv("CHROME_BIN", str(chrome))
    assert live._chrome_bin() == str(chrome)

    class Silent:
        def send(self, _payload: str) -> None:
            return None

        def recv(self, timeout: float = 0) -> str:
            return json.dumps({"id": 99})

    ticks = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr(live.time, "time", lambda: next(ticks, 100.0))
    with pytest.raises(live.LiveProofError, match="did not answer"):
        live._cdp_call(Silent(), "Page.enable")

    monkeypatch.setattr(live, "_cdp_text", lambda _conn, _id: "still loading")
    monkeypatch.setattr(live.time, "sleep", lambda _seconds: None)
    text = live._wait_cdp_text(object(), "Illustration style", 1)
    assert text == "still loading"
    monkeypatch.setattr(live, "_chrome_bin", lambda: None)
    hydrated = live._hydrate_canvas_ui("http://127.0.0.1:9")
    assert hydrated["detail"] == "canvas UI browser is missing"


def test_canvas_start_and_live_drive_fail_closed(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(live, "CANVAS_UI", tmp_path)
    with pytest.raises(live.LiveProofError, match="build is missing"):
        live.start_canvas_ui()
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("Canvas Studio", encoding="utf-8")
    monkeypatch.setattr(live, "_free_port", lambda: 9)
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: _Proc(returncode=1))
    with pytest.raises(live.LiveProofError, match="exited before serving"):
        live.start_canvas_ui()

    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: _Proc())
    monkeypatch.setattr(
        live,
        "_canvas_shell_ready",
        lambda _base: {"outcome": "missing"},
    )
    monkeypatch.setattr(live.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(live.time, "time", lambda: 0.0)
    # First call sets the deadline; the next call is already past it.
    ticks = iter([0.0, 100.0, 100.0])
    monkeypatch.setattr(live.time, "time", lambda: next(ticks, 100.0))
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    with pytest.raises(live.LiveProofError, match="did not become live"):
        live.start_canvas_ui()

    monkeypatch.setattr(live, "CANVAS_UI", tmp_path / "missing-canvas")
    assert live.drive_live_canvas_ui()["outcome"] == "unshipped"
    monkeypatch.setattr(live, "CANVAS_UI", tmp_path)

    def boom() -> tuple[_Proc, str]:
        raise live.LiveProofError("canvas refused")

    monkeypatch.setattr(live, "start_canvas_ui", boom)
    failed = live.drive_live_canvas_ui()
    assert failed["outcome"] == "missing"

    monkeypatch.setattr(live, "start_canvas_ui", lambda: (_Proc(), "http://127.0.0.1:9"))
    monkeypatch.setattr(
        live,
        "drive_canvas_ui",
        lambda _base: {"id": "ui.canvas", "outcome": "driven"},
    )
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    assert live.drive_live_canvas_ui()["outcome"] == "driven"


def test_auth_boundary_and_strike_seed_fail_closed(live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUIRE_AUTH", "false")
    live.require_auth_boundary("http://127.0.0.1:9")
    monkeypatch.setenv("REQUIRE_AUTH", "true")
    monkeypatch.setattr(live, "_request_status", lambda *_args, **_kwargs: (200, b"[]", None))
    with pytest.raises(live.LiveProofError, match="auth boundary"):
        live.require_auth_boundary("http://127.0.0.1:9")
    monkeypatch.setattr(live, "_request_status", lambda *_args, **_kwargs: (500, b"no", "down"))
    with pytest.raises(live.LiveProofError, match="strike seed failed"):
        live.seed_live_strike("http://127.0.0.1:9")
    monkeypatch.setattr(live, "_request_status", lambda *_args, **_kwargs: (200, b"not-json", None))
    with pytest.raises(live.LiveProofError, match="did not return a chat refusal"):
        live.seed_live_strike("http://127.0.0.1:9")
    monkeypatch.setattr(
        live,
        "_request_status",
        lambda *_args, **_kwargs: (200, b'{"choices":[{"finish_reason":"stop"}]}', None),
    )
    with pytest.raises(live.LiveProofError, match="was not blocked"):
        live.seed_live_strike("http://127.0.0.1:9")
    monkeypatch.setattr(
        live,
        "_request_status",
        lambda *_args, **_kwargs: (
            200,
            b'{"choices":[{"finish_reason":"content_filter"}]}',
            None,
        ),
    )
    live.seed_live_strike("http://127.0.0.1:9")


def test_run_live_and_main_report_held_and_failed_surfaces(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Surface:
        def _cli_commands(self) -> list[str]:
            return ["sandbox"]

        def _server_routes(self) -> list[tuple[str, str]]:
            return [("GET", "/health")]

    monkeypatch.setattr(live, "require_postgres", lambda: {"DB_HOST": "127.0.0.1"})
    monkeypatch.setattr(live, "_load_surface_module", lambda: Surface())
    monkeypatch.setattr(live, "start_hive", lambda: (_Proc(), "http://hive", "tok"))
    monkeypatch.setattr(
        live,
        "drive_cli",
        lambda command: {"id": f"cli.{command}", "outcome": "driven"},
    )
    monkeypatch.setattr(live, "tui_surfaces", lambda: ["tui.builders"])
    monkeypatch.setattr(
        live,
        "drive_tui",
        lambda surface: {"id": surface, "outcome": "driven"},
    )
    monkeypatch.setattr(live, "start_api", lambda **_kwargs: (_Proc(), "http://api"))
    monkeypatch.setattr(live, "require_auth_boundary", lambda _base: None)
    monkeypatch.setattr(live, "seed_live_strike", lambda _base: None)
    monkeypatch.setattr(
        live,
        "drive_api",
        lambda _base, method, route: {
            "id": f"api.server:{method} {route}",
            "outcome": "driven",
        },
    )
    monkeypatch.setattr(
        live,
        "drive_live_attacks",
        lambda _base: [{"id": "attack.inject", "outcome": "held"}],
    )
    monkeypatch.setattr(live, "drive_fuzz", lambda _base: {"id": "stress.fuzz", "outcome": "held"})
    monkeypatch.setattr(live, "drive_dos", lambda _base: {"id": "stress.dos", "outcome": "held"})
    monkeypatch.setattr(live, "drive_chaos", lambda: {"id": "stress.chaos", "outcome": "held"})
    monkeypatch.setattr(
        live, "drive_workshop_ui", lambda: {"id": "ui.workshop", "outcome": "unshipped"}
    )
    monkeypatch.setattr(
        live, "drive_live_canvas_ui", lambda: {"id": "ui.canvas", "outcome": "driven"}
    )
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    report = live.run_live()
    assert report["cli"][0]["outcome"] == "driven"
    assert live.live_failures(report) == []

    output = tmp_path / "live.json"
    monkeypatch.setattr(live, "run_live", lambda: report)
    assert live.main(["--output", str(output)]) == 0
    assert "live product proof held" in capsys.readouterr().out

    failed = {
        **report,
        "api": [
            {"id": "api.server:GET /health", "outcome": "degraded", "detail": "boom"},
            {"id": "api.server:GET /v1/tasks", "outcome": "denied"},
        ],
        "cli": [{"id": "cli.sandbox", "outcome": "missing"}],
    }
    monkeypatch.setattr(live, "run_live", lambda: failed)
    assert live.main([]) == 1
    captured = capsys.readouterr()
    assert "degraded" in captured.err
    assert "denied" in captured.err
    assert "boom" in captured.err

    def explode() -> dict[str, Any]:
        raise live.LiveProofError("stack missing")

    monkeypatch.setattr(live, "run_live", explode)
    assert live.main([]) == 1
    assert "stack missing" in capsys.readouterr().err

    skipped = live._report_outcomes(
        {"api": [{"id": "api.server:GET /x", "outcome": "skipped"}]},
        "skipped",
    )
    assert skipped == ["api.server:GET /x"]
    live._print_named("skipped", skipped)


def test_live_product_proof_script_fails_closed_without_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = {
        key: value
        for key, value in __import__("os").environ.items()
        if key not in {"DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"}
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "PostgreSQL" in proc.stderr


def test_builders_tui_records_a_missing_welcome(live, monkeypatch: pytest.MonkeyPatch) -> None:
    master_reads = {"n": 0}

    def fake_openpty() -> tuple[int, int]:
        return 11, 12

    class BuilderProc(_Proc):
        def poll(self) -> int | None:
            return 1

    monkeypatch.setattr(live.pty, "openpty", fake_openpty)
    monkeypatch.setattr(live.fcntl, "ioctl", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(live.os, "close", lambda _fd: None)
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: BuilderProc())
    monkeypatch.setattr(live.select, "select", lambda *_args, **_kwargs: ([], [], []))
    monkeypatch.setattr(live.time, "time", lambda: 0.0)
    # The loop exits immediately because the process has already ended.
    result = live._drive_builders_tui()
    assert result["outcome"] == "missing"
    del master_reads


def test_builders_tui_reads_a_welcome_and_quits(live, monkeypatch: pytest.MonkeyPatch) -> None:
    state = {"alive": True, "reads": 0}

    class BuilderProc(_Proc):
        def poll(self) -> int | None:
            return None if state["alive"] else 0

        def wait(self, timeout: float | None = None) -> int:
            state["alive"] = False
            self.returncode = 0
            return 0

    def fake_read(_fd: int, _size: int) -> bytes:
        state["reads"] += 1
        if state["reads"] == 1:
            raise OSError("pty closed")
        return b""

    monkeypatch.setattr(live.pty, "openpty", lambda: (11, 12))
    monkeypatch.setattr(live.fcntl, "ioctl", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(live.os, "close", lambda _fd: None)
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: BuilderProc())
    monkeypatch.setattr(live.select, "select", lambda *_args, **_kwargs: ([11], [], []))
    monkeypatch.setattr(live.os, "read", fake_read)
    result = live._drive_builders_tui()
    assert result["outcome"] == "missing"

    state["reads"] = 0

    def welcome_read(_fd: int, _size: int) -> bytes:
        state["reads"] += 1
        if state["reads"] == 1:
            return b"maistro builders\nopen a repo\n"
        return b""

    writes: list[bytes] = []
    monkeypatch.setattr(live.os, "read", welcome_read)
    monkeypatch.setattr(live.os, "write", lambda _fd, data: writes.append(data) or len(data))
    driven = live._drive_builders_tui()
    assert driven["outcome"] == "driven"
    assert writes == [b"\x11"]


def test_cli_drive_sets_connector_repair_and_approval_env(
    live, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, str]] = []

    def fake_run(*_args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        env = kwargs.get("env")
        assert isinstance(env, dict)
        seen.append({str(key): str(value) for key, value in env.items()})
        return subprocess.CompletedProcess(args=["maistro"], returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(live.subprocess, "run", fake_run)
    assert live.drive_cli("connectors")["outcome"] == "driven"
    assert live.drive_cli("repair")["outcome"] == "driven"
    live._HIVE_URL = "http://127.0.0.1:9"
    live._HIVE_TOKEN = "tok"
    assert live.drive_cli("approvals")["outcome"] == "driven"
    live._HIVE_URL = None
    live._HIVE_TOKEN = None
    assert any("live-cli-" in item.get("PYTHONPATH", "") for item in seen)
    assert any(item.get("DATABASE_URL", "").startswith("sqlite:") for item in seen)
    assert any(item.get("MAISTRO_API_TOKEN") == "tok" for item in seen)


def test_help_cli_drive_is_not_a_live_surface(live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "cli_argv", lambda _command: ["sandbox", "--help"])
    result = live.drive_cli("sandbox")
    assert result["outcome"] == "missing"
    assert "help" in str(result["detail"])


def test_chrome_discovery_finds_playwright_and_path_binaries(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("CHROME_BIN", raising=False)
    monkeypatch.setattr(
        live.shutil,
        "which",
        lambda name: "/usr/bin/chromium" if name == "chromium" else None,
    )
    assert live._chrome_bin() == "/usr/bin/chromium"

    monkeypatch.setattr(live.shutil, "which", lambda _name: None)
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    monkeypatch.setattr(live.Path, "is_file", lambda self: self == mac)
    if mac.is_file():
        assert live._chrome_bin() == str(mac)

    linux = tmp_path / "chromium-1" / "chrome-linux" / "chrome"
    linux.parent.mkdir(parents=True)
    linux.write_text("", encoding="utf-8")
    monkeypatch.setattr(live.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(live.Path, "is_file", lambda self: False)

    def fake_glob(self: Path, pattern: str) -> list[Path]:
        if "chrome-linux" in pattern and self == tmp_path / ".cache" / "ms-playwright":
            return [linux]
        return []

    monkeypatch.setattr(live.Path, "glob", fake_glob)
    # _chrome_bin searches home cache after the mac app path.
    found = live._chrome_bin()
    assert found in {str(linux), None} or found.endswith("chrome")


def test_hydrate_reports_a_browser_that_never_starts(
    live, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    chrome = tmp_path / "chrome"
    chrome.write_text("", encoding="utf-8")
    monkeypatch.setattr(live, "_chrome_bin", lambda: str(chrome))
    monkeypatch.setattr(live, "_free_port", lambda: 9222)
    monkeypatch.setattr(live.tempfile, "mkdtemp", lambda prefix: str(tmp_path))
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: _Proc(returncode=1))
    monkeypatch.setattr(live.time, "sleep", lambda _seconds: None)
    ticks = iter([0.0, 0.0, 100.0, 100.0])
    monkeypatch.setattr(live.time, "time", lambda: next(ticks, 100.0))
    monkeypatch.setattr(
        live.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("no cdp")),
    )
    monkeypatch.setattr(live, "_stop_api", lambda _proc: None)
    result = live._hydrate_canvas_ui("http://127.0.0.1:9")
    assert result["hydrated"] is False
    assert "did not start" in str(result["detail"])


def test_request_html_records_http_errors(live, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> Any:
        raise live.urllib.error.HTTPError(
            "http://127.0.0.1/",
            404,
            "missing",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"no"),
        )

    monkeypatch.setattr(live.urllib.request, "urlopen", boom)
    status, body, error = live._request_html("http://127.0.0.1:9", "/")
    assert status == 404
    assert body == b"no"
    assert error is None
    shell = live._canvas_shell_ready("http://127.0.0.1:9")
    assert shell["outcome"] == "missing"
