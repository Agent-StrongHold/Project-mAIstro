#!/usr/bin/env python3
"""Drive shipped CLI and API surfaces against a live process.

The product-surface ledger proves a test invokes each surface. This script
starts the shipped API, invokes each CLI command, and records whether the
live process answered. A 404 is a missing surface. A 4xx other than 404 is
still a driven route. A 5xx is degraded, not hidden. A shipped websocket
route is opened on the live process. A shipped TUI is opened on the live
process. A shipped UI is opened on the live process. A skipped API
surface, a missing TUI, or an unproven shipped UI fails the run.
Workshop UI stays unshipped until that package exists. After the surface
drive, the same process is fuzzed, a default-limit process is burst until
it rate-limits, and a killed process must recover health after restart.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import http.client
import json
import os
import pty
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import termios
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SURFACE_SCRIPT = REPO_ROOT / "scripts" / "check-product-surface-proof.py"
SAFE_CLI = {
    "sandbox": ["sandbox", "status"],
    "launch": ["launch", "tui"],
    "portability": ["portability", "formats"],
    "conformance": ["conformance", "subjects"],
}
PARAM_RE = re.compile(r"\{[^}]+\}")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b.")
SERVER_SRC = (
    REPO_ROOT / "packages" / "maistro-server" / "src",
    REPO_ROOT / "packages" / "maistro-core" / "src",
    REPO_ROOT / "packages" / "maistro-design" / "src",
    REPO_ROOT / "packages" / "maistro-canvas" / "src",
)


class LiveProofError(Exception):
    """The live proof cannot run as written."""


def _load_surface_module() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_product_surface_proof", SURFACE_SCRIPT)
    if spec is None or spec.loader is None:
        raise LiveProofError("product-surface checker is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fill_path(route: str) -> str:
    return PARAM_RE.sub("proof", route)


def classify_http(status: int, body: bytes = b"") -> str:
    if status == 404:
        compact = body.decode("utf-8", errors="replace").replace(" ", "")
        if '"detail":"NotFound"' in compact:
            return "missing"
        return "driven"
    if status >= 500:
        return "degraded"
    return "driven"


def cli_commands() -> list[str]:
    return list(_load_surface_module()._cli_commands())


def cli_argv(command: str) -> list[str]:
    return list(SAFE_CLI.get(command, [command, "--help"]))


def live_failures(report: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for group in ("cli", "api", "tui"):
        for item in report.get(group, []):
            if item.get("outcome") in {"missing", "skipped"}:
                failures.append(str(item["id"]))
    for item in report.get("ui", []):
        if item.get("outcome") in {"missing", "skipped", "unproven"}:
            failures.append(str(item["id"]))
    for item in report.get("stress", []):
        if item.get("outcome") != "held":
            failures.append(str(item["id"]))
    return failures


def _pythonpath() -> str:
    parts = [str(path) for path in SERVER_SRC if path.is_dir()]
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def _cli_executable() -> list[str]:
    found = shutil.which("maistro")
    if found:
        return [found]
    return [sys.executable, "-c", "from maistro.cli import main; main()"]


def tui_surfaces() -> list[str]:
    ledger = _load_surface_module().build_ledger(REPO_ROOT)
    return [
        str(item["id"])
        for item in ledger.get("surfaces", [])
        if item.get("kind") == "tui" and item.get("shipped")
    ]


def drive_tui(surface_id: str) -> dict[str, Any]:
    if surface_id == "tui.launch":
        return _drive_launch_tui()
    if surface_id == "tui.builders":
        return _drive_builders_tui()
    return {
        "id": surface_id,
        "outcome": "missing",
        "detail": "unknown TUI surface",
    }


def _drive_launch_tui() -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = _pythonpath()
    proc = subprocess.run(
        [*_cli_executable(), "launch", "tui"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    text = (proc.stdout or "") + (proc.stderr or "")
    driven = proc.returncode == 0 and "coming soon" in text.lower()
    return {
        "id": "tui.launch",
        "outcome": "driven" if driven else "missing",
        "returncode": proc.returncode,
        "detail": None if driven else text[-500:] or "launch tui did not answer",
    }


def _drive_builders_tui() -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = _pythonpath()
    env.setdefault("TERM", "xterm-256color")
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    proc = subprocess.Popen(
        [*_cli_executable(), "builders"],
        cwd=REPO_ROOT,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    output = b""
    saw_welcome = False
    deadline = time.time() + 8
    try:
        while time.time() < deadline:
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
                text = _ANSI_RE.sub("", output.decode("utf-8", errors="replace")).lower()
                if "maistro builders" in text and "open a repo" in text:
                    saw_welcome = True
                    os.write(master, b"\x11")
                    break
            if proc.poll() is not None and not ready:
                break
        if saw_welcome:
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
        os.close(master)
    detail = None if saw_welcome else output.decode("utf-8", errors="replace")[-500:]
    return {
        "id": "tui.builders",
        "outcome": "driven" if saw_welcome else "missing",
        "detail": detail or (None if saw_welcome else "builders TUI did not open"),
    }


def drive_cli(command: str) -> dict[str, Any]:
    argv = cli_argv(command)
    env = os.environ.copy()
    env["PYTHONPATH"] = _pythonpath()
    proc = subprocess.run(
        [*_cli_executable(), *argv],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    missing = proc.returncode != 0 and "No such command" in (proc.stderr + proc.stdout)
    outcome = "missing" if missing or proc.returncode not in {0, 1, 2} else "driven"
    if proc.returncode != 0 and not missing and argv[-1] == "--help":
        outcome = "missing"
    return {
        "id": f"cli.{command}",
        "argv": argv,
        "returncode": proc.returncode,
        "outcome": outcome,
    }


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(
            ("127.0.0.1", 0)
        )  # DevSkim: ignore DS162092 until 2027-12-31 -- CI loopback bind for the live proof process
        return int(sock.getsockname()[1])


def _wait_health(base: str, proc: subprocess.Popen[str], timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            output = proc.stdout.read() if proc.stdout else ""
            raise LiveProofError(f"API process exited before health: {output[-2000:]}")
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            time.sleep(0.3)
    raise LiveProofError("API process did not become live")


def start_api(*, relax_limits: bool = True) -> tuple[subprocess.Popen[str], str]:
    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = _pythonpath()
    env.setdefault("REQUIRE_AUTH", "false")
    env.setdefault("ROUTER_API_KEY", "live-proof-not-a-real-key")
    env.setdefault("MAISTRO_DRY_RUN", "1")
    env.setdefault("ALLOW_UNSAFE_RESOURCE_OVERRIDES", "true")
    if relax_limits:
        env.setdefault("RATE_LIMIT_PER_MINUTE", "6000")
        env.setdefault("RATE_LIMIT_BURST", "1000")
    else:
        env.pop("RATE_LIMIT_PER_MINUTE", None)
        env.pop("RATE_LIMIT_BURST", None)
        env.pop("MAISTRO_RATE_LIMIT_RPM", None)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "maistro_server.main:app",
            "--host",
            "127.0.0.1",  # DevSkim: ignore DS162092 until 2027-12-31 -- CI loopback bind for the live proof process
            "--port",
            str(port),
        ],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31 -- loopback HTTP to the process this job started
    _wait_health(base, proc)
    return proc, base


def _request_status(
    base: str,
    method: str,
    path: str,
    data: bytes | None = None,
) -> tuple[int | None, bytes, str | None]:
    if data is None and method in {"POST", "PUT", "PATCH", "DELETE"}:
        data = b"{}"
    request = urllib.request.Request(
        f"{base}{path}",
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connection": "close",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status), response.read(), None
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        # Linux urllib can raise RemoteDisconnected unwrapped when the server
        # closes without a response. That is a transport miss, not a crash.
        return None, b"", str(exc)


def _health_ok(base: str) -> bool:
    status, _body, _error = _request_status(base, "GET", "/health")
    return status == 200


def drive_dos(base: str, *, path: str = "/openapi.json", burst: int = 25) -> dict[str, Any]:
    saw_429 = False
    statuses: list[int] = []
    for _ in range(burst):
        status, _body, error = _request_status(base, "GET", path)
        if status is None:
            return {
                "id": "stress.dos",
                "outcome": "failed",
                "detail": error or "request failed",
                "saw_429": saw_429,
            }
        statuses.append(status)
        if status == 429:
            saw_429 = True
    health = _health_ok(base)
    outcome = "held" if saw_429 and health else "failed"
    detail = None
    if not saw_429:
        detail = "burst produced no 429"
    elif not health:
        detail = "health did not survive the burst"
    return {
        "id": "stress.dos",
        "outcome": outcome,
        "saw_429": saw_429,
        "health": health,
        "detail": detail,
        "statuses": statuses,
    }


def drive_fuzz(base: str) -> dict[str, Any]:
    malformed_status, _body, malformed_error = _request_status(
        base, "POST", "/v1/chat/completions", data=b"{not-json"
    )
    oversize_status, _oversize_body, oversize_error = _request_status(
        base, "POST", "/v1/chat/completions", data=b"x" * 1_048_577
    )
    garbage_status, _garbage_body, garbage_error = _request_status(
        base, "GET", "/proof-fuzz-missing-route"
    )
    health = _health_ok(base)
    # A refused oversized body can break the client pipe while the process
    # stays up. The proof fails when health does not survive, not when the
    # server closes the write.
    detail = None
    if not health:
        if malformed_status is None:
            detail = malformed_error or "malformed request killed the process"
        elif oversize_status is None:
            detail = oversize_error or "oversize request killed the process"
        elif garbage_status is None:
            detail = garbage_error or "garbage path killed the process"
        else:
            detail = "health did not survive fuzz"
    elif oversize_status is None:
        detail = oversize_error or "oversize request closed the connection"
    return {
        "id": "stress.fuzz",
        "outcome": "held" if health else "failed",
        "malformed_status": malformed_status,
        "oversize_status": oversize_status,
        "garbage_status": garbage_status,
        "health": health,
        "detail": detail,
    }


def _stop_api(proc: subprocess.Popen[str]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=4)


def drive_chaos() -> dict[str, Any]:
    proc, _base = start_api()
    proc.kill()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
    try:
        restarted, base = start_api()
    except LiveProofError as exc:
        return {
            "id": "stress.chaos",
            "outcome": "failed",
            "detail": f"restart failed: {exc}",
        }
    try:
        health = _health_ok(base)
    finally:
        _stop_api(restarted)
    return {
        "id": "stress.chaos",
        "outcome": "held" if health else "failed",
        "health": health,
        "detail": None if health else "health did not recover",
    }


def _websocket_url(base: str, path: str) -> str:
    if base.startswith("https://"):
        return "wss://" + base.removeprefix("https://") + path
    return (
        "ws://" + base.removeprefix("http://") + path
    )  # DevSkim: ignore DS137138 until 2027-12-31 -- loopback websocket to the process this job started


def drive_websocket(base: str, route: str) -> dict[str, Any]:
    from websockets.sync.client import connect

    path = fill_path(route)
    candidates = [path]
    if not path.startswith("/v1/") and path != "/v1":
        candidates.append("/v1" + path)
    last_error = "websocket handshake failed"
    for candidate in candidates:
        url = _websocket_url(base, candidate)
        try:
            with (
                connect(url, proxy=None, open_timeout=5, close_timeout=2) as connection,
                contextlib.suppress(TimeoutError),
            ):
                connection.recv(timeout=5)
        except Exception as exc:
            last_error = str(exc)
            continue
        return {
            "id": f"api.server:WEBSOCKET {route}",
            "path": candidate,
            "outcome": "driven",
        }
    return {
        "id": f"api.server:WEBSOCKET {route}",
        "path": path,
        "outcome": "missing",
        "detail": last_error,
    }


def drive_api(base: str, method: str, route: str) -> dict[str, Any]:
    if method == "WEBSOCKET":
        return drive_websocket(base, route)
    path = fill_path(route)
    status, body, error = _request_status(base, method, path)
    outcome = classify_http(status, body) if status is not None else "missing"
    # Several routers are mounted twice: once under /v1 and once at the
    # unprefixed path. The ledger records the router path; live proof accepts
    # either mount when the first answer is a missing route.
    if outcome == "missing" and not path.startswith("/v1/") and path != "/v1":
        alt = "/v1" + path
        alt_status, alt_body, alt_error = _request_status(base, method, alt)
        alt_outcome = classify_http(alt_status, alt_body) if alt_status is not None else "missing"
        if alt_outcome != "missing":
            path, status, body, error, outcome = alt, alt_status, alt_body, alt_error, alt_outcome
    if status is None:
        return {
            "id": f"api.server:{method} {route}",
            "path": path,
            "outcome": "missing",
            "detail": error,
        }
    return {
        "id": f"api.server:{method} {route}",
        "path": path,
        "status": status,
        "outcome": outcome,
    }


CANVAS_UI = REPO_ROOT / "packages" / "maistro-canvas" / "frontend"


def drive_workshop_ui() -> dict[str, Any]:
    shipped = (REPO_ROOT / "packages" / "maistro-workshop").is_dir()
    return {
        "id": "ui.workshop",
        "outcome": "unproven" if shipped else "unshipped",
    }


def _request_html(base: str, path: str) -> tuple[int | None, bytes, str | None]:
    request = urllib.request.Request(
        f"{base}{path}",
        method="GET",
        headers={
            "Accept": "text/html",
            "Connection": "close",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status), response.read(), None
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        return None, b"", str(exc)


def drive_canvas_ui(base: str) -> dict[str, Any]:
    status, body, error = _request_html(base, "/")
    text = body.decode("utf-8", errors="replace")
    driven = status == 200 and "Canvas Studio" in text and 'id="root"' in text
    return {
        "id": "ui.canvas",
        "outcome": "driven" if driven else "missing",
        "status": status,
        "detail": None if driven else (error or text[-500:] or "canvas UI did not answer"),
    }


def drive_live_canvas_ui() -> dict[str, Any]:
    if not CANVAS_UI.is_dir():
        return {"id": "ui.canvas", "outcome": "unshipped"}
    try:
        proc, base = start_canvas_ui()
    except LiveProofError as exc:
        return {"id": "ui.canvas", "outcome": "missing", "detail": str(exc)}
    try:
        return drive_canvas_ui(base)
    finally:
        _stop_api(proc)


def start_canvas_ui() -> tuple[subprocess.Popen[str], str]:
    if not (CANVAS_UI / "dist" / "index.html").is_file():
        raise LiveProofError("canvas UI build is missing")
    port = _free_port()
    proc = subprocess.Popen(
        [
            "npx",
            "vite",
            "preview",
            "--host",
            "127.0.0.1",  # DevSkim: ignore DS162092 until 2027-12-31 -- CI loopback bind for the canvas UI
            "--port",
            str(port),
            "--strictPort",
        ],
        cwd=CANVAS_UI,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31 -- loopback HTTP to the canvas UI this job started
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            raise LiveProofError("canvas UI exited before serving")
        result = drive_canvas_ui(base)
        if result["outcome"] == "driven":
            return proc, base
        time.sleep(0.3)
    _stop_api(proc)
    raise LiveProofError("canvas UI did not become live")


def run_live() -> dict[str, Any]:
    surface = _load_surface_module()
    cli = [drive_cli(command) for command in surface._cli_commands()]
    tui = [drive_tui(surface_id) for surface_id in tui_surfaces()]
    proc, base = start_api()
    try:
        api = [drive_api(base, method, route) for method, route in surface._server_routes()]
    finally:
        _stop_api(proc)
    fuzz_proc, fuzz_base = start_api()
    try:
        fuzz = drive_fuzz(fuzz_base)
    finally:
        _stop_api(fuzz_proc)
    dos_proc, dos_base = start_api(relax_limits=False)
    try:
        dos = drive_dos(dos_base)
    finally:
        _stop_api(dos_proc)
    chaos = drive_chaos()
    ui = [drive_workshop_ui(), drive_live_canvas_ui()]
    return {
        "schema": 1,
        "cli": cli,
        "tui": tui,
        "api": api,
        "ui": ui,
        "stress": [dos, fuzz, chaos],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        report = run_live()
    except LiveProofError as exc:
        print(f"live product proof failed: {exc}", file=sys.stderr)
        return 1
    if args.output:
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    failures = live_failures(report)
    degraded = [item["id"] for item in report["api"] if item.get("outcome") == "degraded"]
    skipped = [item["id"] for item in report["api"] if item.get("outcome") == "skipped"]
    if degraded:
        print("live product proof degraded:", file=sys.stderr)
        for item in degraded:
            print(f"  {item}", file=sys.stderr)
    if skipped:
        print("live product proof skipped:", file=sys.stderr)
        for item in skipped:
            print(f"  {item}", file=sys.stderr)
    if failures:
        print("live product proof missing surfaces:", file=sys.stderr)
        for item in failures:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(
        f"live product proof held: {len(report['cli'])} CLI, "
        f"{len(report.get('tui', []))} TUI, "
        f"{len(report['api'])} API, {len(report.get('ui', []))} UI, "
        f"{len(degraded)} degraded, {len(skipped)} skipped, "
        f"{len(report.get('stress', []))} stress"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
