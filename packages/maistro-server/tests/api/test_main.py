"""Tests for the FastAPI app entrypoint — lifespan, shutdown, exception handlers.

Evidence: main.py wires the task runner into the app lifecycle, drains it
through lifespan shutdown (leaving SIGTERM/SIGINT authority with Uvicorn),
and wraps both HTTPException and unhandled exceptions in a consistent
ErrorResponse envelope (request_id, type, message).
"""

from __future__ import annotations

import json
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

import maistro_server.main as main_module
from maistro.config.settings import Settings
from maistro.security.rate_limiter import InMemoryRateLimiter, PostgresRateLimiter
from maistro_server.api.health import router as health_router
from maistro_server.api.rate_limit import (
    RateLimitMiddleware,
    configure_shared_rate_limit_backend,
    shared_rate_limit_backend,
)
from maistro_server.main import (
    _validate_startup,
    app,
    lifespan,
    unhandled_exception_handler,
)
from maistro_server.startup import StartupPhase, get_startup_phase


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


class _FakeLoop:
    """Minimal event-loop stand-in for lifespan signal-handling assertions.

    structlog's async logger also calls ``get_running_loop().run_in_executor``;
    this fake preserves that awaitable contract while recording whether the
    lifespan touches ``add_signal_handler`` — which it must not (#819).
    """

    def __init__(self) -> None:
        self.add_signal_handler = MagicMock()

    async def run_in_executor(self, _executor, func):
        return func()


class TestValidateStartup:
    """CRIT-02 — duplicated here for completeness; primary coverage in test_startup.py."""

    def test_raises_without_keys_when_auth_required(self) -> None:
        settings = Settings(api_keys=[], require_auth=True)
        with pytest.raises(RuntimeError, match="REQUIRE_AUTH"):
            _validate_startup(settings)


class TestExceptionHandlers:
    """Both handlers must wrap errors in the ErrorResponse envelope with a request_id."""

    def test_http_exception_wrapped_in_error_envelope(self, client: TestClient) -> None:
        response = client.get("/tasks/does-not-exist")
        assert response.status_code == 404
        data = response.json()
        assert data["error"]["type"] == "http_error"
        assert data["error"]["message"] == "Task not found"
        assert "request_id" in data["error"]

    async def test_unhandled_exception_returns_500_envelope(self) -> None:
        """Directly invoke the registered handler to verify its envelope shape —
        every current route catches its own exceptions internally, so there is
        no live endpoint that lets an exception escape to this handler."""
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/boom",
            "headers": [],
            "query_string": b"",
            "state": {},
        }
        request = Request(scope)

        result = await unhandled_exception_handler(request, RuntimeError("kaboom"))
        assert result.status_code == 500

        body = json.loads(result.body)
        assert body["error"]["type"] == "internal_error"
        assert body["error"]["message"] == "Internal server error"
        assert "request_id" in body["error"]


class TestSignalAuthority:
    """#819 — Uvicorn owns SIGTERM/SIGINT for the process.

    The lifespan used to install its own `loop.add_signal_handler` for both
    signals, which *replaced* Uvicorn's `handle_exit`: `should_exit` was never
    set, so the server ignored SIGTERM, the lifespan shutdown block (runner
    drain, sandbox cleanup, client close, engine disposal) never ran, and the
    container grace deadline ended in SIGKILL. Cleanup must compose through
    lifespan shutdown instead of taking over the server's signal handling.
    """

    @pytest.fixture(autouse=True)
    def _no_database_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Same input the TestLifespan tests pin: no database resolver input,
        # and the router key the Container build requires. This class is about
        # signal authority, not about either of those checks.
        for name in (
            "DATABASE_URL",
            "DB_HOST",
            "DB_PORT",
            "DB_NAME",
            "DB_USER",
            "DB_PASSWORD",
        ):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")

    @pytest.mark.contract("behavioral")
    async def test_lifespan_does_not_install_signal_handlers(self) -> None:
        test_app = MagicMock()
        test_app.state = MagicMock()

        loop = _FakeLoop()
        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
            patch("asyncio.get_running_loop", return_value=loop),
        ):
            async with lifespan(test_app):
                pass

        loop.add_signal_handler.assert_not_called()


