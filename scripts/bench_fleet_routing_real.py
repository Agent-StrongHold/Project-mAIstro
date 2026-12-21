#!/usr/bin/env python3
"""Real-infrastructure runner for the #934 fleet benchmark (slice #2976).

``bench_fleet_routing.py`` is the offline/replay evaluator: its outcome table
is a fixed deterministic simulator, which is why the #934 disposition stayed
WATCH ("no real fleet experiment exists"). This script executes the
**pre-registered protocol** pinned in
``docs/research/934-heterogeneous-fleet-benchmark.md`` (section "Real-
infrastructure attempt") against a REAL OpenAI-compatible local endpoint —
``llama-server``, Ollama, or equivalent behind the same ``/v1/chat/completions``
seam the gateway fronts for hosted providers — and scores every corpus task
with the rubric that was pinned BEFORE the run.

What is real and what is not
----------------------------
- The corpus is the frozen bench's own generator (``make_corpus(seed, k)``),
  so every row is exactly identified and reproducible from committed code.
- Every number under ``rows``/``entries`` is observed: HTTP status, latency,
  tokenizer-reported token counts, finish reason, and the rubric outcome.
- Local inference has no per-token billing. The report's cost basis says so
  explicitly (``cost_cents`` is 0.0 with ``basis: operator-owned hardware``)
  and never converts capital cost into a per-token figure.
- Hosted capacity is out of this runner's scope: it takes only local
  endpoints. The hosted half of the fleet comparison is documented in the
  note from executed probes, not measured here.

Rubric (pinned in the note; repeated here so the code is checkable)
-------------------------------------------------------------------
- ``capacity_refusal`` — the endpoint refuses the request as over-context.
- ``delivered`` — HTTP 200, ``finish_reason in {stop, length}``, non-empty
  final content after reasoning is stripped. Everything else is ``failed``.
- ``in_budget`` — delivered AND request latency <= the descriptor's own
  ``latency_budget_ms`` (no tolerance added).
- quality floor (classification only, exact match) — the rendered prompt
  carries a question whose single-token answer is derivable from the prompt
  text itself; scored by exact string match on the stripped content.

Hardware/memory collection procedure (recorded in every report)
---------------------------------------------------------------
1. idle GPU snapshot before any server is started;
2. loaded snapshot after server startup plus the server process RSS;
3. after each class batch: GPU utilization/memory, server RSS, and the
   server's Prometheus ``/metrics`` counters (prompt tokens, predicted
   tokens, KV-cache usage) when the endpoint exports them;
4. a final snapshot after the last request.

Outage injection: ``--outage-after-class <class>`` stops the server after
that class's batch, probes the endpoint (expecting a connection refusal —
the real analog of the registry availability seam), restarts it, and records
whether service resumed. Only a server this runner started can be stopped.

Trust boundary: this harness reads no Goal, writes no Run/Invocation, makes
no routing decision, and never opens hosted egress. It is a measurement
tool; the outputs are frozen evidence, not actions.

Usage (real run; the server lifecycle is managed by the runner):
    uv run python scripts/bench_fleet_routing_real.py --k 8 \\
        --entry '{"alias":"local-qwen3-0.6b","base_url":"http://127.0.0.1:8901",
                   "weights":"/path/Qwen3-0.6B-Q8_0.gguf","tier_analog":"local-llama",
                   "command":["/path/llama-server","-m","/path/Qwen3-0.6B-Q8_0.gguf",
                              "-c","16384","-ngl","99","--host","127.0.0.1","--port","8901"]}' \\
        --outage-after-class extraction --output docs/benchmarks/fleet-routing-real-infra.json

Offline (no socket is opened; renders the corpus and prints the plan):
    uv run python scripts/bench_fleet_routing_real.py --offline --k 8
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench_fleet_routing import CLASS_NAMES, Task, make_corpus

#: Corpus identity — the frozen baseline's seed, so rows are the same rows.
CORPUS_SEED = "fleet-bench-v1"

#: Rubric labels (pinned in the note).
CAPACITY_REFUSAL = "capacity_refusal"
DELIVERED = "delivered"
FAILED = "failed"

#: Filler is deterministic pseudo-prose; the ratio is a stated modeling
#: constant for *targeting* a token count. The endpoint's tokenizer reports
#: what was actually achieved and that is what the record cites.
FILLER_WORDS_PER_TOKEN = 0.75
FILLER_VOCAB = [
    "harbor",
    "ledger",
    "lantern",
    "meadow",
    "circuit",
    "canvas",
    "beacon",
    "thicket",
    "quarry",
    "ledger",
    "atlas",
    "veranda",
    "signal",
    "cobalt",
    "bramble",
    "falcon",
    "granary",
    "islet",
    "kernel",
    "lattice",
    "marina",
    "nugget",
    "orchard",
    "pellet",
    "quay",
    "ravel",
    "sonata",
    "tundra",
    "umber",
    "vessel",
    "wharf",
    "yield",
    "anvil",
    "boreal",
    "cinder",
    "drift",
    "ember",
    "flint",
    "gable",
    "hollow",
    "inlet",
    "juniper",
    "kiln",
    "loam",
    "mosaic",
    "nectar",
    "obelisk",
]

CLASSIFICATION_FORMS = ("parity", "larger", "presence")
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
ANSWER_STRIP = " \t\r\n.,;:!\"'`*"

#: llama-server Prometheus names (absent on other servers — recorded as null).
METRIC_NAMES = (
    "llamacpp:prompt_tokens_total",
    "llamacpp:tokens_predicted_total",
    "llamacpp:kv_cache_usage_ratio",
    "llamacpp:requests_processing",
    "llamacpp:requests_deferred",
    "llamacpp:n_busy_slots",
)
GPU_QUERY = "name,memory.total,memory.used,memory.free,utilization.gpu,driver_version"
PROC_FIELDS = ("VmRSS", "VmHWM", "Threads")

#: Markers that distinguish an over-context refusal from other server errors.
CAPACITY_MARKERS = (
    "context size",
    "context length",
    "n_ctx",
    "too large",
    "exceeds the available",
    "maximum context",
    "context window",
)


# --------------------------------------------------------------------------
# Deterministic helpers
# --------------------------------------------------------------------------


def _hash_float(*parts: object) -> float:
    digest = hashlib.blake2b("|".join(str(p) for p in parts).encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") / 2**64


def _hash_int(*parts: object, modulo: int) -> int:
    digest = hashlib.blake2b("|".join(str(p) for p in parts).encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") % modulo


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile — the same formula the frozen bench uses."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[max(index, 0)]


def filler_words(seed: str, n_words: int) -> list[str]:
    """Deterministic word stream from a blake2b counter; same seed -> same text."""
    out: list[str] = []
    counter = 0
    while len(out) < n_words:
        digest = hashlib.blake2b(f"{seed}|{counter}".encode(), digest_size=32).digest()
        out.extend(FILLER_VOCAB[b % len(FILLER_VOCAB)] for b in digest)
        counter += 1
    return out[:n_words]


def filler_text(seed: str, n_words: int) -> str:
    words = filler_words(seed, n_words)
    # Sentence breaks every ~12 words so the text has prose-like structure.
    sentences = [" ".join(words[i : i + 12]) for i in range(0, len(words), 12)]
    return ". ".join(sentences) + "."


# --------------------------------------------------------------------------
# Prompt rendering (pinned: class-appropriate, padded to the context target,
# classification carries a derivable single-token answer)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RenderedPrompt:
    task_id: str
    task_type: str
    messages: list[dict[str, str]]
    target_context_tokens: int
    filler_words: int
    expected_answer: str | None  # classification only
    form: str | None  # classification form, for the record


def classification_item(task_id: str) -> tuple[str, str, str]:
    """(form, question, expected_answer) — derivable from the question text alone."""
    form = CLASSIFICATION_FORMS[_hash_int(task_id, "form", modulo=len(CLASSIFICATION_FORMS))]
    if form == "parity":
        n = 1000 + _hash_int(task_id, "parity", modulo=90_000)
        answer = "even" if n % 2 == 0 else "odd"
        return (
            form,
            f"The number is {n}. Is it even or odd? Answer with one word: even or odd.",
            answer,
        )
    if form == "larger":
        a = 100 + _hash_int(task_id, "larger-a", modulo=900)
        b = 100 + _hash_int(task_id, "larger-b", modulo=900)
        if a == b:
            b = (b % 900) + 101
        answer = str(max(a, b))
        return form, f"Which is larger: {a} or {b}? Answer with only the number.", answer
    keyword = FILLER_VOCAB[_hash_int(task_id, "presence-word", modulo=len(FILLER_VOCAB))]
    words = [
        FILLER_VOCAB[_hash_int(task_id, "presence-list", i, modulo=len(FILLER_VOCAB))]
        for i in range(12)
    ]
    present = _hash_float(task_id, "presence-flag") < 0.5
    if present:
        words[_hash_int(task_id, "presence-slot", modulo=len(words))] = keyword
    else:
        words = [
            w if w != keyword else FILLER_VOCAB[(FILLER_VOCAB.index(w) + 1) % len(FILLER_VOCAB)]
            for w in words
        ]
    shown = ", ".join(words)
    answer = "yes" if present else "no"
    return form, f'List: {shown}. Is the word "{keyword}" in the list? Answer yes or no.', answer


def render_prompt(task: Task, seed: str = CORPUS_SEED) -> RenderedPrompt:
    """Class-appropriate prompt padded with deterministic filler to the target."""
    padding_words = max(0, int(task.context_tokens * FILLER_WORDS_PER_TOKEN))
    filler = filler_text(f"{seed}|{task.task_id}", padding_words)
    expected: str | None = None
    form: str | None = None
    kind = task.task_type
    if kind == "chat":
        user = (
            "Reference notes (ignore unless relevant): " + filler + "\n\n"
            "Based on the notes above, write a short friendly reply to a colleague "
            "summarizing the key points in plain language."
        )
        system = "You are a concise assistant."
    elif kind == "classification":
        form, question, expected = classification_item(task.task_id)
        user = (
            "Reference notes (background only): " + filler + "\n\n"
            "Now answer this question about the notes' trailing item. " + question
        )
        system = "Answer exactly as instructed; output only the answer."
    elif kind == "extraction":
        user = (
            "Document:\n" + filler + "\n\n"
            "Extract a structured list of every distinct topic mentioned in the document, "
            "one topic per line, as `topic - one-phrase description`."
        )
        system = "You extract structured facts faithfully."
    elif kind == "summarization":
        user = (
            "Document:\n"
            + filler
            + "\n\nSummarize the document in a short paragraph of 3-5 sentences."
        )
        system = "You write faithful summaries."
    elif kind == "code_repair":
        user = (
            "Context:\n" + filler + "\n\n"
            "```python\ndef merge(items, into):\n    for it in items:\n        into = into + [it]\n    return into\n```\n"
            "Repair the function so it is idiomatic and efficient, and explain the fix briefly."
        )
        system = "You are a careful senior Python engineer."
    elif kind == "planning":
        user = (
            "Requirements:\n" + filler + "\n\n"
            "Produce a step-by-step implementation plan with milestones, risks, and a verification step per milestone."
        )
        system = "You are a pragmatic technical planner."
    else:  # pragma: no cover - CLASS_NAMES is closed
        raise ValueError(f"unknown class {kind}")
    return RenderedPrompt(
        task_id=task.task_id,
        task_type=kind,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        target_context_tokens=task.context_tokens,
        filler_words=padding_words,
        expected_answer=expected,
        form=form,
    )


def strip_reasoning(content: str | None) -> str:
    """Remove a reasoning block; an unterminated `<think>` yields nothing."""
    if not content:
        return ""
    if THINK_BLOCK.search(content):
        content = THINK_BLOCK.sub("", content)
    elif content.lstrip().startswith("<think>"):
        return ""
    return content.strip()


def normalize_answer(content: str) -> str:
    return strip_reasoning(content).strip(ANSWER_STRIP).lower()


# --------------------------------------------------------------------------
# Transport (stdlib only; injectable so tests never open a socket)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RawResponse:
    status: int  # 0 when no HTTP status was obtained (transport error)
    body: dict[str, Any] | None
    error: str | None
    latency_ms: float


Transport = Callable[[str, dict[str, Any], float], RawResponse]


def http_transport(url: str, body: dict[str, Any], timeout_s: float) -> RawResponse:
    """POST JSON; never raises — transport failures come back as status 0."""
    payload = json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        text = raw[:300].decode("utf-8", "replace") if raw else ""
        return RawResponse(
            exc.code, parsed, f"HTTP {exc.code}: {text}", (time.perf_counter() - start) * 1000
        )
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        return RawResponse(
            0, None, describe_transport_error(exc), (time.perf_counter() - start) * 1000
        )
    try:
        parsed = json.loads(raw)
    except ValueError:
        return RawResponse(
            status, None, f"non-JSON body: {raw[:200]!r}", (time.perf_counter() - start) * 1000
        )
    return RawResponse(status, parsed, None, (time.perf_counter() - start) * 1000)


def probe_health(base_url: str, timeout_s: float) -> RawResponse:
    """GET <base_url>/health without raising."""
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=timeout_s) as response:
            response.read()
            return RawResponse(response.status, None, None, (time.perf_counter() - start) * 1000)
    except urllib.error.HTTPError as exc:
        exc.read()
        return RawResponse(exc.code, None, f"HTTP {exc.code}", (time.perf_counter() - start) * 1000)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        return RawResponse(
            0, None, describe_transport_error(exc), (time.perf_counter() - start) * 1000
        )


def describe_transport_error(exc: BaseException) -> str:
    """Name the exception AND the wrapped reason (urllib hides the cause in ``reason``)."""
    reason = getattr(exc, "reason", None)
    if reason is not None and reason is not exc:
        return f"{type(exc).__name__}(reason={type(reason).__name__}): {reason}"
    return f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------
# Rubric
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    outcome: str  # capacity_refusal | delivered | failed
    in_budget: bool
    quality_exact: bool | None  # classification only
    content: str
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    detail: str | None


def _capacity_refusal(status: int, error: str | None, body: dict[str, Any] | None) -> bool:
    if status in (400, 413, 422):
        return True
    if status == 500:
        text = (error or "") + " " + json.dumps(body or {})
        lowered = text.lower()
        return any(marker in lowered for marker in CAPACITY_MARKERS)
    return False


def score(task: Task, raw: RawResponse, expected_answer: str | None) -> Outcome:
    """Apply the pinned rubric to one endpoint response."""
    base = Outcome(
        outcome=FAILED,
        in_budget=False,
        quality_exact=None if expected_answer is None else False,
        content="",
        finish_reason=None,
        prompt_tokens=None,
        completion_tokens=None,
        detail=raw.error,
    )
    if raw.status != 200 or not isinstance(raw.body, dict):
        if _capacity_refusal(raw.status, raw.error, raw.body):
            return Outcome(**{**asdict(base), "outcome": CAPACITY_REFUSAL})
        return base
    choices = raw.body.get("choices") or []
    if not choices:
        return Outcome(**{**asdict(base), "detail": "no choices in 200 response"})
    choice = choices[0] or {}
    message = choice.get("message") or {}
    content = strip_reasoning(message.get("content"))
    finish = choice.get("finish_reason")
    usage = raw.body.get("usage") or {}
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    delivered = finish in ("stop", "length") and bool(content)
    quality = None if expected_answer is None else normalize_answer(content) == expected_answer
    return Outcome(
        outcome=DELIVERED if delivered else FAILED,
        in_budget=bool(delivered and raw.latency_ms <= task.latency_budget_ms),
        quality_exact=quality,
        content=content[:2000],
        finish_reason=finish,
        prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
        completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
        detail=None if delivered else f"finish_reason={finish!r} content_empty={not content}",
    )


# --------------------------------------------------------------------------
# Hardware / memory collection (the recorded procedure)
# --------------------------------------------------------------------------


def nvidia_smi_query(nvidia_smi: str) -> dict[str, Any] | None:
    """Query GPU name/memory/utilization; None when the tool is unavailable."""
    try:
        completed = subprocess.run(
            [nvidia_smi, f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    if completed.returncode != 0:
        return {"available": False, "error": completed.stderr.strip()[:300]}
    rows = list(csv.reader(io.StringIO(completed.stdout.strip())))
    gpus = []
    for row in rows:
        if len(row) != 6:
            continue
        gpus.append(
            {
                "name": row[0].strip(),
                "memory_total_mib": int(row[1]),
                "memory_used_mib": int(row[2]),
                "memory_free_mib": int(row[3]),
                "utilization_gpu_pct": int(row[4]),
                "driver_version": row[5].strip(),
            }
        )
    return {"available": True, "gpus": gpus}


def parse_proc_status(text: str) -> dict[str, int]:
    """Parse VmRSS/VmHWM (KiB) and Threads from /proc/<pid>/status content."""
    fields: dict[str, int] = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key in PROC_FIELDS:
            digits = value.strip().split()[0] if value.strip() else "0"
            fields[f"{key.lower()}_kib" if key.startswith("Vm") else key.lower()] = int(digits)
    return fields


def proc_status(pid: int) -> dict[str, Any]:
    try:
        text = Path(f"/proc/{pid}/status").read_text()
    except OSError as exc:
        return {"pid": pid, "error": f"{type(exc).__name__}: {exc}"}
    return {"pid": pid, **parse_proc_status(text)}


def cpu_model() -> dict[str, Any]:
    model = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model = line.partition(":")[2].strip()
                break
    except OSError:
        pass
    return {"model": model, "logical_cpus": os.cpu_count()}


def parse_prometheus(text: str) -> dict[str, str | None]:
    values: dict[str, str | None] = dict.fromkeys(METRIC_NAMES)
    for line in text.splitlines():
        name, _, rest = line.partition(" ")
        if name in values:
            values[name] = rest.strip().split(" ")[0] if rest.strip() else ""
    return values


def prometheus_metrics(base_url: str, timeout_s: float = 5.0) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(f"{base_url}/metrics", timeout=timeout_s) as response:
            text = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
        return {"available": False, "error": describe_transport_error(exc)}
    return {"available": True, "metrics": parse_prometheus(text)}


def hardware_snapshot(
    stage: str, nvidia_smi: str, pids: tuple[int, ...] = (), base_url: str | None = None
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "stage": stage,
        "at": datetime.now(UTC).isoformat(),
        "gpu": nvidia_smi_query(nvidia_smi),
        "processes": [proc_status(pid) for pid in pids],
    }
    if base_url:
        snapshot["server_metrics"] = prometheus_metrics(base_url)
    return snapshot


# --------------------------------------------------------------------------
# Local server lifecycle (only servers this runner started are ever stopped)
# --------------------------------------------------------------------------


class LocalServer:
    """Owns one inference server process started from an explicit command."""

    def __init__(self, command: list[str], base_url: str, log_path: Path | None = None):
        self.command = command
        self.base_url = base_url.rstrip("/")
        self.log_path = log_path
        self.process: subprocess.Popen[bytes] | None = None

    def start(self, ready_timeout_s: float, probe_timeout_s: float = 10.0) -> dict[str, Any]:
        log = self.log_path.open("ab") if self.log_path else subprocess.DEVNULL  # type: ignore[attr-defined]
        started = time.perf_counter()
        self.process = subprocess.Popen(
            self.command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
        deadline = time.monotonic() + ready_timeout_s
        last = "no probe yet"
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                return {
                    "ready": False,
                    "pid": self.pid,
                    "exit_code": self.process.returncode,
                    "last_probe": last,
                }
            probe = probe_health(self.base_url, probe_timeout_s)
            if probe.status == 200:
                return {
                    "ready": True,
                    "pid": self.pid,
                    "ready_after_s": round(time.perf_counter() - started, 2),
                    "last_probe": None,
                }
            last = probe.error or f"HTTP {probe.status}"
            time.sleep(1.0)
        return {"ready": False, "pid": self.pid, "exit_code": None, "last_probe": last}

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process else None

    def stop(self, timeout_s: float = 30.0) -> dict[str, Any]:
        if not self.process or self.process.poll() is not None:
            return {"stopped": False, "reason": "not running"}
        pid = self.process.pid
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            self.process.terminate()
        try:
            self.process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                self.process.kill()
            self.process.wait(timeout=10)
        return {"stopped": True, "pid": pid, "exit_code": self.process.returncode}


# --------------------------------------------------------------------------
# Experiment
# --------------------------------------------------------------------------


@dataclass
class Entry:
    alias: str
    base_url: str
    weights: str | None = None
    weights_bytes: int | None = None
    tier_analog: str | None = None
    command: list[str] | None = None
    disable_thinking: bool = True

    @staticmethod
    def from_json(spec: str | dict[str, Any]) -> Entry:
        data = json.loads(spec) if isinstance(spec, str) else dict(spec)
        for key in ("alias", "base_url"):
            if key not in data:
                raise ValueError(f"entry is missing {key!r}")
        weights = data.get("weights")
        weights_bytes = data.get("weights_bytes")
        if weights and weights_bytes is None:
            try:
                weights_bytes = Path(weights).stat().st_size
            except OSError:
                weights_bytes = None
        return Entry(
            alias=data["alias"],
            base_url=data["base_url"],
            weights=weights,
            weights_bytes=weights_bytes,
            tier_analog=data.get("tier_analog"),
            command=list(data["command"]) if data.get("command") else None,
            disable_thinking=bool(data.get("disable_thinking", True)),
        )


@dataclass
class Config:
    seed: str = CORPUS_SEED
    k: int = 8
    entries: list[Entry] = field(default_factory=list)
    request_timeout_s: float = 900.0
    ready_timeout_s: float = 900.0
    outage_after_class: str | None = None
    nvidia_smi: str = "/usr/lib/wsl/lib/nvidia-smi"
    server_log_dir: Path | None = None


def build_request(entry: Entry, rendered: RenderedPrompt, task: Task) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": entry.alias,
        "messages": rendered.messages,
        "temperature": 0,
        "max_tokens": task.expected_output_tokens,
        "stream": False,
    }
    if entry.disable_thinking:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return body


def classify_outage_probe(probe: RawResponse) -> str:
    if probe.status == 200:
        return "reachable"
    text = probe.error or ""
    if "refused" in text.lower() or "ConnectionRefusedError" in text:
        return "connection_refused"
    return "unreachable_other"


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    delivered = [r for r in rows if r["outcome"] == DELIVERED]
    latencies = [r["latency_ms"] for r in delivered]
    scored = [r for r in rows if r["quality_exact"] is not None]
    seconds = sum(r["latency_ms"] for r in delivered) / 1000
    completion_tokens = sum(r["completion_tokens"] or 0 for r in delivered)
    prompt_tokens = [r["prompt_tokens"] for r in delivered if r["prompt_tokens"] is not None]
    return {
        "n": len(rows),
        "delivered": len(delivered),
        "capacity_refusal": sum(r["outcome"] == CAPACITY_REFUSAL for r in rows),
        "failed": sum(r["outcome"] == FAILED for r in rows),
        "in_budget": sum(r["in_budget"] for r in rows),
        "quality_scored": len(scored),
        "quality_exact": sum(bool(r["quality_exact"]) for r in scored),
        "latency_p50_ms": round(percentile(latencies, 50), 1),
        "latency_p95_ms": round(percentile(latencies, 95), 1),
        "latency_max_ms": round(max(latencies), 1) if latencies else 0.0,
        "sum_completion_tokens": completion_tokens,
        "completion_tokens_per_s_end_to_end": round(completion_tokens / seconds, 2)
        if seconds
        else 0.0,
        "prompt_tokens_reported": len(prompt_tokens),
        "prompt_tokens_mean": round(sum(prompt_tokens) / len(prompt_tokens), 1)
        if prompt_tokens
        else None,
        "target_context_tokens_mean": round(
            sum(r["target_context_tokens"] for r in rows) / len(rows), 1
        )
        if rows
        else None,
    }


def summarize_entry(classes: dict[str, Any]) -> dict[str, Any]:
    rows = [r for cls in classes.values() for r in cls["rows"]]
    summary = aggregate(rows)
    return summary


COST_BASIS = {
    "cost_cents": 0.0,
    "basis": "operator-owned local hardware; no per-token billing (no provider invoice exists for these requests)",
    "note": "capital/electricity amortization is intentionally NOT converted into a per-token figure here",
}


def _protocol_block(config: Config) -> dict[str, Any]:
    return {
        "corpus_seed": config.seed,
        "tasks_per_class": config.k,
        "corpus_generator": "scripts/bench_fleet_routing.py::make_corpus",
        "rubric": {
            "capacity_refusal": "endpoint refuses request as over-context",
            "delivered": "HTTP 200, finish_reason in {stop,length}, non-empty content after reasoning strip",
            "failed": "everything else (transport error, 5xx, empty content)",
            "in_budget": "delivered AND latency_ms <= task.latency_budget_ms (no tolerance)",
            "quality_floor": "classification only: exact match on derivable single-token answer",
        },
        "filler_words_per_token": FILLER_WORDS_PER_TOKEN,
        "request": {"temperature": 0, "max_tokens": "task.expected_output_tokens", "stream": False},
        "outage_after_class": config.outage_after_class,
        "request_timeout_s": config.request_timeout_s,
    }


HARDWARE_PROCEDURE = [
    "1. idle GPU snapshot before any server start",
    "2. loaded snapshot after server start + server RSS",
    "3. after each class batch: GPU util/mem, server RSS, /metrics when exported",
    "4. final snapshot after the last request",
]


def _run_class(
    corpus: list[Any], class_name: str, entry: Entry, config: Config, transport: Transport
) -> list[dict[str, Any]]:
    """Every corpus row of one class against one entry; one recorded row each."""
    rows: list[dict[str, Any]] = []
    for case in corpus:
        task = case.task
        if task.task_type != class_name:
            continue
        rendered = render_prompt(task, config.seed)
        body = build_request(entry, rendered, task)
        raw = transport(
            f"{entry.base_url.rstrip('/')}/v1/chat/completions", body, config.request_timeout_s
        )
        outcome = score(task, raw, rendered.expected_answer)
        rows.append(
            {
                "task_id": task.task_id,
                "target_context_tokens": task.context_tokens,
                "expected_output_tokens": task.expected_output_tokens,
                "latency_budget_ms": task.latency_budget_ms,
                "filler_words": rendered.filler_words,
                "form": rendered.form,
                "expected_answer": rendered.expected_answer,
                "http_status": raw.status,
                "latency_ms": round(raw.latency_ms, 1),
                **asdict(outcome),
            }
        )
    return rows


def _inject_outage(
    server: LocalServer, entry: Entry, class_name: str, config: Config
) -> dict[str, Any]:
    """Stop the server, probe (expect refusal), restart — the registry seam's real analog."""
    stopped = server.stop()
    probe = probe_health(entry.base_url, 5.0)
    resumed = server.start(config.ready_timeout_s)
    return {
        "entry": entry.alias,
        "after_class": class_name,
        "at": datetime.now(UTC).isoformat(),
        "stop": stopped,
        "probe_status": probe.status,
        "probe_error": probe.error,
        "probe_latency_ms": round(probe.latency_ms, 1),
        "outcome": classify_outage_probe(probe),
        "restart": resumed,
        "service_resumed": bool(resumed.get("ready")),
    }


