"""The RSI activation contract refuses every run-starting entry path until the
operator has recorded the deployment's decisions (#552, slice
``rsi-activation-contract``).

The load-bearing acceptance facts, each pinned below:

1. A supported-profile HTTP attempt (authorized repo, valid profile, docker
   probes green) does NOT start RSI merely because the probes succeed: the
   recorded activation contract is a separate, missing prerequisite, and its
   absence is an observable refusal BEFORE execution — the run service is
   never reached.
2. The gate cannot be bypassed by an alternate entry path: approving a review
   is the one verb that lands RSI output on a real checkout (``git am`` +
   ``gh pr create``), and it refuses under the same missing prerequisites.
   Reject/revise/resume — which never touch the checkout — stay operable, so
   the gate is the narrow one.
3. Missing, stale (expired), malformed, incomplete and unsupported-version
   contracts all refuse, and ``GET /v1/rsi/status`` reports the disabled state
   truthfully and path-free.

The refusals here are proven against the REAL loader — only the file read is
stubbed, never the validator — so a validator regression fails these tests.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

#: A complete, valid contract body the per-test mutations degrade.
VALID_CONTRACT: dict = {
    "version": 1,
    "backend": "container",
    "topology": "conductor-dispatches-ephemeral-runner",
    "cancellation": "bounded-docker-stop",
    "restart": "run-state-not-durable",
    "report_trust": "reports-untrusted-until-validated",
    "activated_by": "operator",
    "activated_at": "2026-01-01T00:00:00+00:00",
    "expires_at": "2099-01-01T00:00:00+00:00",
}


def _contract(**overrides: object) -> str:
    payload = {**VALID_CONTRACT, **overrides}
    return json.dumps({k: v for k, v in payload.items() if v is not None})


@pytest.fixture
def authorized_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repository the deployment has actually authorized (same shape as
    the containment battery's fixture, so the HTTP attempts here fail on
    activation ALONE — repo, profile and isolation are all satisfiable)."""
    from services import rsi_execution_policy as policy

    root = tmp_path / "authorized"
    repo = root / "checkout"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))
    return repo


@pytest.fixture
def contract_file(monkeypatch: pytest.MonkeyPatch):
    """A mutable on/off switch for the recorded contract: the loader's file
    read is replaced by a closure the tests flip between "recorded" and
    "revoked" — the validator itself is never stubbed."""
    from services import rsi_activation

    state: dict[str, str | None] = {"raw": None}

    def _write(payload: str | None) -> None:
        state["raw"] = payload

    def _read() -> str | None:
        return state["raw"]

    monkeypatch.setattr(rsi_activation, "_read_contract_file", _read)
    return _write


class TestNoContractMeansDisabled:
    def test_an_unconfigured_deployment_refuses(self) -> None:
        """No contract path configured: the refusing default."""
        from services import rsi_activation

        with pytest.raises(
            rsi_activation.RsiPolicyError,
            match="RSI is not activated: no activation contract is recorded",
        ):
            rsi_activation.require_activation()

    def test_an_empty_setting_is_the_same_refusal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services import rsi_activation

        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: None)
        with pytest.raises(rsi_activation.RsiPolicyError, match="RSI is not activated"):
            rsi_activation.require_activation()