def _stopped_runner() -> MagicMock:
    runner = MagicMock()
    runner.start = AsyncMock()
    runner.stop = AsyncMock()
    return runner


class TestLifespan:
    """Drive the lifespan context manager directly (bypassing TestClient's
    worker-thread portal, which cannot register OS signal handlers)."""

    @pytest.fixture(autouse=True)
    def _no_database_configured(self, monkeypatch: pytest.MonkeyPatch):
        """These tests are about the runner, the webhook and the engine.

        The lifespan also builds a spine pool now (#132), and it resolves which
        database from the environment (#187) -- so a developer who happens to
        export `DATABASE_URL` or the `DB_*` set made these three tests reach for
        a real server and fail for a reason none of them is about. Clearing the
        whole resolver input keeps them answering their own question.
        """
        for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
            monkeypatch.delenv(name, raising=False)
        # And the lifespan now builds a Container (#142), which
        # `_validate_startup` refuses to do without a router key. Same
        # reasoning as the database above: these tests are not about that
        # check, and `test_startup.py` is.
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
        # The lifespan also starts the Canvas job runner when a durable spine
        # and a Canvas store are present (#2311). These tests drive the
        # lifespan with MagicMock containers that cannot satisfy that
        # composition; the runner's own start/stop contract is covered in
        # test_canvas_runtime.py, and the lifespan's start/skip decision has
        # its own test below.
        monkeypatch.setattr(
            "maistro_server.main._start_canvas_job_runner", AsyncMock(return_value=None)
        )

    @pytest.mark.contract("behavioral")
    async def test_lifespan_starts_and_stops_runner(self) -> None:
        test_app = MagicMock()
        test_app.state = MagicMock()

        async def _start_runner() -> None:
            assert get_startup_phase(test_app) is StartupPhase.STARTING

        mock_runner = MagicMock()
        mock_runner.start = AsyncMock(side_effect=_start_runner)
        mock_runner.stop = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                assert main_module._runner is mock_runner
                mock_runner.start.assert_awaited_once()
                assert get_startup_phase(test_app) is StartupPhase.COMPLETE

        mock_runner.stop.assert_awaited_once()
        assert main_module._runner is mock_runner
        assert get_startup_phase(test_app) is StartupPhase.NOT_STARTED

    @pytest.mark.contract("behavioral")
    async def test_lifespan_starts_and_stops_abandoned_attempt_recovery(self) -> None:
        """The process that creates leased task Attempts also runs their sweep."""
        from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL

        test_app = MagicMock()
        test_app.state = MagicMock()
        mock_runner = MagicMock(start=AsyncMock(), stop=AsyncMock())

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner) as task_runner,
            patch("maistro_server.main.start_abandoned_attempt_recovery") as start_recovery,
            patch(
                "maistro_server.main.stop_abandoned_attempt_recovery",
                new_callable=AsyncMock,
            ) as stop_recovery,
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                container = test_app.state.container
                start_recovery.assert_called_once_with(container)
                executor = task_runner.call_args.kwargs["attempts"]
                assert executor._lease_ttl == DEFAULT_TASK_LEASE_TTL

        stop_recovery.assert_awaited_once()

    @pytest.mark.contract("behavioral")
    async def test_lifespan_fails_startup_when_recovery_cadence_cannot_start(self) -> None:
        """#2677's fail-fast: a startup that cannot start the sweep must stop.

        This process writes leased task Attempts; a cadence that silently
        failed to register would leave every lapsed lease orphaned in RUNNING
        forever — the 2026-12-04 outage. The composition root asserts on the
        cadence's own liveness report (``start`` returns False here) instead
        of trusting it, and the outer wrapper must publish the death as
        StartupPhase.FAILED rather than coming up COMPLETE.
        """
        test_app = MagicMock()
        test_app.state = MagicMock()
        mock_runner = MagicMock(start=AsyncMock(), stop=AsyncMock())

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("maistro_server.main.start_abandoned_attempt_recovery", return_value=False),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            with pytest.raises(RuntimeError, match="#2677"):
                async with lifespan(test_app):
                    raise AssertionError("startup completed without a live recovery cadence")

        assert get_startup_phase(test_app) is StartupPhase.FAILED

    @pytest.mark.contract("behavioral")
    async def test_shutdown_survives_a_missing_sandbox_extra(self) -> None:
        """A deployment without maistro-core's `[llm]` extra still shuts down.

        `cleanup_all_containers` lives behind the optional fastmcp stack, so
        the shutdown path imports it lazily and treats an ImportError as
        "no sandbox containers exist, nothing to tear down" (#1057). A `None`
        entry in `sys.modules` makes the `from ... import` raise ImportError
        deterministically — reproducing the lean interpreter's shape in this
        full-extras environment — and the stop must still run to completion.
        """
        test_app = MagicMock()
        test_app.state = MagicMock()
        mock_runner = _stopped_runner()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch.dict(sys.modules, {"maistro.tools.sandbox.server": None}),
            patch(
                "maistro_server.main.logger",
                MagicMock(ainfo=AsyncMock(), awarning=AsyncMock()),
            ) as server_logger,
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                assert main_module._runner is mock_runner

        mock_runner.stop.assert_awaited_once()
        # The final stop log fired, so the blocked import was absorbed and
        # shutdown ran past it rather than aborting at the sandbox step.
        stopped = [
            call
            for call in server_logger.ainfo.await_args_list
            if call.args and call.args[0] == "maistro_engine_stopped"
        ]
        assert stopped, "shutdown must complete despite the missing extra"

    async def test_runtime_failure_with_missing_runner_is_not_a_startup_failure(self) -> None:
        test_app = MagicMock()
        test_app.state = MagicMock()
        mock_runner = MagicMock(start=AsyncMock(), stop=AsyncMock())

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
            pytest.raises(RuntimeError, match="runtime failed"),
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                assert get_startup_phase(test_app) is StartupPhase.COMPLETE
                main_module._runner = None
                raise RuntimeError("runtime failed")

        mock_runner.stop.assert_not_awaited()
        assert get_startup_phase(test_app) is StartupPhase.NOT_STARTED

    async def test_lifespan_failure_is_sanitized_and_never_complete(self) -> None:
        test_app = FastAPI()
        test_app.include_router(health_router)
        internal_failure = RuntimeError("bootstrap failed at /private/config/settings.yaml")

        with (
            patch("maistro_server.main.get_settings", return_value=Settings(require_auth=False)),
            patch("maistro_server.main.configure_logging"),
            patch("maistro_server.main._validate_startup", side_effect=internal_failure),
            pytest.raises(RuntimeError, match="bootstrap failed"),
        ):
            async with lifespan(test_app):
                pytest.fail("failed startup must not yield")

        assert get_startup_phase(test_app) is StartupPhase.FAILED
        response = TestClient(test_app).get("/health/startup")
        assert response.status_code == 503
        assert response.json() == {"status": "failed", "startup_complete": False}
        assert "/private/config" not in response.text

    @pytest.mark.parametrize(
        ("pool", "expects_warning"),
        [
            pytest.param(None, True, id="no-database"),
            pytest.param(object(), False, id="postgres-pool"),
        ],
    )
    async def test_the_lifespan_says_which_run_store_is_live(
        self, pool: object, expects_warning: bool
    ) -> None:
        """Both halves of the spine branch, and the log line is the point.

        `None` is an ordinary answer rather than a degraded one, so it warns:
        a Run admitted by `/tasks` is lost on restart, and an operator who
        configured no database should be told that rather than left to assume
        otherwise. With a pool there is nothing to warn about, and a warning
        left behind would say the opposite of what is true.
        """
        test_app = MagicMock()
        test_app.state = MagicMock()
        server_logger = MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock())
        # Shutdown owns the usage-log flush (#72, #1204): the lifespan awaits
        # `flush_usage_log()` then `aclose()` on whatever container it built.
        mock_container = MagicMock()
        mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
        mock_container.flush_usage_log = AsyncMock()
        mock_container.aclose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", server_logger),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=pool)),
            # The spine now comes from the Container (#142), so this stands in
            # for the Container rather than for `wire_execution_spine`. Still
            # stubbed for the same reason: this test is about which log line
            # the branch emits, not about wiring a real one.
            patch(
                "maistro_server.main._build_container",
                AsyncMock(return_value=(mock_container, MagicMock())),
            ),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                pass

        warned = [
            call
            for call in server_logger.awarning.await_args_list
            if call.args and call.args[0] == "run_store_in_process_only"
        ]
        assert bool(warned) is expects_warning
        # The write-behind contract runs on both branches: whatever the run
        # store said, rate-accounting events still get flushed at shutdown.
        mock_container.flush_usage_log.assert_awaited_once()
        mock_container.aclose.assert_awaited_once()

    async def test_a_failed_shutdown_flush_still_closes_the_container(self) -> None:
        """The shutdown flush must not block the rest of the shutdown.

        A raising `flush_usage_log` is logged, not propagated (#72, #1204):
        the events are lost either way at process exit, and an exception here
        would also skip `aclose()` — leaving the durable twins' connections
        to be torn down by the event loop's louder complaints.
        """
        test_app = MagicMock()
        test_app.state = MagicMock()
        server_logger = MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock())
        mock_container = MagicMock()
        mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
        mock_container.flush_usage_log = AsyncMock(side_effect=RuntimeError("snapshot failed"))
        mock_container.aclose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", server_logger),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=object())),
            patch(
                "maistro_server.main._build_container",
                AsyncMock(return_value=(mock_container, MagicMock())),
            ),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                pass

        logged = [
            call
            for call in server_logger.aerror.await_args_list
            if call.args and call.args[0] == "lifespan_teardown_phase_failed"
        ]
        assert len(logged) == 1
        # The failure is attributed to the phase that raised it (#2249's
        # bounded teardown phases share one best-effort contract).
        assert logged[0].kwargs.get("phase") == "usage_log_flush"
        mock_container.aclose.assert_awaited_once()

    async def test_shutdown_treats_a_cleared_container_as_nothing_to_close(self) -> None:
        """The defensive container read at shutdown is a real contract (#72).

        Whatever emptied `app.state.container` before the lifespan exited —
        a teardown that already closed the engine, a test harness, a hot
        swap — the shutdown block must treat the absent container as
        nothing to flush and nothing to close, not crash on it.
        """
        test_app = MagicMock()
        server_logger = MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock())
        mock_container = MagicMock()
        mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
        mock_container.flush_usage_log = AsyncMock()
        mock_container.aclose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", server_logger),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=object())),
            patch(
                "maistro_server.main._build_container",
                AsyncMock(return_value=(mock_container, MagicMock())),
            ),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                test_app.state.container = None

        mock_container.flush_usage_log.assert_not_awaited()
        mock_container.aclose.assert_not_awaited()
        assert server_logger.aerror.await_count == 0

    async def test_lifespan_configures_progress_webhook_when_url_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TASK_PROGRESS_WEBHOOK_URL", "https://example.test/webhook")
        test_app = MagicMock()
        test_app.state = MagicMock()

        captured: dict[str, object] = {}

        def _capture_runner(queue, executor, progress_webhook=None, attempts=None):
            captured["progress_webhook"] = progress_webhook
            mock_runner = MagicMock()
            mock_runner.start = AsyncMock()
            mock_runner.stop = AsyncMock()
            return mock_runner

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", side_effect=_capture_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                pass

        assert captured["progress_webhook"] is not None

    async def test_lifespan_disposes_engine_on_shutdown(self) -> None:
        test_app = MagicMock()
        test_app.state = MagicMock()

        mock_runner = MagicMock()
        mock_runner.start = AsyncMock()
        mock_runner.stop = AsyncMock()

        mock_engine = MagicMock()
        mock_engine.dispose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=mock_engine),
            patch("maistro.memory.store.reset_engine_cache") as mock_reset,
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                pass

        mock_engine.dispose.assert_awaited_once()
        mock_reset.assert_called_once()


