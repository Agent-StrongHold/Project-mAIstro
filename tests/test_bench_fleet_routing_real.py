"""Tests for ``scripts/bench_fleet_routing_real.py`` — the #934 real-infrastructure runner.

The runner executes the pre-registered protocol from
``docs/research/934-heterogeneous-fleet-benchmark.md`` against a real local
OpenAI-compatible endpoint. These tests pin everything that must be true
*before* a real number is trusted: the corpus rows are the frozen bench's
rows, prompt rendering is deterministic and pads toward the target, the
classification answer is derivable from the prompt text alone, the rubric
classifies exactly as pinned, the hardware parsers read the formats the
recorded procedure names, the cost basis never invents a per-token price,
and the offline path opens no socket. The transport is injected, so no test
here ever talks to a network.
"""

from __future__ import annotations

import importlib.util
import json
import re
import socket
import sys
import urllib.error
from pathlib import Path
from typing import Any, ClassVar

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


real = _load("bench_fleet_routing_real")
bench = sys.modules["bench_fleet_routing"]  # imported by the runner from its own directory
CORPUS_SEED = "fleet-bench-v1"


@pytest.fixture(autouse=True)
def _no_real_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any real ``urlopen`` unless the test installs its own fake on top.

    The runner's hardware probes (``/metrics``, ``/health``) use urllib; a test
    that forgets to fake them must fail fast instead of touching the network.
    """

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("test attempted a real HTTP call; monkeypatch urllib.request.urlopen")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


# --------------------------------------------------------------------------
# Corpus identity
# --------------------------------------------------------------------------


def test_corpus_rows_are_the_frozen_bench_rows() -> None:
    rows = bench.make_corpus(CORPUS_SEED, 8)
    assert len(rows) == 48
    assert [c.task.task_id for c in rows] == [
        f"{cls}-{i:05d}" for cls in bench.CLASS_NAMES for i in range(8)
    ]
    # The runner imports the same generator object, not a copy.
    assert real.make_corpus is bench.make_corpus


def test_offline_plan_matches_corpus_totals() -> None:
    plan = real.offline_plan(real.Config(k=8))
    assert plan["schema"] == "fleet-routing-real-infra-plan-v1"
    assert sum(cls["n"] for cls in plan["classes"].values()) == 48
    assert plan["classes"]["summarization"]["target_context_tokens_sum"] == 142_633
    assert plan["classes"]["classification"]["classification_forms"] == [
        "larger",
        "parity",
        "presence",
    ]


# --------------------------------------------------------------------------
# Prompt rendering
# --------------------------------------------------------------------------


def test_render_is_deterministic_and_pads_toward_the_target() -> None:
    task = bench.make_task(CORPUS_SEED, "chat", 4).task
    first = real.render_prompt(task, CORPUS_SEED)
    second = real.render_prompt(task, CORPUS_SEED)
    assert first == second
    assert first.filler_words == int(task.context_tokens * real.FILLER_WORDS_PER_TOKEN)
    assert [m["role"] for m in first.messages] == ["system", "user"]
    assert "Reference notes" in first.messages[1]["content"]
    assert first.expected_answer is None  # quality floor is classification-only
    # Padding scales with the descriptor: a bigger target renders more filler.
    bigger = real.render_prompt(bench.make_task(CORPUS_SEED, "chat", 5).task, CORPUS_SEED)
    assert (bigger.filler_words > first.filler_words) == (
        bigger.target_context_tokens > first.target_context_tokens
    )


def test_filler_text_is_deterministic_and_has_the_requested_length() -> None:
    a = real.filler_text("s", 50)
    b = real.filler_text("s", 50)
    c = real.filler_text("t", 50)
    assert a == b and a != c
    assert len(a.replace(".", "").split()) == 50
    assert set(a.replace(".", "").split()) <= set(real.FILLER_VOCAB)


def _derive(question: str, form: str) -> str:
    """Independent re-derivation of the answer from the question text alone."""
    if form == "parity":
        n = int(re.search(r"The number is (\d+)\.", question).group(1))
        return "even" if n % 2 == 0 else "odd"
    if form == "larger":
        a, b = map(int, re.search(r"Which is larger: (\d+) or (\d+)\?", question).groups())
        return str(max(a, b))
    keyword = re.search(r'Is the word "([^"]+)" in the list\?', question).group(1)
    listed = re.search(r"List: (.*?)\. Is the word", question).group(1).split(", ")
    return "yes" if keyword in listed else "no"


@pytest.mark.parametrize("k", [64])
def test_classification_answers_are_derivable_from_the_prompt_text(k: int) -> None:
    forms_seen: set[str] = set()
    rows = [
        c.task for c in bench.make_corpus(CORPUS_SEED, k) if c.task.task_type == "classification"
    ]
    assert len(rows) == k
    for task in rows:
        rendered = real.render_prompt(task, CORPUS_SEED)
        assert rendered.form in real.CLASSIFICATION_FORMS
        forms_seen.add(rendered.form)
        question = rendered.messages[1]["content"].rsplit("Now answer this question", 1)[1]
        assert _derive(question, rendered.form) == rendered.expected_answer
        # The scorer accepts the derived answer verbatim and rejects a different one.
        assert real.normalize_answer(rendered.expected_answer) == rendered.expected_answer
    assert forms_seen == set(real.CLASSIFICATION_FORMS)
    yes_no = [r for r in rows if real.render_prompt(r, CORPUS_SEED).form == "presence"]
    answers = {real.render_prompt(r, CORPUS_SEED).expected_answer for r in yes_no}
    assert answers == {"yes", "no"}  # both branches are exercised


def test_strip_reasoning_and_normalize_answer() -> None:
    assert real.strip_reasoning("<think>hmm</think>\neven.") == "even."
    assert real.normalize_answer("<think>hmm</think> Even. ") == "even"
    assert real.strip_reasoning("<think>never closed") == ""
    assert real.strip_reasoning(None) == ""
    assert real.normalize_answer("`42`") == "42"


# --------------------------------------------------------------------------
# Rubric
# --------------------------------------------------------------------------


def _task(class_name: str = "chat", index: int = 0) -> Any:
    return bench.make_task(CORPUS_SEED, class_name, index).task


def _ok(
    content: str, finish: str = "stop", latency_ms: float = 100.0, status: int = 200
) -> real.RawResponse:
    body = {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 123, "completion_tokens": 7},
    }
    return real.RawResponse(status=status, body=body, error=None, latency_ms=latency_ms)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            real.RawResponse(
                400,
                {"error": {"message": "the request exceeds the available context size"}},
                "HTTP 400",
                1.0,
            ),
            "capacity_refusal",
        ),
        (real.RawResponse(413, None, "HTTP 413", 1.0), "capacity_refusal"),
        (real.RawResponse(500, None, "HTTP 500: context length exceeded", 1.0), "capacity_refusal"),
        (real.RawResponse(500, None, "HTTP 500: cudaMalloc failed", 1.0), "failed"),
        (real.RawResponse(503, None, "HTTP 503", 1.0), "failed"),
        (
            real.RawResponse(
                0, None, "ConnectionRefusedError: [Errno 111] Connection refused", 3.0
            ),
            "failed",
        ),
        (real.RawResponse(200, None, "non-JSON body: b'<html>'", 1.0), "failed"),
        (_ok(""), "failed"),
        (_ok("<think>unterminated"), "failed"),
        (_ok("fine", finish="error"), "failed"),
        (_ok("fine", finish=None), "failed"),
    ],
)
def test_rubric_outcomes(raw: real.RawResponse, expected: str) -> None:
    outcome = real.score(_task(), raw, None)
    assert outcome.outcome == expected
    assert outcome.in_budget is False  # nothing non-delivered is ever in budget
    assert outcome.quality_exact is None  # chat is not scored for quality


def test_delivered_and_in_budget_use_the_descriptors_own_budget_without_tolerance() -> None:
    task = _task()
    at_budget = real.score(task, _ok("answer", latency_ms=task.latency_budget_ms), None)
    assert at_budget.outcome == "delivered" and at_budget.in_budget is True
    over = real.score(task, _ok("answer", latency_ms=task.latency_budget_ms + 0.1), None)
    assert over.outcome == "delivered" and over.in_budget is False
    length = real.score(task, _ok("truncated", finish="length"), None)
    assert length.outcome == "delivered"
    assert length.prompt_tokens == 123 and length.completion_tokens == 7


def test_quality_floor_is_exact_match_and_classification_only() -> None:
    task = _task("classification", 0)
    rendered = real.render_prompt(task, CORPUS_SEED)
    right = real.score(
        task, _ok(f"<think>x</think> {rendered.expected_answer.upper()}!"), rendered.expected_answer
    )
    assert right.outcome == "delivered" and right.quality_exact is True
    wrong = real.score(task, _ok("definitely-not"), rendered.expected_answer)
    assert wrong.outcome == "delivered" and wrong.quality_exact is False
    refused = real.score(
        task, real.RawResponse(400, None, "HTTP 400", 1.0), rendered.expected_answer
    )
    assert refused.quality_exact is False and refused.outcome == "capacity_refusal"


# --------------------------------------------------------------------------
# Aggregation
# --------------------------------------------------------------------------


def test_aggregate_counts_percentiles_and_rates() -> None:
    def row(outcome: str, latency: float, q: bool | None, tokens: int | None) -> dict[str, Any]:
        return {
            "outcome": outcome,
            "in_budget": outcome == "delivered" and latency <= 100,
            "quality_exact": q,
            "latency_ms": latency,
            "completion_tokens": tokens,
            "prompt_tokens": 10 if outcome == "delivered" else None,
            "target_context_tokens": 100,
        }

    rows = [
        row("delivered", 100.0, True, 10),  # 10 tok in 0.1 s
        row("delivered", 300.0, False, 30),  # 30 tok in 0.3 s
        row("delivered", 200.0, None, 20),
        row("capacity_refusal", 1.0, False, None),
        row("failed", 2.0, None, None),
    ]
    agg = real.aggregate(rows)
    assert (agg["n"], agg["delivered"], agg["capacity_refusal"], agg["failed"]) == (5, 3, 1, 1)
    assert agg["in_budget"] == 1
    assert agg["quality_scored"] == 3 and agg["quality_exact"] == 1
    assert (
        agg["latency_p50_ms"] == 200.0
        and agg["latency_p95_ms"] == 300.0
        and agg["latency_max_ms"] == 300.0
    )
    # Same nearest-rank formula as the frozen bench.
    assert agg["latency_p95_ms"] == bench._percentile([100.0, 300.0, 200.0], 95)
    assert agg["sum_completion_tokens"] == 60
    assert agg["completion_tokens_per_s_end_to_end"] == pytest.approx(60 / 0.6)
    assert agg["prompt_tokens_reported"] == 3 and agg["prompt_tokens_mean"] == 10.0
    assert agg["target_context_tokens_mean"] == 100.0
    empty = real.aggregate([])
    assert (
        empty["n"] == 0 and empty["latency_p50_ms"] == 0.0 and empty["prompt_tokens_mean"] is None
    )


# --------------------------------------------------------------------------
# Transport and hardware parsers (no socket: urlopen / subprocess are faked)
# --------------------------------------------------------------------------


def test_http_transport_never_raises_on_transport_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

    monkeypatch.setattr(real.urllib.request, "urlopen", refuse)
    raw = real.http_transport("http://127.0.0.1:1/v1/chat/completions", {"model": "x"}, 1.0)
    assert raw.status == 0 and raw.body is None
    assert raw.error == "URLError(reason=ConnectionRefusedError): [Errno 111] Connection refused"
    assert raw.latency_ms >= 0
    # The cause is what the outage record cites, so it must survive urllib's wrapping.
    assert real.describe_transport_error(urllib.error.URLError(TimeoutError("timed out"))) == (
        "URLError(reason=TimeoutError): timed out"
    )
    assert real.describe_transport_error(TimeoutError("plain")) == "TimeoutError: plain"
    probe = real.probe_health("http://127.0.0.1:1", 1.0)
    assert real.classify_outage_probe(probe) == "connection_refused"
    assert real.classify_outage_probe(real.RawResponse(200, None, None, 1.0)) == "reachable"
    assert (
        real.classify_outage_probe(real.RawResponse(0, None, "timeout: timed out", 1.0))
        == "unreachable_other"
    )


def test_http_transport_parses_success_and_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        status = 200

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps({"choices": []}).encode()

    monkeypatch.setattr(real.urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    ok = real.http_transport("http://x/", {}, 1.0)
    assert ok.status == 200 and ok.body == {"choices": []} and ok.error is None

    def raise_400(*_a: Any, **_k: Any) -> Any:
        raise urllib.error.HTTPError(
            "http://x/", 400, "Bad", None, _BytesIO(b'{"error": "context size"}')
        )

    monkeypatch.setattr(real.urllib.request, "urlopen", raise_400)
    bad = real.http_transport("http://x/", {}, 1.0)
    assert (
        bad.status == 400
        and bad.body == {"error": "context size"}
        and "HTTP 400" in (bad.error or "")
    )


class _BytesIO:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


def test_nvidia_smi_query_parses_csv_and_reports_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = (
        "NVIDIA GeForce RTX 3070, 8192, 7224, 795, 15, 610.88\n"
        "NVIDIA GeForce RTX 3070, 8192, 10, 8182, 0, 610.88\n"
    )

    class _Done:
        returncode = 0
        stderr = ""
        stdout = sample

    monkeypatch.setattr(real.subprocess, "run", lambda *_a, **_k: _Done())
    gpu = real.nvidia_smi_query("nvidia-smi")
    assert gpu == {
        "available": True,
        "gpus": [
            {
                "name": "NVIDIA GeForce RTX 3070",
                "memory_total_mib": 8192,
                "memory_used_mib": 7224,
                "memory_free_mib": 795,
                "utilization_gpu_pct": 15,
                "driver_version": "610.88",
            },
            {
                "name": "NVIDIA GeForce RTX 3070",
                "memory_total_mib": 8192,
                "memory_used_mib": 10,
                "memory_free_mib": 8182,
                "utilization_gpu_pct": 0,
                "driver_version": "610.88",
            },
        ],
    }

    class _Fail:
        returncode = 9
        stderr = "NVIDIA-SMI has failed"
        stdout = ""

    monkeypatch.setattr(real.subprocess, "run", lambda *_a, **_k: _Fail())
    assert real.nvidia_smi_query("nvidia-smi") == {
        "available": False,
        "error": "NVIDIA-SMI has failed",
    }

    def missing(*_a: Any, **_k: Any) -> Any:
        raise FileNotFoundError("no nvidia-smi")

    monkeypatch.setattr(real.subprocess, "run", missing)
    unavailable = real.nvidia_smi_query("/nonexistent/nvidia-smi")
    assert unavailable["available"] is False and "FileNotFoundError" in unavailable["error"]


def test_proc_status_and_prometheus_parsers(monkeypatch: pytest.MonkeyPatch) -> None:
    status_text = "Name:\tllama-server\nVmRSS:\t  123456 kB\nVmHWM:\t  130000 kB\nThreads:\t16\n"
    assert real.parse_proc_status(status_text) == {
        "vmrss_kib": 123456,
        "vmhwm_kib": 130000,
        "threads": 16,
    }
    assert real.parse_proc_status("") == {}

    metrics_text = (
        "# HELP llamacpp:prompt_tokens_total Number of prompt tokens processed.\n"
        "llamacpp:prompt_tokens_total 12345\n"
        "llamacpp:tokens_predicted_total 678 1700000000000\n"
        "llamacpp:kv_cache_usage_ratio 0.25\n"
        "unrelated_metric 1\n"
    )
    parsed = real.parse_prometheus(metrics_text)
    assert parsed["llamacpp:prompt_tokens_total"] == "12345"
    assert parsed["llamacpp:tokens_predicted_total"] == "678"
    assert parsed["llamacpp:kv_cache_usage_ratio"] == "0.25"
    assert parsed["llamacpp:requests_processing"] is None
    assert "unrelated_metric" not in parsed

    class _Resp:
        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def read(self) -> bytes:
            return metrics_text.encode()

    monkeypatch.setattr(real.urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    assert real.prometheus_metrics("http://x")["metrics"]["llamacpp:kv_cache_usage_ratio"] == "0.25"


# --------------------------------------------------------------------------
# End-to-end with an injected transport; offline path opens no socket
# --------------------------------------------------------------------------


class _FakeServer:
    """Stands in for LocalServer: no process, but the lifecycle is recorded."""

    instances: ClassVar[list[_FakeServer]] = []

    def __init__(self, command: list[str], base_url: str, log_path: Path | None = None) -> None:
        self.command = command
        self.base_url = base_url
        self.log_path = log_path
        self.starts = 0
        self.stops = 0
        _FakeServer.instances.append(self)

    def start(self, ready_timeout_s: float, probe_timeout_s: float = 10.0) -> dict[str, Any]:
        self.starts += 1
        return {"ready": True, "pid": 4242, "ready_after_s": 1.5}

    def stop(self, timeout_s: float = 30.0) -> dict[str, Any]:
        self.stops += 1
        return {"stopped": True, "pid": 4242, "exit_code": 0}

    @property
    def pid(self) -> int:
        return 4242


def _fake_transport(calls: list[str]) -> Any:
    def transport(url: str, body: dict[str, Any], timeout_s: float) -> real.RawResponse:
        calls.append(url)
        n = len(calls)
        if n == 5:  # one transport failure mid-run
            return real.RawResponse(
                0, None, "ConnectionRefusedError: [Errno 111] Connection refused", 2.0
            )
        content = "even" if body.get("chat_template_kwargs") else "odd"
        if n == 9:  # one over-context refusal
            return real.RawResponse(
                400, {"error": {"message": "exceeds the available context size"}}, "HTTP 400", 1.0
            )
        finish = "length" if n % 7 == 0 else "stop"
        return real.RawResponse(
            200,
            {
                "choices": [{"message": {"content": content}, "finish_reason": finish}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5},
            },
            None,
            50.0,
        )

    return transport


def test_run_experiment_records_every_task_outage_and_cost_basis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _FakeServer.instances.clear()
    monkeypatch.setattr(real, "LocalServer", _FakeServer)
    monkeypatch.setattr(real, "proc_status", lambda pid: {"pid": pid, "vmrss_kib": 1})

    def refuse(*_a: Any, **_k: Any) -> Any:
        raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

    monkeypatch.setattr(real.urllib.request, "urlopen", refuse)  # /metrics and the outage probe
    calls: list[str] = []
    entry = real.Entry(
        alias="local-x",
        base_url="http://127.0.0.1:8901",
        weights="/w.gguf",
        tier_analog="local-llama",
        command=["/bin/llama-server", "-m", "/w.gguf"],
    )
    config = real.Config(
        entries=[entry],
        outage_after_class="classification",
        nvidia_smi="/nonexistent/nvidia-smi",
        server_log_dir=tmp_path,
    )
    report = real.run_experiment(config, _fake_transport(calls))

    assert len(calls) == 48  # every corpus row was attempted exactly once
    per_entry = report["entries"]["local-x"]
    assert per_entry["server"]["managed"] is True and per_entry["server"]["ready"] is True
    assert per_entry["weights_bytes"] is None  # stat failure is recorded as unknown, never invented
    rows = [r for cls in per_entry["classes"].values() for r in cls["rows"]]
    assert len(rows) == 48
    assert sum(r["outcome"] == "failed" for r in rows) == 1
    assert sum(r["outcome"] == "capacity_refusal" for r in rows) == 1
    assert sum(r["outcome"] == "delivered" for r in rows) == 46
    assert all(r["http_status"] in (0, 200, 400) for r in rows)
    summary = per_entry["summary"]
    assert summary["n"] == 48 and summary["quality_scored"] == 8 and summary["quality_exact"] <= 8
    assert (
        report["cost_basis"]["cost_cents"] == 0.0
        and "no per-token billing" in report["cost_basis"]["basis"]
    )
    # Outage injection: server stopped, endpoint refused, service resumed, run continued.
    (outage,) = report["outages"]
    assert outage["after_class"] == "classification" and outage["outcome"] == "connection_refused"
    assert outage["service_resumed"] is True and outage["stop"]["stopped"] is True
    (fake,) = _FakeServer.instances
    assert (
        fake.starts == 2 and fake.stops == 2
    )  # start, restart after outage; stop for outage, stop at end
    # Hardware procedure: idle, loaded, six per-class samples, final — in that order.
    stages = [s["stage"] for s in report["hardware"]["snapshots"]]
    assert stages[0] == "idle" and stages[1] == "local-x:loaded" and stages[-1] == "local-x:final"
    assert stages[2:-1] == [f"local-x:after:{c}" for c in bench.CLASS_NAMES]
    assert report["hardware"]["procedure"] == real.HARDWARE_PROCEDURE
    assert report["protocol"]["outage_after_class"] == "classification"
    assert report["protocol"]["corpus_generator"] == "scripts/bench_fleet_routing.py::make_corpus"
    json.dumps(report)  # the report is serializable as committed


def test_run_experiment_rejects_unknown_outage_class() -> None:
    with pytest.raises(ValueError, match="outage-after-class"):
        real.run_experiment(real.Config(entries=[], outage_after_class="nope"))


def test_unmanaged_entry_records_no_server_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> Any:
        raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

    monkeypatch.setattr(
        real.urllib.request, "urlopen", refuse
    )  # /metrics: unavailable, recorded as such
    entry = real.Entry(
        alias="ext", base_url="http://127.0.0.1:9999"
    )  # no command -> externally managed
    calls: list[str] = []
    report = real.run_experiment(
        real.Config(
            entries=[entry], nvidia_smi="/nonexistent/nvidia-smi", outage_after_class="chat"
        ),
        _fake_transport(calls),
    )
    per_entry = report["entries"]["ext"]
    assert per_entry["server"] == {"managed": False}
    assert per_entry["summary"]["n"] == 48
    assert report["outages"] == []  # an unmanaged server is never stopped by the runner
    assert "server_stop" not in per_entry
    metrics = per_entry["hardware_loaded"]["server_metrics"]
    assert metrics["available"] is False and "ConnectionRefusedError" in metrics["error"]


def test_offline_paths_open_no_socket(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_socket(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("offline path must not open a socket")

    monkeypatch.setattr(socket, "socket", no_socket)
    monkeypatch.setattr(socket, "create_connection", no_socket)
    plan = real.offline_plan(real.Config(k=2))
    assert plan["classes"]["chat"]["n"] == 2
    assert real.main(["--offline", "--k", "2"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == "fleet-routing-real-infra-plan-v1"


def test_main_requires_an_entry_unless_offline(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        real.main([])
    assert exc.value.code == 2
    assert "--entry" in capsys.readouterr().err


def test_main_offline_writes_output_file(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "plan.json"
    assert real.main(["--offline", "--k", "1", "--output", str(out)]) == 0
    assert json.loads(out.read_text())["k"] == 1


# --------------------------------------------------------------------------
# Entry parsing
# --------------------------------------------------------------------------


def test_entry_from_json_defaults_and_validation(tmp_path: Path) -> None:
    weights = tmp_path / "m.gguf"
    weights.write_bytes(b"x" * 1234)
    entry = real.Entry.from_json({"alias": "a", "base_url": "http://h:1", "weights": str(weights)})
    assert entry.command is None and entry.disable_thinking is True and entry.weights_bytes == 1234
    explicit = real.Entry.from_json(
        '{"alias":"b","base_url":"http://h:2","disable_thinking":false,"command":["x"],"weights_bytes":7}'
    )
    assert (
        explicit.disable_thinking is False
        and explicit.command == ["x"]
        and explicit.weights_bytes == 7
    )
    with pytest.raises(ValueError, match="alias"):
        real.Entry.from_json({"base_url": "http://h:3"})
    with pytest.raises(ValueError, match="base_url"):
        real.Entry.from_json({"alias": "c"})


def test_build_request_is_the_pinned_request_shape() -> None:
    entry = real.Entry(alias="m", base_url="http://h")
    task = _task()
    rendered = real.render_prompt(task)
    body = real.build_request(entry, rendered, task)
    assert body["temperature"] == 0 and body["stream"] is False and body["model"] == "m"
    assert body["max_tokens"] == task.expected_output_tokens
    assert body["messages"] == rendered.messages
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    plain = real.build_request(
        real.Entry(alias="m", base_url="http://h", disable_thinking=False), rendered, task
    )
    assert "chat_template_kwargs" not in plain