class TestContractValidationFailsClosed:
    """Every degenerate contract is a refusal naming the decision that failed."""

    @pytest.mark.parametrize(
        ("mutation", "matches"),
        [
            ({"backend": "host"}, r"'backend' is 'host'"),
            ({"backend": None}, r"'backend' is missing"),
            ({"topology": "run-in-conductor-process"}, r"'topology' is"),
            ({"cancellation": "asyncio-cancel-only"}, r"'cancellation' is"),
            ({"restart": "state-is-durable"}, r"'restart' is"),
            ({"report_trust": "reports-are-trusted"}, r"'report_trust' is"),
            ({"activated_by": "  "}, r"'activated_by'"),
            ({"activated_at": "not-a-timestamp"}, r"'activated_at'"),
            ({"expires_at": "2026-01-01T00:00:00"}, r"'expires_at' must carry a UTC offset"),
        ],
    )
    def test_a_degraded_decision_refuses(self, mutation: dict, matches: str) -> None:
        from services import rsi_activation

        with pytest.raises(rsi_activation.RsiPolicyError, match=matches):
            rsi_activation.parse_contract(_contract(**mutation))

    def test_malformed_json_refuses(self) -> None:
        from services import rsi_activation

        with pytest.raises(rsi_activation.RsiPolicyError, match="malformed JSON"):
            rsi_activation.parse_contract("{not json")

    def test_a_non_object_contract_refuses(self) -> None:
        from services import rsi_activation

        with pytest.raises(rsi_activation.RsiPolicyError, match="JSON object"):
            rsi_activation.parse_contract('["version", 1]')

    def test_an_unsupported_version_refuses_even_if_otherwise_valid(self) -> None:
        """A contract this build cannot fully understand must not count as a
        decision — including a NEWER schema, whose extra decisions are
        invisible to this build."""
        from services import rsi_activation

        with pytest.raises(rsi_activation.RsiPolicyError, match="version 2"):
            rsi_activation.parse_contract(_contract(version=2))
        with pytest.raises(rsi_activation.RsiPolicyError, match="version 0"):
            rsi_activation.parse_contract(_contract(version=0))

    def test_an_expired_contract_is_stale_and_refuses(self) -> None:
        from services import rsi_activation

        expired = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        with pytest.raises(rsi_activation.RsiPolicyError, match="expired"):
            rsi_activation.parse_contract(_contract(expires_at=expired))

    def test_expiry_is_measured_against_the_injected_now(self) -> None:
        """Expiry must not depend on wall-clock timing: the same contract is
        valid before the injected instant and stale after it."""
        from services import rsi_activation

        moment = datetime(2026, 6, 1, tzinfo=UTC)
        body = _contract(expires_at="2026-06-02T00:00:00+00:00")
        assert rsi_activation.parse_contract(body, now=moment).expires_at
        with pytest.raises(rsi_activation.RsiPolicyError, match="expired"):
            rsi_activation.parse_contract(body, now=moment + timedelta(days=2))

    def test_a_valid_contract_parses_to_its_recorded_decisions(self) -> None:
        from services import rsi_activation

        contract = rsi_activation.parse_contract(_contract())
        assert contract.backend == "container"
        assert contract.topology == "conductor-dispatches-ephemeral-runner"
        assert contract.cancellation == "bounded-docker-stop"
        assert contract.restart == "run-state-not-durable"
        assert contract.report_trust == "reports-untrusted-until-validated"
        assert contract.activated_by == "operator"

    def test_the_backend_binding_follows_the_policy_not_a_literal(self) -> None:
        """The required backend token IS the policy's required isolation. If
        the policy ever tightens, a contract recorded for the old backend
        refuses without this module changing."""
        from services import rsi_activation
        from services import rsi_execution_policy as policy

        assert policy.REQUIRED_ISOLATION == "container"
        with pytest.raises(rsi_activation.RsiPolicyError, match="'backend' is 'local'"):
            rsi_activation.parse_contract(_contract(backend="local"))


