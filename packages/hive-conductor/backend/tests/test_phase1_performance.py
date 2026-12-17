"""Behavioral tests for Phase 1 hive-conductor backend performance invariants.

Verifies all four Phase 1 axes:
1. Zero event-loop blocking (async auth throttle & offloaded Argon2id with bounded
   concurrency, offloaded RSI subprocesses, mtime-cached JSON data reads).
2. Minimal CPU wait (all 4 middlewares + compression are pure ASGI, zero
   BaseHTTPMiddleware overhead, unbuffered SSE streaming).
3. Minimal I/O wait (pooled Docker UDS httpx.AsyncClient + lifespan shutdown).
4. Minimal payload size (non-SSE gzip >= 1 KB, immutable /assets/* + no-cache
   index.html, weak ETag / 304 Not Modified across read-heavy GET routes).
"""

from __future__ import annotations

import asyncio
import gzip
import importlib
import json
import logging
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from middleware.auth import AuthMiddleware
from middleware.compression import NonSSEGZipMiddleware
from middleware.privilege import PrivilegeMiddleware
from middleware.request_log import RequestLogMiddleware
from middleware.security_headers import SecurityHeadersMiddleware
from routes import auth as auth_routes
from routes import containers as containers_routes
from routes import rsi as rsi_routes
from routes import settings as settings_routes
from services import chat_completion, http_cache
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

pytestmark = [pytest.mark.contract("behavioral")]


async def _measure_max_loop_gap(coro: Any, *, interval: float = 0.01) -> tuple[Any, float]:
    """Run ``coro`` alongside a 10ms heartbeat and return ``(result, max_gap_seconds)``."""
    done = asyncio.Event()
    max_gap = 0.0

    async def _heartbeat() -> None:
        nonlocal max_gap
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(interval)
            now = time.monotonic()
            max_gap = max(max_gap, now - last)
            last = now

    beat = asyncio.create_task(_heartbeat())
    try:
        result = await coro
    finally:
        done.set()
        await beat
    return result, max_gap


# ---------------------------------------------------------------------------
# 1. Zero Event-Loop Blocking
# ---------------------------------------------------------------------------