class TestRunStorePool:
    """`_run_store_pool` decides whether this deployment gets a durable spine.

    Both answers matter and neither had a test. `None` is ordinary — no
    database configured means the in-process store and a log line saying so —
    while a PostgreSQL URL must reach `get_pool` through the *same* resolver
    alembic uses (#187), or the spine lands in a database the migrations never
    described.
    """

    @pytest.fixture(autouse=True)
    def _clean_environment(self, monkeypatch: pytest.MonkeyPatch):
        for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
            monkeypatch.delenv(name, raising=False)
        # And the lifespan now builds a Container (#142), which
        # `_validate_startup` refuses to do without a router key. Same
        # reasoning as the database above: these tests are not about that
        # check, and `test_startup.py` is.
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
        # The lifespan also starts the Canvas job runner when a durable spine
        # and a Canvas store are present (#2311). These tests drive the
        # lifespan with MagicMock containers that cannot satisfy that
        # composition; the runner's own start/stop contract is covered in
        # test_canvas_runtime.py, and the lifespan's start/skip decision has
        # its own test below.
        monkeypatch.setattr(
            "maistro_server.main._start_canvas_job_runner", AsyncMock(return_value=None)
        )

    async def test_no_database_configured_is_none_not_an_error(self) -> None:
        assert await main_module._run_store_pool() is None

    @pytest.mark.parametrize("url", ["sqlite:///tmp/x.db", "memory://"])
    async def test_a_non_postgres_backend_gets_no_pool(
        self, monkeypatch: pytest.MonkeyPatch, url: str
    ) -> None:
        """Neither can hold the spine, and neither is a misconfiguration."""
        monkeypatch.setenv("DATABASE_URL", url)

        assert await main_module._run_store_pool() is None

    async def test_a_postgres_url_opens_a_pool_on_the_normalised_dsn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The `+driver` spelling is SQLAlchemy's; asyncpg speaks libpq DSNs.
        Passing it through unchanged fails on the scheme rather than connecting.
        """
        seen: list[str] = []
        sentinel = object()

        async def _fake_get_pool(dsn: str):
            seen.append(dsn)
            return sentinel

        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/maistro")
        monkeypatch.setattr("maistro.persistence.get_pool", _fake_get_pool)

        assert await main_module._run_store_pool() is sentinel
        assert seen == ["postgresql://u:p@db:5432/maistro"]

    async def test_the_db_star_variables_reach_it_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`docker-compose.yml` sets these and no DATABASE_URL (#187). A spine
        that only read DATABASE_URL would run in-process on the shipped
        default, beside a PostgreSQL container with a volume."""
        seen: list[str] = []

        async def _fake_get_pool(dsn: str):
            seen.append(dsn)
            return object()

        for name, value in (
            ("DB_HOST", "db"),
            ("DB_PORT", "5432"),
            ("DB_NAME", "maistro"),
            ("DB_USER", "maistro"),
            ("DB_PASSWORD", "maistro"),
        ):
            monkeypatch.setenv(name, value)
        monkeypatch.setattr("maistro.persistence.get_pool", _fake_get_pool)

        assert await main_module._run_store_pool() is not None
        assert seen and seen[0].startswith("postgresql://")
        assert "db:5432/maistro" in seen[0]


