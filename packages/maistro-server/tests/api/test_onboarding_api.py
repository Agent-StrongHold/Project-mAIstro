"""Project onboarding create, scan, deploy, events, and webhook (H-49)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import onboarding
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


class FakeScanner:
    """Scanner stub that returns one recorded result."""

    def __init__(
        self, result: dict[str, Any] | None = None, error: Exception | None = None
    ) -> None:
        self.result = result or {
            "status": "passed",
            "findings": [],
            "summary": {"total": 0, "blocking": False},
        }
        self.error = error
        self.calls: list[tuple[str, str]] = []

    async def scan(self, repo_url: str, branch: str) -> dict[str, Any]:
        self.calls.append((repo_url, branch))
        if self.error is not None:
            raise self.error
        return dict(self.result)


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(onboarding.router, prefix="/v1")
    scanner = FakeScanner()
    onboarding.configure_onboarding_door(path=tmp_path / "onboarding.json", scanner=scanner)

    def login(user: str, *, admin: bool = True) -> None:
        roles = frozenset({"admin"} if admin else {"user"})
        app.dependency_overrides[verify_api_key] = lambda: Principal(user_id=user, roles=roles)

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.scanner = scanner  # type: ignore[attr-defined]
        login("alice")
        yield http
    onboarding.configure_onboarding_door(path=None)


async def _create(api: httpx.AsyncClient, name: str = "demo") -> dict[str, Any]:
    response = await api.post(
        "/v1/projects",
        json={"repo_url": "https://github.com/org/demo.git", "name": name},
    )
    assert response.status_code == 201
    return response.json()


async def test_create_and_list_are_scoped_to_the_caller(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    listed = await api.get("/v1/projects")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [created["id"]]
    api.login("bob")  # type: ignore[attr-defined]
    foreign = await api.get(f"/v1/projects/{created['id']}")
    assert foreign.status_code == 404
    assert (await api.get("/v1/projects")).json() == []


async def test_invalid_repo_url_is_refused(api: httpx.AsyncClient) -> None:
    response = await api.post("/v1/projects", json={"repo_url": "file:///etc/passwd"})
    assert response.status_code == 422


async def test_scan_records_the_scanner_result(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    scanned = await api.post(f"/v1/projects/{created['id']}/scan")
    assert scanned.status_code == 200
    assert scanned.json()["status"] == "passed"
    latest = await api.get(f"/v1/projects/{created['id']}/scan")
    assert latest.json()["status"] == "passed"
    events = await api.get(f"/v1/projects/{created['id']}/events")
    assert any(row["event"] == "scan_complete" for row in events.json())


async def test_scan_failure_is_not_reported_as_passed(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    api.scanner.error = RuntimeError("clone failed")  # type: ignore[attr-defined]
    scanned = await api.post(f"/v1/projects/{created['id']}/scan")
    assert scanned.status_code == 200
    assert scanned.json()["status"] == "error"
    assert scanned.json()["error"] == "repository scan failed"
    assert "clone failed" not in scanned.text
    project = await api.get(f"/v1/projects/{created['id']}")
    assert project.json()["status"] == "scan_failed"


async def test_deploy_without_a_builder_is_unavailable(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    await api.post(f"/v1/projects/{created['id']}/scan")
    deployed = await api.post(f"/v1/projects/{created['id']}/deploy", json={})
    assert deployed.status_code == 503
    project = await api.get(f"/v1/projects/{created['id']}")
    assert project.json()["status"] != "building"


async def test_blocking_scan_refuses_deploy_unless_forced(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    api.scanner.result = {  # type: ignore[attr-defined]
        "status": "passed",
        "findings": [{"severity": "high"}],
        "summary": {"total": 1, "blocking": True},
    }
    await api.post(f"/v1/projects/{created['id']}/scan")
    refused = await api.post(f"/v1/projects/{created['id']}/deploy", json={})
    assert refused.status_code == 400
    forced = await api.post(f"/v1/projects/{created['id']}/deploy", json={"force": True})
    assert forced.status_code == 503


async def test_webhook_requires_a_configured_token(api: httpx.AsyncClient) -> None:
    missing = await api.post(
        "/v1/projects/webhooks/external-build",
        json={"id": "job-1", "state": "COMPLETED"},
    )
    assert missing.status_code == 503
    onboarding.configure_onboarding_door(
        path=onboarding._STATE_PATH,
        scanner=api.scanner,  # type: ignore[attr-defined]
        callback_token="secret-token",
    )
    denied = await api.post(
        "/v1/projects/webhooks/external-build",
        headers={"Authorization": "Bearer wrong"},
        json={"id": "job-1", "state": "COMPLETED"},
    )
    assert denied.status_code == 401


async def test_unconfigured_store_is_unavailable(api: httpx.AsyncClient) -> None:
    onboarding.configure_onboarding_door(path=None)
    response = await api.get("/v1/projects")
    assert response.status_code == 503


async def test_writes_require_admin(api: httpx.AsyncClient) -> None:
    api.login("alice", admin=False)  # type: ignore[attr-defined]
    response = await api.post(
        "/v1/projects",
        json={"repo_url": "https://github.com/org/demo.git"},
    )
    assert response.status_code == 403


async def test_loopback_repo_is_refused_before_scan(api: httpx.AsyncClient) -> None:
    created = await api.post(
        "/v1/projects",
        json={"repo_url": "https://127.0.0.1/org/demo.git"},
    )
    assert created.status_code == 201
    scanned = await api.post(f"/v1/projects/{created.json()['id']}/scan")
    assert scanned.status_code == 422
    assert api.scanner.calls == []  # type: ignore[attr-defined]


async def test_delete_and_missing_scan(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    missing = await api.get(f"/v1/projects/{created['id']}/scan")
    assert missing.status_code == 404
    deleted = await api.delete(f"/v1/projects/{created['id']}")
    assert deleted.status_code == 204
    gone = await api.get(f"/v1/projects/{created['id']}")
    assert gone.status_code == 404


async def test_webhook_updates_a_matching_build(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    onboarding._STATE["projects"][created["id"]]["build_job_id"] = "job-9"
    onboarding.configure_onboarding_door(
        path=onboarding._STATE_PATH,
        scanner=api.scanner,  # type: ignore[attr-defined]
        callback_token="secret-token",
    )
    # Reload drops the in-memory job id unless it was persisted. Seed through the file.
    payload = onboarding._STATE
    payload["projects"][created["id"]]["build_job_id"] = "job-9"
    onboarding._STATE_PATH.write_text(__import__("json").dumps(payload), encoding="utf-8")
    completed = await api.post(
        "/v1/projects/webhooks/external-build",
        headers={"Authorization": "Bearer secret-token"},
        json={"id": "job-9", "state": "COMPLETED"},
    )
    failed = await api.post(
        "/v1/projects/webhooks/external-build",
        headers={"Authorization": "Bearer secret-token"},
        json={"id": "job-9", "state": "FAILED"},
    )
    unknown = await api.post(
        "/v1/projects/webhooks/external-build",
        headers={"Authorization": "Bearer secret-token"},
        json={"id": "missing", "state": "COMPLETED"},
    )
    assert completed.status_code == 200
    assert failed.status_code == 200
    assert unknown.status_code == 200
    project = await api.get(f"/v1/projects/{created['id']}")
    assert project.json()["status"] == "build_failed"


async def test_corrupt_store_is_unavailable(api: httpx.AsyncClient, tmp_path: Path) -> None:
    path = tmp_path / "onboarding.json"
    path.write_text("{", encoding="utf-8")
    onboarding.configure_onboarding_door(path=path, scanner=api.scanner)  # type: ignore[attr-defined]
    response = await api.get("/v1/projects")
    assert response.status_code == 503


async def test_git_scanner_reports_clone_and_missing_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scanner = onboarding.GitRepoScanner()

    async def boom(repo_url: str, branch: str, workdir: Path) -> None:
        del repo_url, branch, workdir
        raise RuntimeError("clone failed")

    monkeypatch.setattr(onboarding, "_clone", boom)
    failed = await scanner.scan("https://github.com/org/demo.git", "main")
    assert failed["status"] == "error"
    assert failed["error"] == "repository scan failed"
    assert "clone failed" not in str(failed)

    async def cloned(repo_url: str, branch: str, workdir: Path) -> None:
        del repo_url, branch
        (workdir / "app.py").write_text("print(1)\n", encoding="utf-8")

    monkeypatch.setattr(onboarding, "_clone", cloned)
    monkeypatch.setattr(onboarding.shutil, "which", lambda _name: None)
    missing = await scanner.scan("https://github.com/org/demo.git", "main")
    assert missing["error"] == "no repository scanner is installed"

    async def fake_tool(tool: str, args: list[str], workdir: Path) -> list[dict[str, object]]:
        del args, workdir
        return [{"tool": tool, "severity": "high"}]

    monkeypatch.setattr(onboarding.shutil, "which", lambda _name: "/usr/bin/tool")
    monkeypatch.setattr(onboarding, "_run_tool", fake_tool)
    scanned = await scanner.scan("https://github.com/org/demo.git", "main")
    assert scanned["summary"]["blocking"] is True


async def test_tool_output_parsers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Proc:
        def __init__(self, stdout: bytes, returncode: int = 0) -> None:
            self._stdout = stdout
            self.returncode = returncode

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._stdout, b""

    async def bandit(*_args: object, **_kwargs: object) -> Proc:
        return Proc(
            b'{"results":[{"issue_severity":"HIGH","filename":"a.py","line_number":1,"test_id":"B1","issue_text":"x"}]}'
        )

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", bandit)
    rows = await onboarding._run_tool("bandit", ["bandit"], tmp_path)
    assert rows[0]["severity"] == "high"

    async def semgrep(*_args: object, **_kwargs: object) -> Proc:
        return Proc(
            b'{"results":[{"extra":{"severity":"ERROR","message":"m"},"path":"a.py","start":{"line":2},"check_id":"r"}]}'
        )

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", semgrep)
    rows = await onboarding._run_tool("semgrep", ["semgrep"], tmp_path)
    assert rows[0]["rule_id"] == "r"
    assert rows[0]["severity"] == "high"
    assert onboarding._summarize(rows)["blocking"] is True

    async def trivy(*_args: object, **_kwargs: object) -> Proc:
        return Proc(
            b'{"Results":[{"Target":"Dockerfile","Vulnerabilities":[{"Severity":"CRITICAL","VulnerabilityID":"CVE","Title":"t"}]}]}'
        )

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", trivy)
    rows = await onboarding._run_tool("trivy", ["trivy"], tmp_path)
    assert rows[0]["severity"] == "critical"

    async def empty(*_args: object, **_kwargs: object) -> Proc:
        return Proc(b"")

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", empty)
    assert await onboarding._run_tool("bandit", ["bandit"], tmp_path) == []

    async def bad(*_args: object, **_kwargs: object) -> Proc:
        return Proc(b"not-json")

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", bad)
    with pytest.raises(RuntimeError, match="malformed JSON"):
        await onboarding._run_tool("bandit", ["bandit"], tmp_path)

    async def crashed(*_args: object, **_kwargs: object) -> Proc:
        return Proc(b"", returncode=2)

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", crashed)
    with pytest.raises(RuntimeError, match="bandit failed"):
        await onboarding._run_tool("bandit", ["bandit"], tmp_path)


async def test_clone_failure_and_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Proc:
        def __init__(self, code: int) -> None:
            self.returncode = code

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b"nope"

    async def failed(*_args: object, **_kwargs: object) -> Proc:
        return Proc(1)

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", failed)
    with pytest.raises(RuntimeError, match="git clone failed"):
        await onboarding._clone("https://github.com/org/demo.git", "main", tmp_path)

    seen: dict[str, tuple[object, ...]] = {}

    async def ok(*args: object, **_kwargs: object) -> Proc:
        seen["args"] = args
        return Proc(0)

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", ok)
    await onboarding._clone("https://github.com/org/demo.git", "main", tmp_path)
    argv = [str(part) for part in seen["args"]]
    assert "http.followRedirects=false" in argv
    assert argv.index("http.followRedirects=false") < argv.index("clone")


async def test_git_scheme_repo_is_checked(api: httpx.AsyncClient) -> None:
    created = await api.post(
        "/v1/projects",
        json={"repo_url": "git://github.com/org/demo.git"},
    )
    assert created.status_code == 201
    scanned = await api.post(f"/v1/projects/{created.json()['id']}/scan")
    assert scanned.status_code == 200


def test_callback_token_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXTERNAL_BUILD_CALLBACK_TOKEN", raising=False)
    assert onboarding.production_callback_token() is None
    monkeypatch.setenv("EXTERNAL_BUILD_CALLBACK_TOKEN", " tok ")
    assert onboarding.production_callback_token() == "tok"


async def test_blank_principal_and_unreadable_schema(
    api: httpx.AsyncClient, tmp_path: Path
) -> None:
    api.login("")  # type: ignore[attr-defined]
    assert (await api.get("/v1/projects")).status_code == 401
    api.login("alice")  # type: ignore[attr-defined]
    path = tmp_path / "schema.json"
    path.write_text(
        '{"schema_version": 99, "projects": {}, "scans": {}, "events": {}}', encoding="utf-8"
    )
    onboarding.configure_onboarding_door(path=path, scanner=api.scanner)  # type: ignore[attr-defined]
    assert (await api.get("/v1/projects")).status_code == 503
    path.write_text("[]", encoding="utf-8")
    onboarding.configure_onboarding_door(path=path, scanner=api.scanner)  # type: ignore[attr-defined]
    assert (await api.get("/v1/projects")).status_code == 503
    path.write_text(
        '{"schema_version": 1, "projects": [], "scans": {}, "events": {}}',
        encoding="utf-8",
    )
    onboarding.configure_onboarding_door(path=path, scanner=api.scanner)  # type: ignore[attr-defined]
    assert (await api.get("/v1/projects")).status_code == 503


async def test_repo_url_rejects_credentials(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/v1/projects",
        json={"repo_url": "https://user:pass@github.com/org/demo.git"},
    )
    assert response.status_code == 422


async def test_lock_setup_failure_is_unavailable(api: httpx.AsyncClient, tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    onboarding.configure_onboarding_door(
        path=blocker / "onboarding.json",
        scanner=api.scanner,  # type: ignore[attr-defined]
    )
    assert (await api.get("/v1/projects")).status_code == 503


async def test_unconfirmed_write_is_unavailable(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_reload = onboarding._reload
    calls = {"count": 0}

    def broken_reload(path: Path) -> None:
        calls["count"] += 1
        if calls["count"] > 1:
            onboarding._LOAD_ERROR = "onboarding store could not be read"
            return
        real_reload(path)

    monkeypatch.setattr(onboarding, "_reload", broken_reload)
    response = await api.post(
        "/v1/projects",
        json={"repo_url": "https://github.com/org/demo.git"},
    )
    assert response.status_code == 503


async def test_skip_scan_and_configured_builder_stay_unavailable(
    api: httpx.AsyncClient,
) -> None:
    created = await _create(api)
    onboarding.configure_onboarding_door(
        path=onboarding._STATE_PATH,
        scanner=api.scanner,  # type: ignore[attr-defined]
        builder_configured=True,
    )
    skipped = await api.post(
        f"/v1/projects/{created['id']}/deploy",
        json={"skip_scan": True},
    )
    assert skipped.status_code == 503


def test_unknown_scan_severity_is_ignored() -> None:
    summary = onboarding._summarize([{"severity": "weird"}])
    assert summary["total"] == 0


async def test_timed_out_scanner_process_is_killed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Hung:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(5)
            return b"", b""

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    hung = Hung()

    async def start(*_args: object, **_kwargs: object) -> Hung:
        return hung

    monkeypatch.setattr(onboarding.asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(onboarding, "_SCAN_TIMEOUT_S", 0.01)
    with pytest.raises(TimeoutError):
        await onboarding._run_tool("bandit", ["bandit"], tmp_path)
    assert hung.killed is True


async def test_webhook_ignores_an_unrelated_state(api: httpx.AsyncClient) -> None:
    created = await _create(api)
    payload = onboarding._STATE
    payload["projects"][created["id"]]["build_job_id"] = "job-3"
    onboarding._STATE_PATH.write_text(__import__("json").dumps(payload), encoding="utf-8")
    onboarding.configure_onboarding_door(
        path=onboarding._STATE_PATH,
        scanner=api.scanner,  # type: ignore[attr-defined]
        callback_token="secret-token",
    )
    response = await api.post(
        "/v1/projects/webhooks/external-build",
        headers={"Authorization": "Bearer secret-token"},
        json={"id": "job-3", "state": "RUNNING"},
    )
    assert response.status_code == 200
    project = await api.get(f"/v1/projects/{created['id']}")
    assert project.json()["status"] == "created"


def test_onboarding_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in onboarding.__dict__
    assert "msvcrt" not in onboarding.__dict__


def test_onboarding_windows_lock_helpers_use_msvcrt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    calls: list[int] = []

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(_fd: int, mode: int, _nbytes: int) -> None:
            calls.append(mode)

    monkeypatch.setattr(onboarding.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        onboarding._lock_exclusive(handle)
        onboarding._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        onboarding._lock_exclusive(handle)
        onboarding._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_production_server_mounts_the_onboarding_door(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    from maistro_server.main import app, lifespan

    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as client, lifespan(app):
        response = await client.get("/v1/projects")
    assert response.status_code in {200, 401, 403}
