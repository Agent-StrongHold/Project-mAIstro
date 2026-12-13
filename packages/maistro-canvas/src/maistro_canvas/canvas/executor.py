"""Canvas tool executor — implements the five canvas actions.

Da Vinci and Fabulist agents call this via ToolDispatcher. The executor manages
Canvas-domain job receipts while physical generation is correlated to canonical
Run/NodeRun/Attempt evidence when a canonical execution binding is configured.

The job-execution half of this module (receipts, claims, canonical stage
correlation) is the SPEC-203 execution path and stays authoritative until
#735 converges it; its LayerRecord layer-update surface (variant acceptance
writing ``layers`` rows) is the TRANSITIONAL COMPATIBILITY WINDOW (ADR-045,
#2311): new layer-model work belongs on the AssetInstance path
(``asset_executor``/``asset_tool``) only and cannot regress onto LayerRecord.

Error wrapping contract: raw provider exceptions never surface to callers.
_sanitise_error() strips stack traces and internal details, preserving only a
safe, actionable message.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, TypeVar, cast, runtime_checkable

from maistro.capabilities.binding_store import BindingResolutionError
from maistro.runs.model import RunStatus
from maistro.runs.store import RunIntegrityError
from maistro_canvas.canvas.canonical_execution import (
    CanvasCanonicalExecution,
    canonical_run_id,
    correlate_run,
)
from maistro_canvas.canvas.retry_policy import JobFailureClass, classify_failure
from maistro_canvas.types import (
    _IMAGE_GEN_ACTIONS,
    GenerationJobRecord,
    JobAction,
    JobAlreadyTerminalError,
    JobInProgressError,
    JobNotDoneError,
    JobNotFoundError,
    JobStatus,
    LayerType,
    PromptBlockedError,
    RefineNoSourceError,
    TextLayerNoGenError,
    UnknownModelError,
    VariantIndexOutOfRangeError,
)

if TYPE_CHECKING:
    from maistro_canvas.protocols import CanvasStore, ImageGenClient
    from maistro_canvas.types import CanvasRecord, LayerRecord

logger = logging.getLogger("maistro_canvas.canvas.executor")

_ACTIVE_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING})
_TERMINAL_STATUSES = frozenset({JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED})
_T = TypeVar("_T")

#: Monotonic deadline of the runner-claimed job currently executing, if bounded.
_JOB_DEADLINE: ContextVar[float | None] = ContextVar("canvas_job_deadline", default=None)


@runtime_checkable
class _WardenProtocol(Protocol):
    """Prompt-safety dependency of admission — a structural contract, not an
    implementation (#2647).

    Never instantiated: production wires `WardenPromptScan`
    (maistro_server.canvas_runtime) over the canonical Warden detector through
    `composition.build_canvas_runtime`; tests wire fakes. The `...` body is the
    Protocol convention — signature documentation whose code never runs, the
    same shape as `composition.CanvasWarden`, which the #2628 dead-end sweep
    correctly excluded. An object satisfies this contract structurally, by
    having the method — no subclassing, no registration.
    """

    async def scan_prompt(self, prompt: str) -> str: ...


@runtime_checkable
class _ModelRegistryProtocol(Protocol):
    """Model-admission dependency of the executor — a structural contract,
    not an implementation (#2647).

    Never instantiated: production wires `GatewayModelRegistry`
    (maistro_server.canvas_runtime), which answers `is_registered` from the
    gateway's model list and `get_default_draft` from
    `MAISTRO_CANVAS_DEFAULT_DRAFT_MODEL` (fail-closed when unset), through
    `composition.build_canvas_runtime`; tests wire fakes. Same Protocol
    convention as `composition.CanvasModelRegistry`.
    """

    def is_registered(self, model_id: str) -> bool: ...

    def get_default_draft(self) -> str: ...


def _admission_fingerprint(
    *,
    action: str,
    model_id: str,
    prompt: str,
    canvas_id: str,
    layer_id: str,
    count: int,
    seed: int | None,
    negative_prompt: str,
    region: str,
    strength: float,
) -> tuple[object, ...]:
    """The comparable identity of one generation request's client-meaningful inputs.

    Used at every point an idempotency key can resolve to an existing job
    instead of admitting a new one: an in-flight (active) job returned early
    before canonical admission is even attempted, and a durable terminal
    receipt read back after it. Both must reject a same-key retry whose
    inputs changed rather than silently answering it with someone else's
    result -- the same requirement, so one fingerprint shape answers both.
    """
    return (
        action,
        model_id,
        prompt,
        canvas_id,
        layer_id,
        count,
        seed,
        negative_prompt,
        region,
        strength,
    )


def _job_fingerprint(job: GenerationJobRecord) -> tuple[object, ...]:
    """The same fingerprint shape, read back off an already-admitted job."""
    params = job.params
    return _admission_fingerprint(
        action=job.action,
        model_id=job.model_id,
        prompt=job.prompt,
        canvas_id=job.canvas_id,
        layer_id=job.layer_id,
        count=params.get("count", 1),
        seed=params.get("seed"),
        negative_prompt=params.get("negative_prompt", ""),
        region=params.get("region", "full"),
        strength=params.get("strength", 0.6),
    )


class PreclassifiedJobFailure(RuntimeError):
    """A job failure whose message was written by Canvas itself and is user-safe.

    ``_sanitise_error`` exists to strip raw provider bodies; a failure Canvas
    raises about its *own* machinery (a worker lease that expired, an
    execution that ran past its bound) carries no provider text, and folding
    it into the generic "provider error" message would misreport worker loss
    as a provider fault (Codex #1535). Only construct this with a fixed,
    caller-authored message -- never with provider or user data.
    """


def _failure_message(cls: JobFailureClass) -> str:
    """The user-safe message for a failure class — the single keyword match in
    ``classify_failure`` decides the class, so a message and a retry decision
    can never disagree about what kind of failure a job suffered."""
    if cls is JobFailureClass.RATE_LIMITED:
        return "Generation failed: rate limit reached. Try again in a moment."
    if cls is JobFailureClass.UNAVAILABLE:
        return "Generation failed: provider service temporarily unavailable."
    if cls is JobFailureClass.AUTH:
        return "Generation failed: provider authentication error."
    if cls is JobFailureClass.TIMEOUT:
        return "Generation failed: provider request timed out."
    return "Generation failed: provider error. Please try again."


def _sanitise_error(exc: Exception) -> str:
    """Return a safe error message — strips stack traces and raw provider bodies."""
    if isinstance(exc, PreclassifiedJobFailure):
        return str(exc)
    if isinstance(exc, BindingResolutionError):
        # A Binding that cannot authorize the executing Run's scope (#2464) is
        # governed-boundary machinery, not a provider fault: folding it into
        # the generic "provider error" message would misreport an authorization
        # refusal as a provider outage (the same reason PreclassifiedJobFailure
        # exists). The fixed message carries no provider or user data — not
        # even the scope ids. classify_failure sees no auth keyword, so the
        # refusal stays retryable: on a shared receipt queue, the runner that
        # owns the Run's scope can still win a later claim.
        return (
            "Generation refused: the image Binding is not authorized for this "
            "Run's Workspace/Project scope."
        )
    if isinstance(exc, TimeoutError):
        # Includes the canonical Runtime's RuntimeDeadlineExceeded, whose text
        # is an execution id rather than anything the keyword match can see.
        return _failure_message(JobFailureClass.TIMEOUT)
    return _failure_message(classify_failure(exc))


class CanvasExecutor:
    """Manages Canvas generation receipts and their physical execution.

    ``canonical_execution`` is a scope-bound adapter supplied by production
    composition after authorization. Direct ``run_job`` remains a compatibility
    surface for tests/CLI when no binding exists, but the background runner and
    shipped generation route require a canonical binding before provider work.
    """

    def __init__(
        self,
        *,
        store: CanvasStore,
        image_client: ImageGenClient,
        model_registry: _ModelRegistryProtocol,
        warden: _WardenProtocol,
        canonical_execution: CanvasCanonicalExecution | None = None,
        execution_timeout_s: float | None = None,
    ) -> None:
        if execution_timeout_s is not None and execution_timeout_s <= 0:
            raise ValueError("execution_timeout_s must be positive")
        self._store = store
        self._image_client = image_client
        self._model_registry = model_registry
        self._warden = warden
        self._canonical_execution = canonical_execution
        self._execution_timeout_s = execution_timeout_s
        self._layer_locks: dict[str, asyncio.Lock] = {}

    @property
    def canonical_enabled(self) -> bool:
        """Whether this executor can admit and execute canonical Canvas Runs."""
        return self._canonical_execution is not None

    def _layer_lock(self, layer_id: str) -> asyncio.Lock:
        if layer_id not in self._layer_locks:
            self._layer_locks[layer_id] = asyncio.Lock()
        return self._layer_locks[layer_id]

    async def start_job(
        self,
        *,
        canvas_id: str,
        layer_id: str,
        org_id: str,
        action: str,
        model_id: str | None = None,
        prompt: str = "",
        count: int = 1,
        seed: int | None = None,
        negative_prompt: str = "",
        region: str = "full",
        strength: float = 0.6,
        actor_principal_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> GenerationJobRecord:
        """Validate preconditions and enqueue a Canvas-domain generation receipt.

        ``org_id`` is the authenticated request's scope (#857): every store
        read here predicates on it, and the persisted receipt carries it so
        the background runner re-resolves the same scope rather than a global
        one. When canonical execution is configured, admission happens only
        after all Canvas preconditions have passed and before the receipt is
        persisted, so the durable receipt can carry its canonical Run id in
        the existing JSON ``params`` column without a schema migration.
        """
        async with self._layer_lock(layer_id):
            return await self._start_job_locked(
                canvas_id=canvas_id,
                layer_id=layer_id,
                org_id=org_id,
                action=action,
                model_id=model_id,
                prompt=prompt,
                count=count,
                seed=seed,
                negative_prompt=negative_prompt,
                region=region,
                strength=strength,
                actor_principal_id=actor_principal_id,
                idempotency_key=idempotency_key,
            )

    async def _start_job_locked(  # noqa: C901 - admission preconditions are intentionally explicit
        self,
        *,
        canvas_id: str,
        layer_id: str,
        org_id: str,
        action: str,
        model_id: str | None,
        prompt: str,
        count: int,
        seed: int | None,
        negative_prompt: str,
        region: str,
        strength: float,
        actor_principal_id: str | None,
        idempotency_key: str | None,
    ) -> GenerationJobRecord:
        layer = await self._store.get_layer(layer_id, org_id=org_id)
        if layer is None:
            from maistro_canvas.types import LayerNotFoundError

            raise LayerNotFoundError(f"layer {layer_id!r} not found")

        if layer.layer_type == LayerType.TEXT and action in _IMAGE_GEN_ACTIONS:
            raise TextLayerNoGenError(f"layer_type='text' does not support action={action!r}")

        resolved_model = model_id or self._model_registry.get_default_draft()
        if not self._model_registry.is_registered(resolved_model):
            raise UnknownModelError(f"model {resolved_model!r} is not registered")

        if prompt:
            verdict = await self._warden.scan_prompt(prompt)
            if verdict == "BLOCK":
                raise PromptBlockedError("prompt blocked by safety policy")

        if action == JobAction.REFINE and not layer.image_path:
            raise RefineNoSourceError(f"layer {layer_id!r} has no image_path; cannot refine")

        # An idempotency key gives a retry a durable operation identity. Without
        # one, each request intentionally remains a new generation.
        operation_id = idempotency_key.strip() if idempotency_key is not None else None
        if operation_id == "":
            operation_id = None
        requested_fingerprint = _admission_fingerprint(
            action=action,
            model_id=resolved_model,
            prompt=prompt,
            canvas_id=canvas_id,
            layer_id=layer_id,
            count=count,
            seed=seed,
            negative_prompt=negative_prompt,
            region=region,
            strength=strength,
        )
        active = await self._store.active_job_for_layer(layer_id, org_id=org_id)
        if active is not None:
            if (
                operation_id is not None
                and active.params.get("canvas_operation_id") == operation_id
            ):
                # A same-key retry of a still-pending/running operation must be
                # rejected the same way a terminal retry with changed inputs
                # already is -- otherwise whether a payload mismatch is caught
                # depends on how fast the first attempt finishes.
                if _job_fingerprint(active) != requested_fingerprint:
                    raise RunIntegrityError(
                        f"Canvas operation {operation_id!r} was retried with different inputs"
                    )
                return active
            raise JobInProgressError(
                f"layer {layer_id!r} already has an active job ({active.id!r})"
            )

        job_id = (
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"maistro-canvas:{org_id}:{operation_id}"))
            if operation_id is not None
            else str(uuid.uuid4())
        )
        job = GenerationJobRecord(
            id=job_id,
            layer_id=layer_id,
            canvas_id=canvas_id,
            action=action,
            status=JobStatus.PENDING,
            model_id=resolved_model,
            prompt=prompt,
            params={
                "count": count,
                "seed": seed,
                "negative_prompt": negative_prompt,
                "region": region,
                "strength": strength,
            },
            org_id=org_id,
        )
        if operation_id is not None:
            job.params["canvas_operation_id"] = operation_id

        if self._canonical_execution is None:
            return await self._store.create_job(job, org_id=org_id)

        # A deterministic job_id names an idempotent retry before canonical
        # admission is even attempted: if the durable receipt already exists
        # (the common terminal-retry case, or a concurrent admitter that won
        # the race between this lookup and admission), validate and return it
        # directly rather than admitting a Run that would then be orphaned --
        # correlated to nothing, while the returned receipt still names the
        # original Run.
        if operation_id is not None:
            existing = await self._store.get_job(job.id, org_id=org_id)
            if existing is not None:
                if _job_fingerprint(existing) != requested_fingerprint:
                    raise RunIntegrityError(
                        f"Canvas operation {operation_id!r} was retried with different inputs"
                    )
                return existing

        receipt = {
            "action": job.action,
            "model_id": job.model_id,
            "prompt": job.prompt,
            "params": dict(job.params),
            "canvas_id": canvas_id,
            "layer_id": layer_id,
            "org_id": org_id,
        }
        run_id = await self._canonical_execution.admit(
            job_id=job.id,
            canvas_id=canvas_id,
            layer_id=layer_id,
            action=action,
            actor_principal_id=actor_principal_id,
            operation_id=operation_id,
            receipt=receipt,
        )
        correlate_run(job.params, run_id)
        # A retry after process death may have a receipt already. Returning that
        # durable projection is idempotent and avoids a second insert.
        existing = await self._store.get_job(job.id, org_id=org_id)
        if existing is not None:
            return existing
        return await self._store.create_job(job, org_id=org_id)

    async def reconcile_admissions(self) -> list[GenerationJobRecord]:
        """Repair missing/lagging receipt projections from canonical Runs."""
        if self._canonical_execution is None:
            return []
        return await self._canonical_execution.reconcile_admissions(self._store)

    async def run_job(self, job_id: str, *, org_id: str) -> GenerationJobRecord:
        """Execute a pending job synchronously (compatibility path for tests/CLI)."""
        job = await self._store.get_job(job_id, org_id=org_id)
        if job is None:
            raise JobNotFoundError(f"job {job_id!r} not found")
        if job.status != JobStatus.PENDING:
            logger.warning("run_job called on non-pending job %s (status=%s)", job_id, job.status)
            return job

        job.status = JobStatus.RUNNING
        job.started_at = datetime.now(UTC)
        await self._store.update_job(job, org_id=org_id)

        try:
            result_paths = await self._execute_action(job)
            job.status = JobStatus.DONE
            job.result_paths = result_paths
            job.completed_at = datetime.now(UTC)
            logger.info("Job %s done: %d paths", job_id, len(result_paths))
        except Exception as exc:
            job.error_message = await self.fail_job_execution(job, exc)
            job.status = JobStatus.FAILED
            job.completed_at = datetime.now(UTC)
            logger.warning("Job %s failed: %s", job_id, exc)

        return await self._store.update_job(job, org_id=org_id)

    async def _execute_claimed(self, job: GenerationJobRecord) -> None:
        """Execute one runner-claimed job with correlation integrity checks.

        Scope rides the receipt (#857): a job claimed off the queue executes
        under the org it was admitted in — the record, not the worker, is the
        authority — and every store read below predicates on it. A claimed
        receipt carrying no scope (a legacy row) is refused rather than
        executed globally.

        ``execution_timeout_s`` bounds the whole claimed job: every provider
        stage runs under the time left, enforced where the work runs (the
        canonical Runtime, or ``asyncio.timeout`` on the compatibility path),
        so a stalled call ends as a retryable timeout.
        """
        deadline = (
            time.monotonic() + self._execution_timeout_s
            if self._execution_timeout_s is not None
            else None
        )
        token = _JOB_DEADLINE.set(deadline)
        try:
            await self._execute_claimed_within_deadline(job)
        finally:
            _JOB_DEADLINE.reset(token)

    async def _execute_claimed_within_deadline(self, job: GenerationJobRecord) -> None:
        if not job.org_id:
            raise RuntimeError(
                f"Canvas job {job.id!r} was claimed with no org scope; refusing to execute globally"
            )
        run_id = canonical_run_id(job.params)
        if run_id is None and self._canonical_execution is None:
            # Compatibility-only direct call. CanvasJobRunner rejects a real
            # CanvasExecutor with canonical_enabled=False before it claims work.
            job.result_paths = await self._execute_action(job)
            return
        if run_id is None:
            raise RuntimeError(
                f"Canvas job {job.id!r} has canonical execution configured but no Run correlation"
            )
        if self._canonical_execution is None:
            raise RuntimeError(
                f"Canvas job {job.id!r} names canonical Run {run_id!r} but no adapter is bound"
            )
        job.result_paths = await self._execute_action(job)

    async def fail_job_execution(self, job: GenerationJobRecord, exc: Exception) -> str:
        """Sanitize a terminal provider error and reconcile its canonical Run.

        The Run is terminalized FAILED unless it had already committed a
        different winner (a user cancel whose canonical leg landed while its
        receipt write had not — #2820). In that case the receipt is projected
        onto the winner's terminal state here, through the same table
        ``cancel_job`` and admission recovery use, so the caller's own fenced
        terminal write is refused behind the projection instead of relabelling
        a cancelled receipt as failed.
        """
        safe_error = _sanitise_error(exc)
        run_id = canonical_run_id(job.params)
        if run_id is not None:
            if self._canonical_execution is None:
                raise RuntimeError(
                    f"Canvas job {job.id!r} names canonical Run {run_id!r} but no adapter is bound"
                )
            winner = await self._canonical_execution.fail(run_id, safe_error)
            if winner not in {RunStatus.FAILED, RunStatus.TIMED_OUT}:
                # A different canonical winner committed while the receipt
                # lagged. The receipt follows the winner — not the lease
                # expiry or provider failure this call was told about.
                await self._canonical_execution.project_receipt(job, self._store)
        return safe_error

    async def _execute_action(self, job: GenerationJobRecord) -> list[str]:
        """Dispatch to the correct image-gen action; return signed URL list."""
        canvas = await self._store.get_canvas(job.canvas_id, org_id=job.org_id)
        if canvas is None:
            from maistro_canvas.types import CanvasNotFoundError

            raise CanvasNotFoundError(f"canvas {job.canvas_id!r} not found")

        if job.action == JobAction.GENERATE:
            return await self._execute_generate(job, canvas)
        if job.action == JobAction.REFINE:
            return await self._execute_refine(job)
        if job.action == JobAction.REFERENCE:
            return await self._execute_reference(job, canvas)

        msg = f"action {job.action!r} is not an image-gen action"
        raise ValueError(msg)

    async def _execute_stage(
        self,
        job: GenerationJobRecord,
        stage: str,
        operation: Callable[[], Awaitable[_T]],
    ) -> _T:
        run_id = canonical_run_id(job.params)
        deadline = _JOB_DEADLINE.get()
        timeout_s: float | None = None
        if deadline is not None:
            timeout_s = deadline - time.monotonic()
            if timeout_s <= 0:
                raise TimeoutError(f"Canvas job {job.id!r} exhausted its execution time limit")
        if run_id is None:
            if self._canonical_execution is not None:
                raise RuntimeError(
                    f"Canvas job {job.id!r} has canonical execution configured but no Run correlation"
                )
            # Compatibility-only direct path. CanvasJobRunner checks
            # canonical_enabled before claim, so shipped background execution
            # cannot silently bypass canonical evidence.
            async with asyncio.timeout(timeout_s):
                return await operation()
        if self._canonical_execution is None:
            raise RuntimeError(
                f"Canvas job {job.id!r} names canonical Run {run_id!r} but no adapter is bound"
            )

        async def _sanitised_operation() -> _T:
            try:
                return await operation()
            except Exception as exc:
                # Canonical Attempt evidence is durable and inspectable, so it
                # must receive the same safe message as the receipt — including
                # the Binding-scope refusal `_sanitise_error` names as such.
                raise RuntimeError(_sanitise_error(exc)) from None

        return await self._canonical_execution.execute_stage(
            run_id, stage, _sanitised_operation, timeout_s=timeout_s
        )

    async def _execute_generate(self, job: GenerationJobRecord, canvas: CanvasRecord) -> list[str]:
        params = job.params
        count = int(params.get("count", 1))
        seed = params.get("seed")
        negative_prompt = str(params.get("negative_prompt", ""))

        async def _generate() -> list[str]:
            images = await self._image_client.generate(
                model_id=job.model_id,
                prompt=job.prompt,
                width=canvas.width,
                height=canvas.height,
                count=count,
                seed=seed,
                negative_prompt=negative_prompt,
            )
            paths = [img.url for img in images if img.url]
            if not paths:
                raise ValueError("Provider returned no usable image URLs (IMAGE_DECODE_ERROR)")
            if len(paths) != count:
                logger.warning(
                    "Expected %d images, got %d valid URLs for job %s",
                    count,
                    len(paths),
                    job.id,
                )
            return paths

        return await self._execute_stage(job, "generate", _generate)

    async def _execute_refine(self, job: GenerationJobRecord) -> list[str]:
        params = job.params
        layer = await self._store.get_layer(job.layer_id, org_id=job.org_id)
        if layer is None:
            from maistro_canvas.types import RefineNoSourceError

            raise RefineNoSourceError("source image no longer available")
        source_image_url = layer.image_path
        if not source_image_url:
            from maistro_canvas.types import RefineNoSourceError

            raise RefineNoSourceError("source image no longer available")

        async def _refine() -> list[str]:
            refined = await self._image_client.refine(
                model_id=job.model_id,
                source_url=source_image_url,
                prompt=job.prompt,
                region=str(params.get("region", "full")),
                strength=float(params.get("strength", 0.6)),
            )
            return [refined.url] if refined.url else []

        return await self._execute_stage(job, "refine", _refine)

    async def _execute_reference(self, job: GenerationJobRecord, canvas: CanvasRecord) -> list[str]:
        seed = job.params.get("seed")

        async def _hero() -> list[str]:
            hero_list = await self._image_client.generate(
                model_id=job.model_id,
                prompt=job.prompt + " front view, isolated on white background",
                width=canvas.width,
                height=canvas.height,
                count=1,
                seed=seed,
            )
            hero_url = hero_list[0].url if hero_list else ""
            return [hero_url] if hero_url else []

        hero_paths = await self._execute_stage(job, "reference.hero", _hero)
        if not hero_paths:
            return []
        hero_url = hero_paths[0]
        paths = [hero_url]
        for stage, angle in (
            ("reference.side", "side view"),
            ("reference.back", "back view"),
            ("reference.three-quarter", "3/4 view"),
        ):

            async def _view(angle: str = angle) -> list[str]:
                view = await self._image_client.refine(
                    model_id=job.model_id,
                    source_url=hero_url,
                    prompt=f"{job.prompt} {angle}, isolated on white background",
                    region="full",
                    strength=0.7,
                )
                return [view.url] if view.url else []

            view_paths = await self._execute_stage(job, stage, _view)
            paths.extend(view_paths)
        return paths

    async def accept_variant(
        self,
        job_id: str,
        variant_index: int,
        *,
        org_id: str,
    ) -> tuple[GenerationJobRecord, LayerRecord]:
        """Accept a generated variant: update layer.image_path atomically."""
        job = await self._store.get_job(job_id, org_id=org_id)
        if job is None:
            raise JobNotFoundError(f"job {job_id!r} not found")

        if job.status != JobStatus.DONE:
            raise JobNotDoneError(
                f"job {job_id!r} is in status={job.status!r}; must be 'done' to accept"
            )

        if variant_index < 0 or variant_index >= len(job.result_paths):
            raise VariantIndexOutOfRangeError(
                f"variant_index={variant_index} out of range [0, {len(job.result_paths) - 1}]"
            )

        layer = await self._store.get_layer(job.layer_id, org_id=org_id)
        if layer is None:
            from maistro_canvas.types import LayerNotFoundError

            raise LayerNotFoundError(f"layer {job.layer_id!r} not found")

        layer.image_path = job.result_paths[variant_index]
        layer.updated_at = datetime.now(UTC)
        updated_layer = await self._store.update_layer(layer, org_id=org_id)

        job.selected_index = variant_index
        updated_job = await self._store.update_job(job, org_id=org_id)

        canvas = await self._store.get_canvas(job.canvas_id, org_id=org_id)
        if canvas is not None:
            canvas.updated_at = datetime.now(UTC)
            await self._store.update_canvas(canvas, org_id=org_id)

        return updated_job, updated_layer

    async def cancel_job(self, job_id: str, *, org_id: str) -> GenerationJobRecord:
        """Cancel a pending or running Canvas receipt and its canonical execution.

        A receipt whose bound canonical Run already terminalized (the worker
        completed or failed it while the receipt lagged) adopts the Run's
        terminal state instead of being relabelled CANCELLED over it (#735).
        """
        job = await self._store.get_job(job_id, org_id=org_id)
        if job is None:
            raise JobNotFoundError(f"job {job_id!r} not found")

        if job.is_terminal():
            raise JobAlreadyTerminalError(
                f"job {job_id!r} is already in terminal status={job.status!r}"
            )

        run_id = canonical_run_id(job.params)
        if run_id is not None:
            if self._canonical_execution is None:
                raise RuntimeError(
                    f"Canvas job {job.id!r} names canonical Run {run_id!r} but no adapter is bound"
                )
            # A Run that already terminalized outranks this request: cancel()
            # would be a durable no-op on it, and relabelling the receipt
            # CANCELLED over completed/failed canonical work is the #735
            # defect. Adopt the Run's terminal state through the same table
            # reconciliation uses.
            projected = await self._canonical_execution.project_receipt(job, self._store)
            if projected is not None:
                return cast(GenerationJobRecord, projected)
            # Live Run: receive the cancel durably, then keep the receipt's
            # own CANCELLED disposition — unless a different canonical winner
            # committed while this cancel was in flight (the reaper's terminal
            # failure landing inside this window, #2820's opposite
            # interleaving): then the receipt adopts the winner instead of
            # relabelling itself CANCELLED over committed canonical truth.
            winner = await self._canonical_execution.cancel(run_id)
            if winner is not RunStatus.CANCELLED:
                adopted = await self._canonical_execution.project_receipt(job, self._store)
                if adopted is not None:
                    return cast(GenerationJobRecord, adopted)
        job.status = JobStatus.CANCELLED
        job.completed_at = datetime.now(UTC)
        return await self._store.update_job(job, org_id=org_id)