class TestTheHTTPGateCannotBeBypassedByAGreenProbe:
    """Acceptance fact 1: supported profile + authorized repo + green docker
    probes still refuse without the recorded contract, observably, before any
    execution."""

    @pytest.fixture
    def green_probes(self, monkeypatch: pytest.MonkeyPatch):
        """The containment backend is fully available — probes are NOT the
        thing under test here, so they are made green to prove they are not
        sufficient."""
        from services import rsi_execution_policy as policy

        monkeypatch.setattr(policy, "IN_PROCESS_ISOLATION_AVAILABLE", True)

    @pytest.fixture
    def runs_requested(self, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
        from services.rsi import RunState, get_rsi_service

        requested: list[dict] = []

        def _start(mode: str, config: dict) -> RunState:
            requested.append(config)
            return RunState(run_id="started", mode=mode, config=config)

        monkeypatch.setattr(get_rsi_service(), "start_run", _start)
        return requested

    def test_a_supported_profile_attempt_refuses_without_a_contract(
        self, admin_client, authorized_repo: Path, green_probes, runs_requested: list[dict]
    ) -> None:
        response = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": str(authorized_repo), "test_profile": "pytest"},
        )

        assert response.status_code == 400
        assert response.json()["detail"] == "RsiPolicyError: run refused; see server logs"
        # Observable refusal BEFORE execution: the run service was never asked.
        assert runs_requested == []

    def test_the_same_attempt_starts_once_the_contract_is_recorded(
        self,
        admin_client,
        authorized_repo: Path,
        green_probes,
        runs_requested: list[dict],
        rsi_activated,
    ) -> None:
        response = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": str(authorized_repo), "test_profile": "pytest"},
        )

        assert response.status_code == 200
        assert response.json()["run_id"] == "started"
        assert len(runs_requested) == 1

    def test_greenfield_mode_hits_the_same_gate(
        self,
        admin_client,
        green_probes,
        runs_requested: list[dict],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from services.rsi import get_rsi_service

        monkeypatch.setattr(type(get_rsi_service()), "available", property(lambda _self: True))
        # repo_path is a required request field; it is deliberately satisfiable
        # here so the ONLY failing prerequisite is the missing contract.
        response = admin_client.post(
            "/v1/rsi/runs", json={"mode": "greenfield", "repo_path": "/srv/repos/checkout"}
        )

        assert response.status_code == 400
        assert runs_requested == []

    def test_a_contract_written_then_deleted_disables_between_attempts(
        self,
        admin_client,
        authorized_repo: Path,
        green_probes,
        runs_requested: list[dict],
        contract_file,
    ) -> None:
        contract_file(_contract())
        first = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": str(authorized_repo), "test_profile": "pytest"},
        )
        assert first.status_code == 200

        # The gate re-reads on every attempt: revoking the file (or its expiry
        # passing) disables RSI without a process restart.
        contract_file(None)
        second = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": str(authorized_repo), "test_profile": "pytest"},
        )
        assert second.status_code == 400
        assert len(runs_requested) == 1


class TestInProcessEntryRequiresActivation:
    @pytest.mark.parametrize("mode", ["cleanup", "greenfield"])
    @pytest.mark.parametrize(
        "raw", [None, "{not json", _contract(expires_at="2000-01-01T00:00:00Z")]
    )
    def test_refuses_before_registering_or_scheduling(self, monkeypatch, mode, raw):
        from services import rsi_activation
        from services.rsi import _RsiService

        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: raw)
        scheduled = []
        monkeypatch.setattr("asyncio.ensure_future", lambda work: scheduled.append(work))
        service = _RsiService()
        try:
            with pytest.raises(rsi_activation.RsiPolicyError):
                service.start_run(mode, {})
            assert service.list_runs() == []
            assert scheduled == []
        finally:
            # Do not leak a coroutine when run against the pre-fix implementation.
            for work in scheduled:
                work.close()

    @pytest.mark.asyncio
    async def test_revocation_is_checked_on_each_service_call(self, monkeypatch):
        from services import rsi_activation
        from services.rsi import _RsiService

        raw = _contract()
        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: raw)
        driven = []

        async def drive(run):
            driven.append(run.run_id)

        service = _RsiService()
        monkeypatch.setattr(service, "_drive", drive)
        first = service.start_run("cleanup", {})
        await first.task
        assert driven == [first.run_id]
        raw = None
        with pytest.raises(rsi_activation.RsiPolicyError):
            service.start_run("cleanup", {})
        assert len(service.list_runs()) == 1
        assert driven == [first.run_id]