class TestCanvasAbilityWiring:
    """The shipped Canvas surface gets its store from this lifecycle (#851).

    ``/v2/canvas`` is mounted and authenticated unconditionally and answers 503
    until ``app.state.canvas_store`` exists — nothing assigned it, so the
    supported server path shipped a permanently-unavailable product surface.
    These tests pin the three decisions the wiring can make: a PostgreSQL
    deployment gets the real ``PgCanvasStore`` over the shared engine, a
    database-less deployment keeps the (truthful) 503, and an already-composed
    store is never replaced.
    """

    @pytest.fixture(autouse=True)
    def _router_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The lifespan builds a Container, and `_validate_startup` refuses to
        # run without a router key (see TestRunStorePool's same fixture).
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")

    def test_a_real_engine_gets_the_postgres_store(self) -> None:
        from maistro_canvas.canvas.asset_tool import AssetTool
        from maistro_canvas.canvas.store import PgCanvasStore

        test_app = FastAPI()
        engine = MagicMock()
        assert main_module._wire_canvas_ability(test_app, engine) is True
        store = test_app.state.canvas_store
        assert isinstance(store, PgCanvasStore)
        assert store._engine is engine
        assert isinstance(test_app.state.canvas_asset_tool, AssetTool)
        assert test_app.state.canvas_asset_router_mounted is True

    def test_no_engine_keeps_the_503_surface(self) -> None:
        test_app = FastAPI()
        assert main_module._wire_canvas_ability(test_app, None) is False
        assert getattr(test_app.state, "canvas_store", None) is None
        assert getattr(test_app.state, "canvas_asset_tool", None) is None

    def test_an_already_composed_store_is_not_replaced(self) -> None:
        from maistro_canvas.canvas.asset_tool import AssetTool

        test_app = FastAPI()
        sentinel = object()
        test_app.state.canvas_store = sentinel
        assert main_module._wire_canvas_ability(test_app, MagicMock()) is True
        assert test_app.state.canvas_store is sentinel
        # AssetInstance CONNECT still lands when LayerRecord was pre-composed.
        assert isinstance(test_app.state.canvas_asset_tool, AssetTool)

    def test_assetinstance_wire_is_idempotent_once_tool_is_bound(self) -> None:
        from maistro_canvas.canvas.asset_tool import AssetTool

        test_app = FastAPI()
        assert main_module._wire_canvas_assetinstance(test_app) is True
        tool = test_app.state.canvas_asset_tool
        assert isinstance(tool, AssetTool)
        assert main_module._wire_canvas_assetinstance(test_app) is True
        assert test_app.state.canvas_asset_tool is tool

    def test_assetinstance_skips_remount_when_router_flag_already_set(self) -> None:
        """Branch at main.py:202 True — router already mounted, tool still absent."""
        from maistro_canvas.canvas.asset_tool import AssetTool

        test_app = FastAPI()
        test_app.state.canvas_asset_router_mounted = True
        assert main_module._wire_canvas_assetinstance(test_app) is True
        assert isinstance(test_app.state.canvas_asset_tool, AssetTool)
        assert test_app.state.canvas_asset_router_mounted is True

    async def test_the_lifespan_wires_the_store_when_an_engine_exists(self) -> None:
        """Through the real lifespan, not just the helper: the wiring lives in
        ``_runtime_lifespan``, and a store only tests prove is constructible is
        still a 503 surface if startup never assigns it."""
        from types import SimpleNamespace

        test_app = MagicMock()
        test_app.state = SimpleNamespace()
        mock_runner = MagicMock()
        mock_runner.start = AsyncMock()
        mock_runner.stop = AsyncMock()
        mock_engine = MagicMock()
        mock_engine.dispose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=mock_engine),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                from maistro_canvas.canvas.store import PgCanvasStore

                assert isinstance(test_app.state.canvas_store, PgCanvasStore)
                assert test_app.state.canvas_store._engine is mock_engine

    async def test_the_lifespan_without_a_database_wires_nothing(self) -> None:
        from types import SimpleNamespace

        test_app = MagicMock()
        test_app.state = SimpleNamespace()
        mock_runner = MagicMock()
        mock_runner.start = AsyncMock()
        mock_runner.stop = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch("maistro_server.main.logger", MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())),
            patch("maistro_server.main.TaskRunner", return_value=mock_runner),
            patch("asyncio.get_running_loop") as mock_loop,
        ):
            mock_loop.return_value = _FakeLoop()
            async with lifespan(test_app):
                pass

        assert getattr(test_app.state, "canvas_store", None) is None


