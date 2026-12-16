"""Tests for the #860 multi-replica soak driver and Schema-1 promotion bridge."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "soak-multi-replica.py"
PROMOTE_SCRIPT = ROOT / "scripts" / "promote_release.py"

ENGINE_DIGEST = "sha256:" + "a" * 64
CONDUCTOR_DIGEST = "sha256:" + "b" * 64
WHEEL_NAME = "maistro_core-1.0.0-py3-none-any.whl"
SDIST_NAME = "maistro_core-1.0.0.tar.gz"


def _load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def soak() -> Any:
    return _load(SCRIPT, "_soak_multi_replica_mod")


@pytest.fixture(scope="module")
def promote() -> Any:
    return _load(PROMOTE_SCRIPT, "_promote_release_for_soak_tests")


def _release_evidence() -> dict[str, Any]:
    return {
        "schema": 1,
        "tag": "v1.0.0-rc1",
        "version": "1.0.0",
        "commit": "d" * 40,
        "tree": "c" * 40,
        "run_id": 77,
        "run_url": "https://github.com/org/repo/actions/runs/77",
        "wheels": {
            WHEEL_NAME: hashlib.sha256(b"wheel").hexdigest(),
            SDIST_NAME: hashlib.sha256(b"sdist").hexdigest(),
        },
        "images": {
            "maistro-engine": ENGINE_DIGEST,
            "hive-conductor": CONDUCTOR_DIGEST,
        },
    }


def _passing_record(soak: Any, config_digest: str = "e" * 64) -> dict[str, Any]:
    ev = _release_evidence()
    rl_ok = {"requests": 800, "rate_limited_429": 120, "rate_limited_with_retry_after": 120}
    return {
        "recorded_at": "2026-12-15T20:00:00+00:00",
        "lb_url": "http://127.0.0.1:8080",
        "replica_urls": ["http://127.0.0.1:18201", "http://127.0.0.1:18202"],
        "sustain_seconds": soak.PROMOTION_MIN_SUSTAIN_SECONDS,
        "artifact": {
            "exact_rc_artifact": True,
            "commit": ev["commit"],
            "wheels_sha256": ev["wheels"],
            "image_digests": ev["images"],
            "config_digest": config_digest,
            "config": f"deploy/docker-compose.prod.yml@{config_digest[:12]}",
        },
        "load": {
            "requests_total": 1000,
            "requests_not_sent": 1,
            "kind_status_codes": {
                "health_ready": {200: 450},
                "health_live": {200: 250},
                "task_submit": {202: 140, 429: 10},
                "task_receipt": {200: 100},
                "metrics_gate": {401: 50},
            },
            "backpressure_429_with_retry_after": 10,
            "ready_p50_ms": 12.0,
            "ready_p95_ms": 48.0,
            "ready_p99_ms": 95.0,
        },
        "replica_failover": {
            "executed": True,
            "replica": "maistro-server-2",
            "signal": "SIGTERM",
            "stop_ok": True,
            "drained_cleanly": True,
            "restart_ok": True,
            "rejoined_ready": True,
            "kill_window_errors": 4,
            "kill_window_budget": 100,
        },
        "exactly_once_tasks": {
            "submissions": 12,
            "status_counts": {202: 1, 200: 11},
            "distinct_ids": ["run-canonical-1"],
            "missing_id_count": 0,
        },
        "exactly_once_schedule": {"runs_created": 1, "duplicate_fires": 0},
        "rate_limit": {
            "lb": {"authenticated": rl_ok, "unauthenticated": rl_ok},
            "direct_replicas": {
                "http://127.0.0.1:18201": {"authenticated": rl_ok, "unauthenticated": rl_ok},
                "http://127.0.0.1:18202": {"authenticated": rl_ok, "unauthenticated": rl_ok},
            },
        },
        "non_terminal_runs_after_settle": 0,
        "resources": {
            "max_rss_growth_pct": 6.5,
            "max_fd_growth_ratio": 1.05,
            "pg_max_sessions": 14,
            "pg_pool_budget": 24,
            "pg_sustained_waiting_locks": 0,
            "pg_probe_p95_ms": 4.2,
        },
    }


def _companion_checks() -> dict[str, dict[str, Any]]:
    return {
        "clean_install": {"status": "pass", "evidence": ["logs/clean_install.txt"]},
        "real_model": {"status": "pass", "evidence": ["logs/real_model.txt"]},
        "security_hot_path": {"status": "pass", "evidence": ["logs/security_hot_path.txt"]},
        "backup_restore": {"status": "pass", "evidence": ["logs/backup_restore.txt"]},
    }


# ─────────────────────── helpers & config digest ─────────────────────────────


def test_config_digest_and_helpers(soak: Any, tmp_path: Path) -> None:
    assert soak.sha256_bytes(b"abc") == hashlib.sha256(b"abc").hexdigest()
    assert soak.percentile([], 95.0) is None
    assert soak.percentile([50.0, 10.0, 30.0, 20.0, 40.0], 95.0) == 50.0
    mix_counts = {kind: 0 for kind, _ in soak.REQUEST_MIX}
    for seq in range(100):
        mix_counts[soak._select_request_kind(seq)] += 1
    assert mix_counts == {
        "health_ready": 45,
        "health_live": 25,
        "task_submit": 15,
        "task_receipt": 10,
        "metrics_gate": 5,
    }
    assert soak._extract_admitted_id("not-a-dict") == ""
    assert soak._extract_admitted_id({"run_id": "  r-1 ", "task_id": "t-1"}) == "r-1"
    assert soak._extract_admitted_id({"task_id": "t-2"}) == "t-2"
    assert soak._extract_admitted_id({"other": 1}) == ""
    assert soak._extract_task_receipt_id("not-a-dict") == ""
    assert soak._extract_task_receipt_id({"run_id": "r-1", "task_id": "  t-1 "}) == "t-1"
    assert soak._extract_task_receipt_id({"run_id": "r-2"}) == "r-2"
    assert soak._extract_task_receipt_id({"other": 1}) == ""

    with pytest.raises(ValueError, match="at least one"):
        soak.compute_config_digest([])
    with pytest.raises(FileNotFoundError):
        soak.compute_config_digest([tmp_path / "missing.yml"])

    cfg = tmp_path / "compose.yml"
    cfg.write_text("services: {}\n", encoding="utf-8")
    digest_a, ref_a = soak.compute_config_digest([cfg])
    assert len(digest_a) == 64
    assert ref_a == f"compose.yml@{digest_a[:12]}"

    # Repo-relative config path includes its repo-relative path in the label.
    repo_digest, repo_ref = soak.compute_config_digest([ROOT / "deploy" / "nginx.conf"])
    assert len(repo_digest) == 64
    assert repo_ref.startswith("deploy/nginx.conf@")


# ─────────────────────── fail-closed hard & soft gates ───────────────────────


def test_passing_record_clears_all_hard_and_soft_gates(soak: Any) -> None:
    record = _passing_record(soak)
    verdict = soak.evaluate_soak_record(record)
    assert verdict["promotion_ready"] is True
    assert verdict["failed_hard_gates"] == []
    assert verdict["failed_soft_metrics"] == []
    report = soak.render_markdown_report(record, verdict)
    assert "PASS (promotion-eligible)" in report
    assert "`exact_rc_artifact` | PASS" in report


@pytest.mark.parametrize(
    ("mutator", "expected_failed_gate"),
    [
        (lambda r: r.pop("artifact"), "exact_rc_artifact"),
        (lambda r: r["artifact"].update({"exact_rc_artifact": False}), "exact_rc_artifact"),
        (
            lambda r: r.update({"replica_urls": ["http://127.0.0.1:18201"]}),
            "multi_replica_topology",
        ),
        (lambda r: r.update({"sustain_seconds": 3600}), "sustain_duration"),
        (lambda r: r.pop("exactly_once_tasks"), "exactly_once_tasks"),
        (
            lambda r: r["exactly_once_tasks"].update({"distinct_ids": ["r1", "r2"]}),
            "exactly_once_tasks",
        ),
        (
            lambda r: r["exactly_once_tasks"].update({"status_counts": {500: 2}}),
            "exactly_once_tasks",
        ),
        (lambda r: r.pop("exactly_once_schedule"), "exactly_once_schedule"),
        (
            lambda r: r["exactly_once_schedule"].update({"duplicate_fires": 1}),
            "exactly_once_schedule",
        ),
        (lambda r: r.pop("rate_limit"), "rate_limiting"),
        (lambda r: r["rate_limit"].update({"direct_replicas": {}}), "rate_limiting"),
        (
            lambda r: r["rate_limit"]["lb"]["authenticated"].update(
                {"rate_limited_with_retry_after": 0}
            ),
            "rate_limiting",
        ),
        (
            lambda r: r["rate_limit"]["direct_replicas"]["http://127.0.0.1:18202"][
                "unauthenticated"
            ].update({"rate_limited_with_retry_after": 0}),
            "rate_limiting",
        ),
        (lambda r: r["rate_limit"]["lb"].update({"unauthenticated": "bad"}), "rate_limiting"),
        (lambda r: r["replica_failover"].update({"executed": False}), "replica_failover"),
        (lambda r: r["replica_failover"].update({"kill_window_errors": 999}), "replica_failover"),
        (lambda r: r.update({"non_terminal_runs_after_settle": None}), "no_silent_stall"),
        (lambda r: r.update({"non_terminal_runs_after_settle": 2}), "no_silent_stall"),
        (lambda r: r.pop("load"), "task_admission_availability"),
        (
            lambda r: r["load"]["kind_status_codes"].update({"task_submit": {}}),
            "task_admission_availability",
        ),
        (
            lambda r: r["load"]["kind_status_codes"].update({"task_submit": {202: 50, 500: 50}}),
            "task_admission_availability",
        ),
        (
            lambda r: r["load"]["kind_status_codes"].update({"metrics_gate": {}}),
            "security_metrics_gate",
        ),
        (
            lambda r: r["load"]["kind_status_codes"].update({"metrics_gate": {401: 49, 200: 1}}),
            "security_metrics_gate",
        ),
    ],
)
def test_hard_gates_fail_closed(soak: Any, mutator: Any, expected_failed_gate: str) -> None:
    record = _passing_record(soak)
    mutator(record)
    verdict = soak.evaluate_soak_record(record)
    assert verdict["promotion_ready"] is False
    assert expected_failed_gate in verdict["failed_hard_gates"]
    report = soak.render_markdown_report(record, verdict)
    assert "FAIL (blocked)" in report


def test_soft_metrics_flag_regressions(soak: Any) -> None:
    record = _passing_record(soak)
    record["resources"]["max_rss_growth_pct"] = 35.0
    record["resources"]["pg_sustained_waiting_locks"] = 2
    verdict = soak.evaluate_soak_record(record)
    assert verdict["promotion_ready"] is True
    assert "rss_growth" in verdict["failed_soft_metrics"]
    assert "pg_pool_and_locks" in verdict["failed_soft_metrics"]


# ─────────────────────────── live HTTP phase probes ──────────────────────────


class _MockSoakBackend:
    """Minimal deterministic HTTP backend for exercising live soak phases."""

    def __init__(self) -> None:
        self.submit_count = 0
        self.burst_counts: dict[str, int] = {}
        self.static_routes: dict[str, httpx.Response] = {
            "/health/ready": httpx.Response(200, json={"status": "ready"}),
            "/health/live": httpx.Response(200, json={"status": "alive"}),
            "/metrics": httpx.Response(401, json={"detail": "unauthorized"}),
        }

    def _post_tasks(self, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("Idempotency-Key", "")
        if key.startswith("soak-eo-"):
            return httpx.Response(202, json={"run_id": "run-idempotent-1", "task_id": "task-eo-1"})
        self.submit_count += 1
        if self.submit_count == 2:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"detail": "full"})
        if self.submit_count == 3:
            return httpx.Response(202, content=b"not-json")
        return httpx.Response(
            202, json={"run_id": f"run-{self.submit_count}", "task_id": f"task-{self.submit_count}"}
        )

    def _get_tasks(self, request: httpx.Request) -> httpx.Response:
        bucket = (
            f"{request.url.host}:{request.url.port}:{bool(request.headers.get('Authorization'))}"
        )
        self.burst_counts[bucket] = self.burst_counts.get(bucket, 0) + 1
        if self.burst_counts[bucket] > 2:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json={"items": []})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in self.static_routes:
            return self.static_routes[path]
        if path == "/tasks":
            return (
                self._post_tasks(request) if request.method == "POST" else self._get_tasks(request)
            )
        if path.startswith("/tasks/task-") and request.method == "GET":
            return httpx.Response(200, json={"status": "queued"})
        return httpx.Response(404)


@pytest.mark.anyio
async def test_live_http_phases_over_mock_transport(soak: Any) -> None:
    transport = httpx.MockTransport(_MockSoakBackend().handle)
    profile = soak.SoakProfile(
        lb_url="http://lb.local:8080",
        replica_urls=("http://r1.local:18201", "http://r2.local:18202"),
        sustain_seconds=0.25,
        workers=2,
        rps=400.0,
        exactly_once_concurrency=4,
        rate_limit_burst_requests=5,
        restart_delay_seconds=0.01,
    )

    async def fake_failover() -> dict[str, Any]:
        return {
            "executed": True,
            "replica": "r2",
            "signal": "SIGTERM",
            "stop_ok": True,
            "drained_cleanly": True,
            "restart_ok": True,
            "rejoined_ready": True,
        }

    async with httpx.AsyncClient(transport=transport) as client:
        assert await soak._check_lb_reachable(client, profile.lb_url) is True
        assert (
            await soak.wait_replica_ready(
                client, profile.replica_urls[1], "tok", timeout_seconds=1.0
            )
            is True
        )
        load_summary, failover = await soak.run_sustained_load(
            client, profile, "tok", failover_hook=fake_failover
        )
        eo = await soak.phase_exactly_once_tasks(
            client, profile.lb_url, "tok", profile.workspace_path, 4
        )
        rl = await soak.phase_rate_limit_matrix(
            client, profile.lb_url, profile.replica_urls, "tok", 5
        )

    assert load_summary["requests_total"] >= 10
    assert load_summary["backpressure_429_with_retry_after"] >= 1
    assert load_summary["kind_status_codes"]["task_receipt"].get(200, 0) >= 1
    assert 404 not in load_summary["kind_status_codes"]["task_receipt"]
    assert failover["executed"] is True
    assert eo["distinct_ids"] == ["run-idempotent-1"]
    assert eo["missing_id_count"] == 0
    assert rl["lb"]["authenticated"]["rate_limited_with_retry_after"] >= 1
    assert (
        rl["direct_replicas"]["http://r2.local:18202"]["unauthenticated"][
            "rate_limited_with_retry_after"
        ]
        >= 1
    )


@pytest.mark.anyio
async def test_http_error_paths_and_kill_window_counting(soak: Any) -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    transport = httpx.MockTransport(failing_handler)
    profile = soak.SoakProfile(
        lb_url="http://lb.local:8080",
        replica_urls=("http://r1.local:18201", "http://r2.local:18202"),
        sustain_seconds=0.05,
        workers=1,
        rps=50.0,
    )
    counters = soak.PhaseCounters()
    observed: Any = soak.deque(maxlen=10)
    async with httpx.AsyncClient(transport=transport) as client:
        assert await soak._check_lb_reachable(client, profile.lb_url) is False
        assert (
            await soak.wait_replica_ready(
                client, profile.replica_urls[1], "tok", timeout_seconds=0.05
            )
            is False
        )
        # Unseeded task_receipt records not_sent without issuing a request.
        await soak._send_one_mixed_request(
            client, profile, "task_receipt", "tok", observed, counters, in_kill_window=True
        )
        assert counters.requests_not_sent == 1
        # A connection error during kill window increments kill_window_errors.
        await soak._send_one_mixed_request(
            client, profile, "health_ready", "tok", observed, counters, in_kill_window=True
        )
        assert counters.kill_window_errors == 1
        eo = await soak.phase_exactly_once_tasks(
            client, profile.lb_url, "tok", profile.workspace_path, 2
        )
        assert eo["status_counts"] == {0: 2}
        rl = await soak._burst_one_path(client, "http://lb.local:8080/tasks", {}, 2)
        assert rl["status_counts"] == {0: 2}


def test_docker_restart_container_and_validation(
    soak: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(soak.subprocess, "run", fake_run)
    monkeypatch.setattr(soak.time, "sleep", lambda _s: None)
    res = soak.docker_restart_container("maistro-server-2", 0.0)
    assert res["stop_ok"] is True
    assert res["restart_ok"] is True
    assert seen == [
        ["docker", "stop", "-t", "30", "maistro-server-2"],
        ["docker", "start", "maistro-server-2"],
    ]

    with pytest.raises(ValueError, match="invalid container name"):
        soak.docker_restart_container("bad name", 0.0)


# ─────────────── Schema-1 promote_release.py round-trip bridge ───────────────


def test_build_promotion_evidence_roundtrips_with_promote_release(
    soak: Any, promote: Any, tmp_path: Path
) -> None:
    cfg = tmp_path / "docker-compose.prod.yml"
    cfg.write_text("services:\n  maistro-server-1: {}\n", encoding="utf-8")
    digest, _ = soak.compute_config_digest([cfg])
    ev = _release_evidence()
    record = _passing_record(soak, config_digest=digest)

    doc, errors = soak.build_promotion_soak_evidence(
        release_evidence=ev,
        soak_record=record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
        findings=[
            {
                "id": "F-10",
                "severity": "high",
                "invalidates_invariant": True,
                "routed_issue": "#860",
            }
        ],
    )
    assert errors == []
    assert promote.validate_soak(doc, evidence=ev) == []
    assert doc["checks"]["multi_replica_soak"]["status"] == "pass"

    # Failing hard gate in the soak record MUST cause promote_release validation to fail.
    bad_record = _passing_record(soak, config_digest=digest)
    bad_record["sustain_seconds"] = 60
    bad_doc, bad_errors = soak.build_promotion_soak_evidence(
        release_evidence=ev,
        soak_record=bad_record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert bad_doc["checks"]["multi_replica_soak"]["status"] == "fail"
    assert any("multi_replica_soak" in msg for msg in bad_errors)

    # Unrouted invariant-invalidating finding fails closed via promote_release.
    _, finding_errors = soak.build_promotion_soak_evidence(
        release_evidence=ev,
        soak_record=record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
        findings=[{"id": "F-99", "severity": "high", "invalidates_invariant": True}],
    )
    assert any("routed_issue" in msg for msg in finding_errors)

    # Mismatched release wheels, images, commit, config, or missing artifact block MUST fail closed.
    ev_bad_wheels = {**ev, "wheels": {WHEEL_NAME: "0" * 64, SDIST_NAME: "1" * 64}}
    bad_w_doc, bad_w_err = soak.build_promotion_soak_evidence(
        release_evidence=ev_bad_wheels,
        soak_record=record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert bad_w_doc["checks"]["multi_replica_soak"]["status"] == "fail"
    assert any("wheels_sha256" in msg for msg in bad_w_err)

    ev_bad_images = {
        **ev,
        "images": {"maistro-engine": "sha256:" + "9" * 64, "hive-conductor": CONDUCTOR_DIGEST},
    }
    _, bad_i_err = soak.build_promotion_soak_evidence(
        release_evidence=ev_bad_images,
        soak_record=record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert any("image_digests" in msg for msg in bad_i_err)

    ev_bad_commit = {**ev, "commit": "f" * 40}
    _, bad_c_err = soak.build_promotion_soak_evidence(
        release_evidence=ev_bad_commit,
        soak_record=record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert any("commit" in msg for msg in bad_c_err)

    other_cfg = tmp_path / "other-compose.yml"
    other_cfg.write_text("services:\n  maistro-server-1:\n    replicas: 1\n", encoding="utf-8")
    _, bad_cfg_err = soak.build_promotion_soak_evidence(
        release_evidence=ev,
        soak_record=record,
        config_paths=[other_cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert any("config_digest" in msg for msg in bad_cfg_err)

    no_art_record = {k: v for k, v in record.items() if k != "artifact"}
    _, no_art_err = soak.build_promotion_soak_evidence(
        release_evidence=ev,
        soak_record=no_art_record,
        config_paths=[cfg],
        companion_checks=_companion_checks(),
        soak_evidence_refs=["artifacts/multi-replica-soak.json"],
    )
    assert any("missing an artifact identity block" in msg for msg in no_art_err)


# ────────────────────────────── CLI subcommands ──────────────────────────────


def test_cli_evaluate_and_build_promotion_evidence(soak: Any, tmp_path: Path) -> None:
    cfg = tmp_path / "compose.yml"
    cfg.write_text("services: {}\n", encoding="utf-8")
    digest, _ = soak.compute_config_digest([cfg])
    ev = _release_evidence()
    record = _passing_record(soak, config_digest=digest)

    ev_path = tmp_path / "release-evidence.json"
    soak_path = tmp_path / "raw-soak.json"
    comp_path = tmp_path / "companion.json"
    findings_path = tmp_path / "findings.json"
    verdict_path = tmp_path / "verdict.json"
    md_path = tmp_path / "report.md"
    promo_out = tmp_path / "soak-evidence.json"

    ev_path.write_text(json.dumps(ev), encoding="utf-8")
    soak_path.write_text(json.dumps({"record": record}), encoding="utf-8")
    comp_path.write_text(json.dumps(_companion_checks()), encoding="utf-8")
    findings_path.write_text(json.dumps([]), encoding="utf-8")

    rc = soak.main(
        [
            "evaluate",
            "--input",
            str(soak_path),
            "--output",
            str(verdict_path),
            "--markdown-out",
            str(md_path),
        ]
    )
    assert rc == soak.EXIT_OK
    assert json.loads(verdict_path.read_text(encoding="utf-8"))["promotion_ready"] is True
    assert md_path.is_file()

    rc_promo = soak.main(
        [
            "build-promotion-evidence",
            "--release-evidence",
            str(ev_path),
            "--soak-input",
            str(soak_path),
            "--companion-checks",
            str(comp_path),
            "--findings",
            str(findings_path),
            "--config",
            str(cfg),
            "--evidence-ref",
            "artifacts/soak.json",
            "--output",
            str(promo_out),
        ]
    )
    assert rc_promo == soak.EXIT_OK
    assert json.loads(promo_out.read_text(encoding="utf-8"))["schema"] == 1

    # Missing companion checks fails closed with exit 1.
    rc_promo_fail = soak.main(
        [
            "build-promotion-evidence",
            "--release-evidence",
            str(ev_path),
            "--soak-input",
            str(soak_path),
            "--config",
            str(cfg),
            "--evidence-ref",
            "artifacts/soak.json",
            "--output",
            str(tmp_path / "bad-soak-evidence.json"),
        ]
    )
    assert rc_promo_fail == soak.EXIT_FAIL


def test_cli_run_subcommand_skip_fail_and_pass(
    soak: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg = tmp_path / "compose.yml"
    cfg.write_text("services: {}\n", encoding="utf-8")

    # Unreachable LB -> EXIT_SKIP with --skip-if-unavailable, EXIT_FAIL without it.
    async def unreachable(_client: Any, _url: str) -> bool:
        return False

    monkeypatch.setattr(soak, "_check_lb_reachable", unreachable)
    base_args = [
        "run",
        "--lb-url",
        "http://127.0.0.1:8080",
        "--replica-urls",
        "http://127.0.0.1:18201,http://127.0.0.1:18202",
        "--config",
        str(cfg),
        "--output",
        str(tmp_path / "out.json"),
    ]
    assert soak.main([*base_args, "--skip-if-unavailable"]) == soak.EXIT_SKIP
    assert soak.main(base_args) == soak.EXIT_FAIL

    # Reachable LB with full mocked phases -> exercises full run path + markdown + release-evidence.
    async def reachable(_client: Any, _url: str) -> bool:
        return True

    async def fake_load(
        _client: Any, _profile: Any, _token: str, *, failover_hook: Any = None
    ) -> Any:
        failover = await failover_hook() if failover_hook else {"executed": False}
        failover["kill_window_errors"] = 0
        failover["kill_window_budget"] = 50
        return _passing_record(soak)["load"], failover

    eo_tokens_seen: list[str] = []
    polled_urls: list[str] = []
    slept_cooldowns: list[float] = []

    async def fake_eo(_client: Any, _lb: str, token: str, *_a: Any, **_kw: Any) -> dict[str, Any]:
        eo_tokens_seen.append(token)
        return _passing_record(soak)["exactly_once_tasks"]

    async def fake_rl(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return _passing_record(soak)["rate_limit"]

    async def fake_ready(_client: Any, url: str, *_a: Any, **_kw: Any) -> bool:
        polled_urls.append(url)
        return True

    async def fake_sleep(seconds: float) -> None:
        slept_cooldowns.append(seconds)

    monkeypatch.setattr(soak, "_check_lb_reachable", reachable)
    monkeypatch.setattr(soak, "run_sustained_load", fake_load)
    monkeypatch.setattr(soak, "phase_exactly_once_tasks", fake_eo)
    monkeypatch.setattr(soak, "phase_rate_limit_matrix", fake_rl)
    monkeypatch.setattr(soak, "wait_replica_ready", fake_ready)
    monkeypatch.setattr(soak.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        soak,
        "docker_restart_container",
        lambda name, _delay: {
            "executed": True,
            "replica": name,
            "signal": "SIGTERM",
            "stop_ok": True,
            "drained_cleanly": True,
            "restart_ok": True,
        },
    )

    ev_path = tmp_path / "ev.json"
    sched_path = tmp_path / "sched.json"
    res_path = tmp_path / "res.json"
    md_path = tmp_path / "soak.md"
    ev_path.write_text(json.dumps(_release_evidence()), encoding="utf-8")
    sched_path.write_text(json.dumps({"runs_created": 1, "duplicate_fires": 0}), encoding="utf-8")
    res_path.write_text(json.dumps(_passing_record(soak)["resources"]), encoding="utf-8")

    # Full RC promotion run passes (exit 0) and polls the explicitly targeted first replica.
    rc_pass = soak.main(
        [
            *base_args,
            "--api-token",
            "shared-tok",
            "--exactly-once-api-token",
            "isolated-eo-tok",
            "--sustain-seconds",
            str(soak.PROMOTION_MIN_SUSTAIN_SECONDS),
            "--restart-container",
            "maistro-server-1",
            "--restart-replica-url",
            "http://127.0.0.1:18201",
            "--non-terminal-runs",
            "0",
            "--release-evidence",
            str(ev_path),
            "--schedule-probe-json",
            str(sched_path),
            "--resources-json",
            str(res_path),
            "--markdown-out",
            str(md_path),
        ]
    )
    assert rc_pass == soak.EXIT_OK
    assert md_path.is_file()
    assert polled_urls == ["http://127.0.0.1:18201"]
    assert eo_tokens_seen == ["isolated-eo-tok"]
    assert slept_cooldowns == []

    # Omitting --non-terminal-runs fails closed even when all other gates pass;
    # sharing --api-token triggers the headroom cooldown sleep.
    rc_no_stall_obs = soak.main(
        [
            *base_args,
            "--api-token",
            "shared-tok",
            "--exactly-once-cooldown-seconds",
            "65",
            "--sustain-seconds",
            str(soak.PROMOTION_MIN_SUSTAIN_SECONDS),
            "--restart-container",
            "maistro-server-2",
            "--restart-replica-url",
            "http://127.0.0.1:18202",
            "--release-evidence",
            str(ev_path),
            "--schedule-probe-json",
            str(sched_path),
            "--resources-json",
            str(res_path),
        ]
    )
    assert rc_no_stall_obs == soak.EXIT_FAIL
    out_doc = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert "no_silent_stall" in out_doc["verdict"]["failed_hard_gates"]
    assert slept_cooldowns == [65.0]

    # Passing --restart-container without --restart-replica-url or with an unknown URL fails closed.
    with pytest.raises(ValueError, match="--restart-replica-url is required"):
        soak.main(
            [*base_args, "--sustain-seconds", "10", "--restart-container", "maistro-server-1"]
        )
    with pytest.raises(ValueError, match="must match one of --replica-urls"):
        soak.main(
            [
                *base_args,
                "--sustain-seconds",
                "10",
                "--restart-container",
                "maistro-server-1",
                "--restart-replica-url",
                "http://127.0.0.1:19999",
            ]
        )

    # Without --release-evidence or --restart-container, fails closed (exit 1).
    rc_provisional = soak.main(
        [*base_args, "--sustain-seconds", "10", "--exactly-once-cooldown-seconds", "0"]
    )
    assert rc_provisional == soak.EXIT_FAIL