class TestTheReviewApprovePathIsGatedToo:
    """Acceptance fact 2: approving a review applies a patch to the run's real
    repository and opens a PR — an RSI output reaching production. It refuses
    without the contract, before any decision is recorded; the never-touch-the-
    checkout verbs stay operable, proving the gate is the narrow one."""

    @staticmethod
    def _seed_run_with_review(tmp_path, sha: str) -> str:
        from services.rsi import RunState, get_rsi_service

        svc = get_rsi_service()
        run = RunState(run_id="testrun-activation", mode="cleanup", config={})
        run.report_dir = str(tmp_path)
        svc._runs[run.run_id] = run

        kept = tmp_path / "kept"
        kept.mkdir(exist_ok=True)
        (kept / f"{sha[:12]}.patch").write_text("the seeded diff\n", encoding="utf-8")
        (kept / f"{sha[:12]}.json").write_text(
            json.dumps(
                {
                    "sha": sha,
                    "index": 1,
                    "target": "packages/x.py",
                    "kind": "spec",
                    "action_class": "refactor",
                    "features": {"tests_delta": 1.0},
                    "predicted_p": 0.7,
                    "theta": 0.5,
                    "flagged_at": "2026-07-04T00:00:00+00:00",
                }
            ),
            encoding="utf-8",
        )
        return run.run_id

    def test_approve_refuses_without_a_contract_and_records_nothing(
        self, admin_client, tmp_path, contract_file
    ) -> None:
        sha = "abc123def45678"
        run_id = self._seed_run_with_review(tmp_path, sha)

        response = admin_client.post(
            f"/v1/rsi/runs/{run_id}/reviews/{sha}", json={"decision": "approve"}
        )

        assert response.status_code == 400
        # No decision sidecar, no model state, nothing half-applied.
        assert not (tmp_path / "kept" / f"{sha[:12]}.decision.json").exists()
        assert not (tmp_path / "rlphd_state.json").exists()

    def test_approve_proceeds_once_the_contract_is_recorded(
        self, admin_client, tmp_path, contract_file
    ) -> None:
        sha = "abc123def45678"
        run_id = self._seed_run_with_review(tmp_path, sha)
        contract_file(_contract())

        response = admin_client.post(
            f"/v1/rsi/runs/{run_id}/reviews/{sha}", json={"decision": "approve"}
        )

        assert response.status_code == 200
        assert response.json()["decision"] == "approve"

    def test_reject_stays_operable_without_a_contract(
        self, admin_client, tmp_path, contract_file
    ) -> None:
        """Verdict verbs that never touch the checkout must remain usable: a
        stranded inbox is not the safety property — landing output without a
        recorded contract is."""
        sha = "abc123def45678"
        run_id = self._seed_run_with_review(tmp_path, sha)

        response = admin_client.post(
            f"/v1/rsi/runs/{run_id}/reviews/{sha}", json={"decision": "reject"}
        )

        assert response.status_code == 200
        assert response.json()["decision"] == "reject"
        assert (tmp_path / "kept" / f"{sha[:12]}.decision.json").exists()


class TestStatusReportsActivationTruthfully:
    """Acceptance fact 3 (reporting entry path): a disabled deployment is
    labeled disabled — kind-level reason, no paths, no hosts."""

    def test_status_labels_a_disabled_deployment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services import rsi_activation
        from services.rsi import status

        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: None)
        report = status()["activation"]
        assert report["activated"] is False
        assert report["reason"]
        assert "/" not in report["reason"]  # path-free by contract

    def test_status_labels_an_activated_deployment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services import rsi_activation
        from services.rsi import status

        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: _contract())
        report = status()["activation"]
        assert report["activated"] is True
        assert report["reason"] is None

    def test_the_http_status_endpoint_carries_the_activation_state(
        self, admin_client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_activation

        monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: None)
        response = admin_client.get("/v1/rsi/status")
        assert response.status_code == 200
        assert response.json()["activation"]["activated"] is False

    def test_status_reason_never_exposes_exception_paths_or_recorded_values(
        self, admin_client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CodeQL py/stack-trace-exposure: GET /v1/rsi/status must answer with
        kind-only fixed text, never str(exc). An unreadable contract file's
        OSError carries the host path and a bad contract can quote hostnames;
        neither may cross the HTTP boundary."""
        from services import rsi_activation

        missing = tmp_path / "secret-dir" / "rsi-contract.json"
        monkeypatch.setattr(rsi_activation, "_contract_path", lambda: str(missing))
        unreadable = admin_client.get("/v1/rsi/status")
        assert unreadable.status_code == 200
        activation = unreadable.json()["activation"]
        assert activation["activated"] is False
        assert activation["reason"] == "RsiPolicyError: RSI is not activated; see server logs"
        assert str(missing) not in activation["reason"]
        assert "secret-dir" not in activation["reason"]

        monkeypatch.setattr(
            rsi_activation,
            "_read_contract_file",
            lambda: _contract(backend="ssh://internal-host.corp/runner"),
        )
        degraded = admin_client.get("/v1/rsi/status")
        assert degraded.status_code == 200
        degraded_activation = degraded.json()["activation"]
        assert degraded_activation["activated"] is False
        assert (
            degraded_activation["reason"] == "RsiPolicyError: RSI is not activated; see server logs"
        )
        assert "internal-host.corp" not in degraded_activation["reason"]