class TestLifespanCanvasRunnerStart:
    """#2311: the lifespan's Canvas-runner start/skip decision.

    The real ``_start_canvas_job_runner`` runs (only the composition it
    delegates to is patched), so the decision itself — durable spine and
    wired store, or a truthful logged skip — is what's under test.
    """

    @pytest.fixture(autouse=True)
    def _no_database_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")

    @pytest.mark.contract("behavioral")
    async def test_started_on_durable_spine_and_skipped_without_one(self) -> None:
        from maistro_server import canvas_runtime

        test_app = MagicMock()
        test_app.state = MagicMock()
        test_app.state.canvas_store = object()  # a wired store: the spine decides

        for spine_pool, expected_calls in ((object(), 1), (None, 0)):
            composed = AsyncMock(return_value=None)
            mock_container = MagicMock()
            mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
            mock_container.flush_usage_log = AsyncMock()
            mock_container.aclose = AsyncMock()
            with (
                patch("maistro.agents.conductor.run_task"),
                patch("maistro.memory.store.get_engine", return_value=None),
                patch("maistro.memory.store.reset_engine_cache"),
                patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
                patch(
                    "maistro_server.main.logger",
                    MagicMock(ainfo=AsyncMock(), awarning=AsyncMock()),
                ),
                patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
                patch("maistro_server.main._run_store_pool", AsyncMock(return_value=spine_pool)),
                patch(
                    "maistro_server.main._build_container",
                    AsyncMock(return_value=(mock_container, MagicMock())),
                ),
                patch.object(canvas_runtime, "start_canvas_job_runner", composed),
            ):
                async with lifespan(test_app):
                    pass
            assert composed.await_count == expected_calls

    @pytest.mark.contract("behavioral")
    async def test_skipped_when_no_store_is_wired(self) -> None:
        """A durable spine with no Canvas store is still a skip: the runner
        would have nothing durable to claim from."""
        from maistro_server import canvas_runtime

        test_app = MagicMock()
        test_app.state = MagicMock()
        # MagicMock attribute access would fabricate a store; delete it.
        del test_app.state.canvas_store

        composed = AsyncMock(return_value=None)
        mock_container = MagicMock()
        mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
        mock_container.flush_usage_log = AsyncMock()
        mock_container.aclose = AsyncMock()
        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch(
                "maistro_server.main.logger",
                MagicMock(ainfo=AsyncMock(), awarning=AsyncMock()),
            ),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=object())),
            patch(
                "maistro_server.main._build_container",
                AsyncMock(return_value=(mock_container, MagicMock())),
            ),
            patch.object(canvas_runtime, "start_canvas_job_runner", composed),
        ):
            async with lifespan(test_app):
                pass
        assert composed.await_count == 0

    @pytest.mark.contract("behavioral")
    async def test_disabled_by_configuration_skips_the_start(self) -> None:
        """The external-worker opt-out (#2311 review): a deployment running the
        supported ``maistro-canvas-worker`` service sets
        ``CANVAS_SERVER_CONSUMER_ENABLED=false``, and the server then never
        competes for the shared queue — even with a durable spine and a wired
        store. ``tick_once`` claims without capability filtering and the
        server's governed egress cannot execute ``refine``, so an unfiltered
        server claim would burn a refine job's attempts into a terminal
        failure; supplying the external adapter alone does not prevent that
        race, so the off switch must gate the start itself."""
        test_app = MagicMock()
        test_app.state = MagicMock()
        test_app.state.canvas_store = object()
        settings = Settings(api_keys=[], require_auth=True, canvas_server_consumer_enabled=False)

        composed = AsyncMock(return_value=None)
        mock_logger = MagicMock(ainfo=AsyncMock(), awarning=AsyncMock())
        with (
            patch("maistro_server.main.logger", mock_logger),
            patch("maistro_server.canvas_runtime.start_canvas_job_runner", composed),
        ):
            handle = await main_module._start_canvas_job_runner(
                test_app, settings, MagicMock(), object()
            )

        assert handle is None
        assert composed.await_count == 0
        skipped = [
            call
            for call in mock_logger.ainfo.await_args_list + mock_logger.awarning.await_args_list
            if call.args and call.args[0] == "canvas_runner_not_started"
        ]
        assert skipped, "the configuration skip must be logged truthfully"
        assert any(
            "CANVAS_SERVER_CONSUMER_ENABLED" in str(call.kwargs.get("detail", ""))
            for call in skipped
        )

    @pytest.mark.contract("behavioral")
    async def test_the_opt_out_defaults_off_so_default_composition_is_unchanged(self) -> None:
        """Default Settings keep the built-in consumer on: the default
        composition still owns a reachable consumer (#2311), and the flag only
        ever removes one."""
        assert Settings(api_keys=[], require_auth=True).canvas_server_consumer_enabled is True


