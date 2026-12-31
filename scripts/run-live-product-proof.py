#!/usr/bin/env python3
"""Drive shipped CLI and API surfaces against a live process.

The product-surface ledger proves a test invokes each surface. This script
starts the shipped API, invokes each CLI command, and records whether the
live process answered. A 404 is a missing surface. A 4xx other than 404 is
still a driven route. A 5xx is degraded, not hidden. Workshop UI stays
unshipped until that package exists.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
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
    for group in ("cli", "api"):
        for item in report.get(group, []):
            if item.get("outcome") == "missing":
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
        sock.bind(("127.0.0.1", 0))  # DevSkim: ignore DS162092 until 2027-12-31 -- CI loopback bind for the live proof process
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
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.3)
    raise LiveProofError("API process did not become live")


def start_api() -> tuple[subprocess.Popen[str], str]:
    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = _pythonpath()
    env.setdefault("REQUIRE_AUTH", "false")
    env.setdefault("ROUTER_API_KEY", "live-proof-not-a-real-key")
    env.setdefault("MAISTRO_DRY_RUN", "1")
    env.setdefault("ALLOW_UNSAFE_RESOURCE_OVERRIDES", "true")
    env.setdefault("RATE_LIMIT_PER_MINUTE", "6000")
    env.setdefault("RATE_LIMIT_BURST", "1000")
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


def _request_status(base: str, method: str, path: str) -> tuple[int | None, bytes, str | None]:
    data = b"{}" if method in {"POST", "PUT", "PATCH", "DELETE"} else None
    request = urllib.request.Request(
        f"{base}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status), response.read(), None
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), None
    except (urllib.error.URLError, TimeoutError) as exc:
        return None, b"", str(exc)


def drive_api(base: str, method: str, route: str) -> dict[str, Any]:
    if method == "WEBSOCKET":
        return {
            "id": f"api.server:{method} {route}",
            "outcome": "skipped",
            "detail": "websocket live drive is not in this slice",
        }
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


def run_live() -> dict[str, Any]:
    surface = _load_surface_module()
    cli = [drive_cli(command) for command in surface._cli_commands()]
    proc, base = start_api()
    try:
        api = [drive_api(base, method, route) for method, route in surface._server_routes()]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
    ui = [
        {
            "id": "ui.workshop",
            "outcome": "unshipped"
            if not (REPO_ROOT / "packages" / "maistro-workshop").is_dir()
            else "unproven",
        }
    ]
    return {"schema": 1, "cli": cli, "api": api, "ui": ui}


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
        f"{len(report['api'])} API, {len(degraded)} degraded, {len(skipped)} skipped"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