def _run_entry(
    entry: Entry, config: Config, transport: Transport, corpus: list[Any], report: dict[str, Any]
) -> dict[str, Any]:
    server: LocalServer | None = None
    start_record: dict[str, Any] = {"managed": False}
    if entry.command:
        log_path = (config.server_log_dir or Path(".")) / f"llama-server-{entry.alias}.log"
        server = LocalServer(entry.command, entry.base_url, log_path)
        start_record = {
            **server.start(config.ready_timeout_s),
            "managed": True,
            "command": entry.command,
            "log": str(log_path),
        }
    entry_report: dict[str, Any] = {
        "alias": entry.alias,
        "base_url": entry.base_url,
        "weights": entry.weights,
        "weights_bytes": entry.weights_bytes,
        "tier_analog": entry.tier_analog,
        "disable_thinking": entry.disable_thinking,
        "server": start_record,
        "classes": {},
    }
    if start_record.get("ready") is False:
        entry_report["error"] = f"server failed to become ready: {start_record}"
        return entry_report
    pids = (server.pid,) if server and server.pid else ()
    snap = lambda stage: hardware_snapshot(stage, config.nvidia_smi, pids, entry.base_url)  # noqa: E731
    entry_report["hardware_loaded"] = snap(f"{entry.alias}:loaded")
    report["hardware"]["snapshots"].append(entry_report["hardware_loaded"])
    entry_report["hardware_per_class"] = {}
    for class_name in CLASS_NAMES:
        rows = _run_class(corpus, class_name, entry, config, transport)
        entry_report["classes"][class_name] = {"aggregate": aggregate(rows), "rows": rows}
        entry_report["hardware_per_class"][class_name] = snap(f"{entry.alias}:after:{class_name}")
        report["hardware"]["snapshots"].append(entry_report["hardware_per_class"][class_name])
        if config.outage_after_class == class_name and server is not None:
            outage = _inject_outage(server, entry, class_name, config)
            report["outages"].append(outage)
            if not outage["service_resumed"]:
                entry_report["error"] = f"server did not resume after outage: {outage['restart']}"
                break
    entry_report["hardware_final"] = snap(f"{entry.alias}:final")
    report["hardware"]["snapshots"].append(entry_report["hardware_final"])
    entry_report["summary"] = summarize_entry(entry_report["classes"])
    if server is not None:
        entry_report["server_stop"] = server.stop()
    return entry_report