class TestZeroEventLoopBlocking:
    @pytest.mark.asyncio
    async def test_async_enforce_sleep_does_not_stall_event_loop(self) -> None:
        class _DelayedThrottle:
            def check(self, *, client_key: str, account: str) -> Any:
                return SimpleNamespace(allowed=True, delay_seconds=0.2)

        req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/v1/auth/login",
                "headers": [],
                "client": ("127.0.0.1", 5555),
                "scheme": "http",
                "server": ("127.0.0.1", 8101),
                "query_string": b"",
            }
        )
        started = time.monotonic()
        _, max_gap = await _measure_max_loop_gap(
            auth_routes._enforce(_DelayedThrottle(), req, "alice", "login")  # type: ignore[arg-type]
        )
        elapsed = time.monotonic() - started

        assert elapsed >= 0.18
        assert max_gap < 0.08, f"event loop stalled for {max_gap:.3f}s during _enforce delay"

    @pytest.mark.asyncio
    async def test_offloaded_password_hash_and_verify_do_not_stall_event_loop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _slow_hash(_pw: str) -> str:
            time.sleep(0.18)
            return "hashed-value"

        def _slow_verify(_pw: str, _stored: str | None) -> bool:
            time.sleep(0.18)
            return True

        monkeypatch.setattr(auth_routes, "hash_password", _slow_hash)
        monkeypatch.setattr(auth_routes, "equal_cost_verify", _slow_verify)

        hashed, hash_gap = await _measure_max_loop_gap(
            auth_routes._hash_password_offloaded("correct-horse-battery")
        )
        verified, verify_gap = await _measure_max_loop_gap(
            auth_routes._equal_cost_verify_offloaded("correct-horse-battery", hashed)
        )

        assert hashed == "hashed-value"
        assert verified is True
        assert hash_gap < 0.08, f"event loop stalled for {hash_gap:.3f}s during hash"
        assert verify_gap < 0.08, f"event loop stalled for {verify_gap:.3f}s during verify"

    @pytest.mark.asyncio
    async def test_password_hash_concurrency_bounded_by_semaphore(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HIVE_PASSWORD_HASH_CONCURRENCY", "2")
        auth_routes._PASSWORD_HASH_SEMAPHORES.clear()

        in_flight = 0
        peak_in_flight = 0

        def _tracked_hash(_pw: str) -> str:
            nonlocal in_flight, peak_in_flight
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            time.sleep(0.08)
            in_flight -= 1
            return "ok"

        monkeypatch.setattr(auth_routes, "hash_password", _tracked_hash)
        try:
            results = await asyncio.gather(
                *(auth_routes._hash_password_offloaded(f"pw-{i}") for i in range(6))
            )
            assert results == ["ok"] * 6
            assert peak_in_flight <= 2
        finally:
            auth_routes._PASSWORD_HASH_SEMAPHORES.clear()

    @pytest.mark.asyncio
    async def test_rsi_create_pr_offloads_subprocess_run_off_event_loop(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls: list[list[str]] = []

        def _slow_subprocess(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            time.sleep(0.06)
            if argv[:3] == ["gh", "pr", "create"]:
                return subprocess.CompletedProcess(
                    argv, 0, stdout="https://github.com/org/repo/pull/42\n", stderr=""
                )
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(rsi_routes.subprocess, "run", _slow_subprocess)
        patch_file = tmp_path / "abc123456789.patch"
        patch_file.write_text("diff\n", encoding="utf-8")

        pr_url, max_gap = await _measure_max_loop_gap(
            rsi_routes._create_pr_from_patch(
                patch_file,
                "abc123456789",
                {"target": "packages/foo.py", "note": "ok"},
                str(tmp_path),
            )
        )

        assert pr_url == "https://github.com/org/repo/pull/42"
        assert [c[:2] for c in calls] == [
            ["git", "checkout"],
            ["git", "am"],
            ["git", "push"],
            ["gh", "pr"],
        ]
        assert max_gap < 0.08, f"event loop stalled for {max_gap:.3f}s during subprocess.run"

    @pytest.mark.asyncio
    async def test_cached_json_loader_reuses_unchanged_file_and_invalidates_on_edit(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        chat_completion._JSON_FILE_CACHE.clear()
        data_file = tmp_path / "configs.json"
        data_file.write_text(json.dumps([{"v": 1}]), encoding="utf-8")

        read_count = 0
        real_read_text = Path.read_text

        def _counting_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
            nonlocal read_count
            if self == data_file:
                read_count += 1
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", _counting_read_text)

        first = await chat_completion._load_cached_json_file(data_file)
        second = await chat_completion._load_cached_json_file(data_file)
        assert first == [{"v": 1}]
        assert second is first
        assert read_count == 1

        # Mutate the file (different length -> guaranteed (mtime_ns, size) change).
        data_file.write_text(json.dumps([{"v": 2}, {"v": 3}]), encoding="utf-8")
        third = await chat_completion._load_cached_json_file(data_file)
        assert third == [{"v": 2}, {"v": 3}]
        assert read_count == 2


# ---------------------------------------------------------------------------
# 2. Pure-ASGI Middleware & Unbuffered SSE
# ---------------------------------------------------------------------------


class TestPureAsgiMiddlewareAndStreaming:
    @pytest.mark.parametrize(
        "middleware_cls",
        [
            AuthMiddleware,
            PrivilegeMiddleware,
            RequestLogMiddleware,
            SecurityHeadersMiddleware,
            NonSSEGZipMiddleware,
        ],
    )
    def test_middlewares_are_pure_asgi_not_base_http_middleware(self, middleware_cls: type) -> None:
        assert not issubclass(middleware_cls, BaseHTTPMiddleware)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "middleware_cls",
        [
            AuthMiddleware,
            PrivilegeMiddleware,
            RequestLogMiddleware,
            SecurityHeadersMiddleware,
            NonSSEGZipMiddleware,
        ],
    )
    async def test_non_http_scopes_pass_through_untouched(self, middleware_cls: type) -> None:
        seen_types: list[str] = []

        async def _inner(scope: dict[str, Any], receive: Any, send: Any) -> None:
            seen_types.append(scope["type"])

        mw = middleware_cls(_inner)
        for scope_type in ("lifespan", "websocket"):
            await mw({"type": scope_type, "path": "/v1/ws"}, None, None)

        assert seen_types == ["lifespan", "websocket"]

    @pytest.mark.asyncio
    async def test_sse_stream_is_not_buffered_or_compressed_through_full_stack(self) -> None:
        """Chunks from a text/event-stream must reach `send` before the producer finishes."""
        gate = asyncio.Event()
        first_chunk_delivered = asyncio.Event()
        received_events: list[dict[str, Any]] = []

        mini = FastAPI()
        mini.add_middleware(RequestLogMiddleware)
        mini.add_middleware(PrivilegeMiddleware)
        mini.add_middleware(AuthMiddleware)
        mini.add_middleware(NonSSEGZipMiddleware, minimum_size=64)
        mini.add_middleware(SecurityHeadersMiddleware)

        @mini.get("/health/sse-probe")
        async def _sse_probe() -> StreamingResponse:
            async def _gen():
                yield f"data: {'x' * 2048}\n\n"
                await gate.wait()
                yield "data: second-frame\n\n"

            return StreamingResponse(_gen(), media_type="text/event-stream")

        disconnect = asyncio.Event()

        async def _receive() -> dict[str, Any]:
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def _send(message: dict[str, Any]) -> None:
            received_events.append(message)
            if message["type"] == "http.response.body" and b"xxxx" in message.get("body", b""):
                first_chunk_delivered.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/health/sse-probe",
            "raw_path": b"/health/sse-probe",
            "query_string": b"",
            "headers": [(b"accept-encoding", b"gzip")],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 8101),
        }

        task = asyncio.create_task(mini(scope, _receive, _send))
        # First SSE frame MUST arrive while the generator is still blocked on `gate`!
        await asyncio.wait_for(first_chunk_delivered.wait(), timeout=2.0)
        assert not task.done(), "stream should still be open waiting on gate"
        gate.set()
        await asyncio.wait_for(task, timeout=2.0)

        start_msg = next(e for e in received_events if e["type"] == "http.response.start")
        headers = {k.lower(): v for k, v in start_msg["headers"]}
        assert headers[b"content-type"].startswith(b"text/event-stream")
        assert b"content-encoding" not in headers
        assert headers[b"x-content-type-options"] == b"nosniff"


# ---------------------------------------------------------------------------
# 3. Pooled Docker UDS Client
# ---------------------------------------------------------------------------


class TestPooledDockerClient:
    @pytest.mark.asyncio
    async def test_docker_client_reuses_single_pooled_instance_and_closes_on_shutdown(self) -> None:
        await containers_routes.aclose_docker_client()
        try:
            async with containers_routes._docker_client() as first:
                pass
            async with containers_routes._docker_client() as second:
                pass

            assert first is second
            assert isinstance(first, httpx.AsyncClient)
            assert not first.is_closed

            await containers_routes.aclose_docker_client()
            assert first.is_closed
            assert containers_routes._shared_docker_client is None
        finally:
            await containers_routes.aclose_docker_client()

    @pytest.mark.asyncio
    async def test_shutdown_completes_when_the_pooled_client_cannot_be_closed(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        import main

        await containers_routes.aclose_docker_client()
        async with containers_routes._docker_client() as pooled:
            pass
        really_close = pooled.aclose

        async def _socket_already_gone() -> None:
            raise OSError("docker socket already gone")

        monkeypatch.setattr(pooled, "aclose", _socket_already_gone)
        try:
            with caplog.at_level(logging.WARNING, logger="hive.lifespan"):
                await main._shutdown_background_services()

            assert "docker_client_stop_failed: docker socket already gone" in caplog.text
            # The broken client is not kept for the next borrower.
            assert containers_routes._shared_docker_client is None
        finally:
            await really_close()
            await containers_routes.aclose_docker_client()


# ---------------------------------------------------------------------------
# 4. Compression, Immutable Static Assets, Weak ETag / 304 Not Modified
# ---------------------------------------------------------------------------


class TestNonSSEGZipMiddleware:
    def _build_app(self) -> FastAPI:
        mini = FastAPI()
        mini.add_middleware(NonSSEGZipMiddleware, minimum_size=1024)

        @mini.get("/big-json")
        def _big_json() -> dict[str, Any]:
            return {"items": [{"index": i, "payload": "maistro-gzip-test"} for i in range(80)]}

        @mini.get("/small-json")
        def _small_json() -> dict[str, bool]:
            return {"ok": True}

        @mini.get("/no-content", status_code=204)
        def _no_content() -> None:
            return None

        @mini.get("/already-encoded")
        def _already_encoded() -> JSONResponse:
            raw = gzip.compress(b'{"already":"gzipped"}' * 100)
            return (
                JSONResponse(content={}, headers={"Content-Encoding": "gzip"})
                if not raw
                else (
                    StreamingResponse(
                        iter([raw]),
                        media_type="application/json",
                        headers={"Content-Encoding": "gzip"},
                    )
                )
            )

        @mini.get("/chunked-js")
        def _chunked_js() -> StreamingResponse:
            chunks = [b"console.log('maistro-chunk');\n" * 40 for _ in range(4)]
            return StreamingResponse(iter(chunks), media_type="application/javascript")

        return mini

    def test_compresses_large_json_and_sets_vary(self) -> None:
        client = TestClient(self._build_app())
        r = client.get("/big-json", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip"
        assert "accept-encoding" in r.headers.get("vary", "").lower()
        assert len(r.json()["items"]) == 80

    def test_skips_small_json_and_identity_clients(self) -> None:
        client = TestClient(self._build_app())
        small = client.get("/small-json", headers={"Accept-Encoding": "gzip"})
        assert small.status_code == 200
        assert "content-encoding" not in small.headers

        no_gzip = client.get("/big-json", headers={"Accept-Encoding": "identity"})
        assert no_gzip.status_code == 200
        assert "content-encoding" not in no_gzip.headers

        zero_q = client.get("/big-json", headers={"Accept-Encoding": "gzip;q=0"})
        assert zero_q.status_code == 200
        assert "content-encoding" not in zero_q.headers

    def test_skips_204_head_and_already_encoded_and_compresses_chunked_js(self) -> None:
        client = TestClient(self._build_app())
        r204 = client.get("/no-content", headers={"Accept-Encoding": "gzip"})
        assert r204.status_code == 204
        assert "content-encoding" not in r204.headers

        head = client.head("/big-json", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in head.headers

        pre = client.get("/already-encoded", headers={"Accept-Encoding": "gzip"})
        assert pre.headers.get("content-encoding") == "gzip"
        assert pre.text.startswith('{"already":"gzipped"}')

        chunked = client.get("/chunked-js", headers={"Accept-Encoding": "gzip"})
        assert chunked.status_code == 200
        assert chunked.headers.get("content-encoding") == "gzip"
        assert "accept-encoding" in chunked.headers.get("vary", "").lower()
        assert chunked.text.count("maistro-chunk") == 160


class TestStaticAssetCacheControl:
    def test_hashed_assets_are_immutable_and_index_html_is_no_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        static_root = tmp_path / "dist"
        (static_root / "assets").mkdir(parents=True)
        (static_root / "index.html").write_text("<!doctype html><title>spa</title>")
        (static_root / "assets" / "index-abc12345.js").write_text("console.log('bundle');\n" * 100)

        main_mod = importlib.import_module("main")
        monkeypatch.setattr(main_mod, "STATIC_DIR", static_root)
        client = TestClient(main_mod.create_app())

        asset_resp = client.get("/assets/index-abc12345.js", headers={"Accept-Encoding": "gzip"})
        assert asset_resp.status_code == 200
        assert asset_resp.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert asset_resp.headers.get("content-encoding") == "gzip"

        index_resp = client.get("/index.html")
        assert index_resp.status_code == 200
        assert index_resp.headers["cache-control"] == "no-cache"

        fallback_resp = client.get("/workspaces/123/home")
        assert fallback_resp.status_code == 200
        assert fallback_resp.headers["cache-control"] == "no-cache"
        assert "<title>spa</title>" in fallback_resp.text


class TestWeakETagConditionalGet:
    def test_etag_helper_weak_comparison(self) -> None:
        tag = http_cache.compute_weak_etag({"a": 1, "b": [2, 3]})
        assert tag.startswith('W/"')
        assert tag == http_cache.compute_weak_etag({"b": [2, 3], "a": 1})
        assert http_cache.if_none_match_matches(tag, tag) is True
        assert http_cache.if_none_match_matches(tag[2:], tag) is True
        assert http_cache.if_none_match_matches(f'W/"other", {tag}', tag) is True
        assert http_cache.if_none_match_matches("*", tag) is True
        assert http_cache.if_none_match_matches('W/"other"', tag) is False
        assert http_cache.if_none_match_matches(None, tag) is False

    def test_profile_etag_304_and_invalidation_on_mutation(self, authed_client: TestClient) -> None:
        first = authed_client.get("/v1/profile")
        assert first.status_code == 200
        etag1 = first.headers["etag"]
        assert etag1.startswith('W/"')
        assert first.headers["cache-control"] == "private, no-cache"

        not_modified = authed_client.get("/v1/profile", headers={"If-None-Match": etag1})
        assert not_modified.status_code == 304
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == etag1
        assert not_modified.headers["cache-control"] == "private, no-cache"

        updated = authed_client.put("/v1/profile", json={"preferences": {"theme_note": "compact"}})
        assert updated.status_code == 200

        after_mutation = authed_client.get("/v1/profile", headers={"If-None-Match": etag1})
        assert after_mutation.status_code == 200
        assert after_mutation.headers["etag"] != etag1
        assert after_mutation.json()["preferences"]["theme_note"] == "compact"

    def test_workspaces_etag_304_and_invalidation_on_create(self, admin_client: TestClient) -> None:
        first = admin_client.get("/v1/workspaces")
        assert first.status_code == 200
        etag1 = first.headers["etag"]
        assert etag1.startswith('W/"')

        r304 = admin_client.get("/v1/workspaces", headers={"If-None-Match": etag1})
        assert r304.status_code == 304
        assert r304.content == b""
        assert r304.headers["etag"] == etag1

        created = admin_client.post(
            "/v1/workspaces",
            json={"persona_template_id": "no_such_persona", "name": "ETag WS"},
        )
        assert created.status_code == 201
        ws_id = created.json()["id"]
        try:
            refreshed = admin_client.get("/v1/workspaces", headers={"If-None-Match": etag1})
            assert refreshed.status_code == 200
            assert refreshed.headers["etag"] != etag1
            assert any(w["id"] == ws_id for w in refreshed.json())
        finally:
            admin_client.delete(f"/v1/workspaces/{ws_id}")

    def test_settings_models_etag_304_and_invalidation(
        self, authed_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        catalog = ["model-a", "model-b"]
        monkeypatch.setattr(
            settings_routes,
            "_discover_gateway_models",
            lambda: (list(catalog), {"discovered": True, "source": "gateway", "error": None}),
        )

        first = authed_client.get("/v1/settings/models")
        assert first.status_code == 200
        etag1 = first.headers["etag"]
        assert first.json()["models"] == ["model-a", "model-b"]

        r304 = authed_client.get("/v1/settings/models", headers={"If-None-Match": etag1})
        assert r304.status_code == 304
        assert r304.content == b""

        catalog.append("model-c")
        refreshed = authed_client.get("/v1/settings/models", headers={"If-None-Match": etag1})
        assert refreshed.status_code == 200
        assert refreshed.headers["etag"] != etag1
        assert refreshed.json()["models"] == ["model-a", "model-b", "model-c"]

    def test_capabilities_etag_304(self, authed_client: TestClient) -> None:
        first = authed_client.get("/v1/capabilities")
        assert first.status_code == 200
        etag1 = first.headers["etag"]
        assert etag1.startswith('W/"')

        r304 = authed_client.get("/v1/capabilities", headers={"If-None-Match": etag1})
        assert r304.status_code == 304
        assert r304.content == b""
        assert r304.headers["etag"] == etag1

    def test_home_layout_etag_304_and_invalidation_on_save(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/v1/workspaces",
            json={"persona_template_id": "no_such_persona", "name": "Home ETag WS"},
        )
        assert created.status_code == 201
        ws_id = created.json()["id"]
        try:
            url = f"/v1/workspaces/{ws_id}/home/layout"
            first = admin_client.get(url)
            assert first.status_code == 200
            etag1 = first.headers["etag"]
            assert etag1.startswith('W/"')

            r304 = admin_client.get(url, headers={"If-None-Match": etag1})
            assert r304.status_code == 304
            assert r304.content == b""
            assert r304.headers["etag"] == etag1

            saved = admin_client.put(
                url,
                json={
                    "regions": [
                        {
                            "id": "r1",
                            "kind": "goals",
                            "pinned": True,
                            "resource_type": "none",
                            "position": 0,
                            "size": "1",
                        }
                    ]
                },
            )
            assert saved.status_code == 200

            refreshed = admin_client.get(url, headers={"If-None-Match": etag1})
            assert refreshed.status_code == 200
            etag2 = refreshed.headers["etag"]
            assert etag2 != etag1
            assert refreshed.json()["regions"][0]["id"] == "r1"

            r304_saved = admin_client.get(url, headers={"If-None-Match": etag2})
            assert r304_saved.status_code == 304
            assert r304_saved.content == b""
        finally:
            admin_client.delete(f"/v1/workspaces/{ws_id}")