class TestSharedRateLimitBackendLifecycle:
    """The shared rate-limit backend lives exactly as long as its lifespan.

    The backend holds the run-store pool, which shutdown closes. A backend
    left installed after shutdown would have every later app in the same
    interpreter evaluate its limits against that closed pool.
    """

    @pytest.fixture(autouse=True)
    def _no_database_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
        monkeypatch.delenv("REDIS_URL", raising=False)

    @pytest.fixture(autouse=True)
    def _restore_shared_backend(self):
        yield
        configure_shared_rate_limit_backend(None)

    @pytest.mark.contract("behavioral")
    async def test_installed_while_serving_and_released_at_shutdown(self) -> None:
        pool = object()
        test_app = MagicMock()
        test_app.state = MagicMock()
        # MagicMock attribute access would fabricate a Canvas store; delete it
        # so the Canvas runner is skipped and only the limiter is under test.
        del test_app.state.canvas_store
        mock_container = MagicMock()
        mock_container.run_store = MagicMock(list_by_status=AsyncMock(return_value=[]))
        mock_container.flush_usage_log = AsyncMock()
        mock_container.aclose = AsyncMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch("maistro.tools.sandbox.server.cleanup_all_containers", AsyncMock()),
            patch(
                "maistro_server.main.logger",
                MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock()),
            ),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=pool)),
            patch(
                "maistro_server.main._build_container",
                AsyncMock(return_value=(mock_container, MagicMock())),
            ),
            patch("maistro_server.main.TaskRunner", return_value=_stopped_runner()),
        ):
            async with lifespan(test_app):
                serving = shared_rate_limit_backend()
                assert isinstance(serving, PostgresRateLimiter)
                assert serving._pool is pool

        assert shared_rate_limit_backend() is None

    @pytest.mark.contract("behavioral")
    async def test_a_failed_startup_leaves_no_backend_installed(self) -> None:
        """Installation is the last startup step, so a startup that raises
        before serving cannot leave a backend the shutdown block never runs
        to release."""
        test_app = MagicMock()
        test_app.state = MagicMock()

        with (
            patch("maistro.agents.conductor.run_task"),
            patch("maistro.memory.store.get_engine", return_value=None),
            patch("maistro.memory.store.reset_engine_cache"),
            patch(
                "maistro_server.main.logger",
                MagicMock(ainfo=AsyncMock(), awarning=AsyncMock(), aerror=AsyncMock()),
            ),
            patch("maistro_server.main._run_store_pool", AsyncMock(return_value=object())),
            patch(
                "maistro_server.main._build_container",
                AsyncMock(side_effect=RuntimeError("container failed")),
            ),
            pytest.raises(RuntimeError, match="container failed"),
        ):
            async with lifespan(test_app):
                pytest.fail("startup should not have completed")

        assert shared_rate_limit_backend() is None

    @pytest.mark.contract("behavioral")
    def test_a_lifespan_without_a_pool_clears_an_inherited_backend(self) -> None:
        configure_shared_rate_limit_backend(InMemoryRateLimiter())

        main_module._configure_shared_rate_limiting(None, None)

        assert shared_rate_limit_backend() is None

    @pytest.mark.contract("behavioral")
    async def test_release_closes_a_backend_that_owns_a_client(self) -> None:
        class _OwningBackend(InMemoryRateLimiter):
            def __init__(self) -> None:
                super().__init__()
                self.closed = 0

            async def aclose(self) -> None:
                self.closed += 1

        backend = _OwningBackend()
        configure_shared_rate_limit_backend(backend)

        await main_module._release_shared_rate_limiting()

        assert shared_rate_limit_backend() is None
        assert backend.closed == 1

    @pytest.mark.contract("behavioral")
    async def test_release_with_nothing_installed_is_a_no_op(self) -> None:
        configure_shared_rate_limit_backend(None)

        await main_module._release_shared_rate_limiting()

        assert shared_rate_limit_backend() is None

    @pytest.mark.contract("behavioral")
    def test_middleware_uses_its_own_limiter_once_the_shared_one_is_released(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A backend over a pool that cannot answer must not outlive its
        lifespan: after release, a request is limited in-process."""
        from maistro.config.settings import get_settings

        monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
        monkeypatch.setenv("RATE_LIMIT_BURST", "0")
        get_settings.cache_clear()
        try:
            main_module._configure_shared_rate_limiting(object(), None)
            main_module._configure_shared_rate_limiting(None, None)

            limited = FastAPI()

            @limited.get("/thing")
            def thing() -> dict[str, str]:
                return {"status": "ok"}

            limited.add_middleware(RateLimitMiddleware)
            limited_client = TestClient(limited)
            statuses = [limited_client.get("/thing").status_code for _ in range(3)]
        finally:
            get_settings.cache_clear()

        assert statuses == [200, 200, 429]