def run_experiment(config: Config, transport: Transport = http_transport) -> dict[str, Any]:
    corpus = make_corpus(config.seed, config.k)
    if config.outage_after_class is not None and config.outage_after_class not in CLASS_NAMES:
        raise ValueError(f"--outage-after-class must be one of {CLASS_NAMES}")
    report: dict[str, Any] = {
        "schema": "fleet-routing-real-infra-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "protocol": _protocol_block(config),
        "cost_basis": COST_BASIS,
        "host": cpu_model(),
        "hardware": {"snapshots": [], "procedure": HARDWARE_PROCEDURE},
        "outages": [],
        "entries": {},
    }
    idle = hardware_snapshot("idle", config.nvidia_smi)
    report["hardware"]["snapshots"].append(idle)
    gpus = (idle.get("gpu") or {}).get("gpus") or []
    report["hardware"]["idle_free_mib"] = gpus[0]["memory_free_mib"] if gpus else None
    for entry in config.entries:
        report["entries"][entry.alias] = _run_entry(entry, config, transport, corpus, report)
    report["finished_at"] = datetime.now(UTC).isoformat()
    report["summary"] = {
        alias: {"summary": data.get("summary"), "error": data.get("error")}
        for alias, data in report["entries"].items()
    }
    return report


def offline_plan(config: Config) -> dict[str, Any]:
    """Render the corpus without touching the network (no socket is opened)."""
    corpus = make_corpus(config.seed, config.k)
    per_class: dict[str, Any] = {}
    for class_name in CLASS_NAMES:
        rendered = [
            render_prompt(c.task, config.seed) for c in corpus if c.task.task_type == class_name
        ]
        chars = [m["content"] for r in rendered for m in r.messages]
        per_class[class_name] = {
            "n": len(rendered),
            "target_context_tokens_sum": sum(r.target_context_tokens for r in rendered),
            "filler_words_sum": sum(r.filler_words for r in rendered),
            "rendered_chars_sum": sum(len(c) for c in chars),
            "classification_forms": sorted({r.form for r in rendered if r.form}),
        }
    return {
        "schema": "fleet-routing-real-infra-plan-v1",
        "seed": config.seed,
        "k": config.k,
        "classes": per_class,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--seed", default=CORPUS_SEED)
    parser.add_argument("--k", type=int, default=8, help="tasks per class (pinned: 8)")
    parser.add_argument(
        "--entry",
        action="append",
        default=[],
        help='JSON entry: {"alias","base_url","weights","tier_analog","command":[...],"disable_thinking"}',
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--request-timeout", type=float, default=900.0)
    parser.add_argument("--ready-timeout", type=float, default=900.0)
    parser.add_argument("--outage-after-class", default=None)
    parser.add_argument("--nvidia-smi", default="/usr/lib/wsl/lib/nvidia-smi")
    parser.add_argument("--server-log-dir", type=Path, default=None)
    parser.add_argument("--offline", action="store_true", help="render the plan; open no socket")
    args = parser.parse_args(argv)

    config = Config(
        seed=args.seed,
        k=args.k,
        entries=[Entry.from_json(spec) for spec in args.entry],
        request_timeout_s=args.request_timeout,
        ready_timeout_s=args.ready_timeout,
        outage_after_class=args.outage_after_class,
        nvidia_smi=args.nvidia_smi,
        server_log_dir=args.server_log_dir,
    )
    if args.offline:
        report: dict[str, Any] = offline_plan(config)
    else:
        if not config.entries:
            parser.error("at least one --entry is required unless --offline is given")
        if config.server_log_dir:
            config.server_log_dir.mkdir(parents=True, exist_ok=True)
        report = run_experiment(config)
    text = json.dumps(report, indent=2, sort_keys=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
        print(f"wrote {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
