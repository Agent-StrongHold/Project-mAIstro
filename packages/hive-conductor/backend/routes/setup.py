"""Setup wizard API — persists to SQLite, creates admin + user accounts."""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from maistro.config.first_run import (  # pyright: ignore[reportMissingImports]
    DEFAULT_ADMIN_USERNAME,
    DEFAULT_CONDUCTOR_NAME,
    DEFAULT_DAILY_DRIVER_USERNAME,
    DEFAULT_DEFAULT_MODEL,
    DEFAULT_HARDWARE_PRESET,
)
from maistro.security.passwords import (  # pyright: ignore[reportMissingImports]
    validate_password as validate_canonical_password,
)

router = APIRouter(tags=["setup"])

logger = logging.getLogger("hive.setup")

_SETUP_KEY = "__hive_setup__"
#: The first-run *claim*, taken before any account exists (#313). Insert-only
#: in the same store as the config record, so which of two concurrent
#: first-run attempts is the one that provisions is decided by a conflict-safe
#: insert rather than by which request writes the admin hash last.
_SETUP_CLAIM_KEY = "__hive_setup_claim__"
#: Serialises the claim-check-then-claim sequence inside this process; the
#: durable conflict rule covers writers that are not this process.
_SETUP_LOCK = threading.Lock()
_SEED_VAULT_KEY = "CONDUCTOR_SEED_MNEMONIC"

# Least-privilege permissions assigned to the daily account created at setup.
# Protected operations still require explicit password-backed /auth/elevate;
# assignment only makes that elevation possible. DAG authoring/optimization is
# a normal daily-user workflow, while broader configuration/infrastructure
# permissions remain admin-only until a dedicated grant-management surface is
# introduced.
_DEFAULT_DAILY_USER_PERMISSIONS = ["dags.write"]


class SetupRollbackError(RuntimeError):
    """Setup could not safely release accounts after a later failure."""


def _rollback_setup_accounts(accounts: list[Any]) -> None:
    """Release setup accounts only through the canonical claim transaction."""
    from services import username_registry

    try:
        username_registry.rollback_users(accounts)
    except Exception as exc:
        logger.error("setup account rollback failed; preserving the setup claim: %s", exc)
        raise SetupRollbackError("setup accounts require operator reconciliation") from exc


def _vault_paths() -> tuple[str, str]:
    from config import get_settings

    s = get_settings()
    data_dir = Path(s.conductor_data_dir).expanduser()
    vault_path = s.conductor_vault_path or str(data_dir / "secrets.age")
    identity_path = s.conductor_identity_path or str(data_dir / "admin.key")
    return vault_path, identity_path


def _init_vault_best_effort() -> bool:
    """Provision the age vault at first run so vault-first secret resolution
    is live from day one. Best-effort: a host without the age toolchain gets
    a loud log line and `vault_initialized: false` in the setup config, not a
    failed setup."""
    try:
        from maistro.vault import init_vault  # pyright: ignore[reportMissingImports]

        vault_path, identity_path = _vault_paths()
        init_vault(vault_path, identity_path)
        return True
    except Exception as exc:
        # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure -- logs the failure reason only, never secret values
        logger.warning("vault not initialized at setup (secrets stay env-based): %s", exc)
        return False


def _persist_identity_root(mnemonic_words: list[str]) -> bool:
    """Store the seed mnemonic encrypted in the vault BEFORE it is zeroed.

    Without this the runtime has no private root after the response is sent
    (ADR-021 signing), unless the operator re-enters the once-shown mnemonic.
    """
    try:
        from maistro.vault import Vault, init_vault  # pyright: ignore[reportMissingImports]

        vault_path, identity_path = _vault_paths()
        init_vault(vault_path, identity_path)
        Vault(vault_path=vault_path, identity_path=identity_path).add(
            _SEED_VAULT_KEY, " ".join(mnemonic_words)
        )
        return True
    except Exception as exc:
        logger.warning(
            "identity root NOT persisted to vault — the once-shown mnemonic is the only copy: %s",
            exc,
        )
        return False


def _get_kv() -> Any:
    import stores

    return stores.sessions if stores.sessions._persisted else None


def _flush_setup_marker(config: dict[str, Any]) -> None:
    """Drain and read back the setup marker before reporting success.

    ``JsonStore.__setitem__`` enqueues writes on SQLite, so the in-memory
    marker can appear complete while a crash still loses it. That would let a
    restart retry setup and overwrite the first owner's credentials. A flush
    alone is not an acknowledgement because the writer can fail or time out
    silently; the marker must be read back from the authoritative store as
    well. On PostgreSQL, ``put_raw`` commits synchronously before returning,
    so read-back comparison (order-independent for JSONB keys) is the
    acknowledgement boundary.
    """
    import stores

    persisted = getattr(stores.sessions, "_persisted", None)
    if persisted is None:
        return
    read_raw = getattr(persisted, "get_raw", None)
    if getattr(persisted, "backend_kind", None) == "postgres":
        if not callable(read_raw):
            raise RuntimeError("persisted setup marker has no acknowledgement boundary")
    else:
        state = getattr(persisted, "_state", None)
        flush = getattr(state, "flush", None)
        if not callable(flush) or not callable(read_raw):
            raise RuntimeError("persisted setup marker has no acknowledgement boundary")
        flush(timeout=10.0)
    expected = json.dumps(config, default=str)
    observed = read_raw("sessions", _SETUP_KEY)
    if observed == expected:
        return
    if isinstance(observed, str):
        try:
            if json.loads(observed) == json.loads(expected):
                return
        except (TypeError, json.JSONDecodeError):
            pass
    raise RuntimeError("persisted setup marker was not acknowledged")


def _is_setup_complete() -> bool:
    """True once first-run setup has begun or finished and cannot re-run.

    In a persisted deployment the signals are the records setup itself writes:
    the claim (a first-run attempt is underway — a concurrent second attempt
    must not also mint accounts) and the config record (setup finished). Any
    account is also terminal evidence: if account writes landed but a later
    setup marker write was lost, allowing an unauthenticated retry would let an
    attacker replace the first credentials after restart. An unpersisted run
    has no durable marker to read, so any account at all is likewise the only
    "setup happened" signal this process can see. This is deliberately
    fail-closed after partial initialization; a failed attempt with no account
    remains retryable.

    Scope, versus the other two "first-run state" notions (#443): this answers
    "may the one-shot provisioning endpoint / wizard still run at all" — the
    authority the SPA AuthGuard, ``GET /v1/setup/status`` (install.sh probes
    the same route), and the ``/complete`` guard all consume. The setup
    checklist (``routes/setup_checklist.py``) answers a different question —
    which *post*-provisioning onboarding steps remain for the now-authenticated
    operator — and is unreachable until this has gone terminal.
    """
    import stores

    if _get_kv() is not None:
        return (
            _SETUP_KEY in stores.sessions
            or _SETUP_CLAIM_KEY in stores.sessions
            or len(stores.users) > 0
        )
    if _SETUP_KEY in stores.sessions or _SETUP_CLAIM_KEY in stores.sessions:
        return True
    return len(stores.users) > 0


@router.get("/status")
def setup_status() -> dict[str, Any]:
    """The unauthenticated bootstrap probe.

    Says two things only: whether setup still needs doing, and the active
    registration *mode* (so the login surface can stop offering a signup form
    the policy would refuse). The setup config itself — which carries the
    admin and daily-account usernames and the operator's DID — stopped being
    returned here with #313: it was account enumeration served to strangers,
    and nothing in the product read it from this route. The wizard gets its
    one-time copy from `/complete`'s response instead.
    """
    from services import registration_policy

    return {
        "setup_complete": _is_setup_complete(),
        "registration": registration_policy.public_view(),
    }


@router.get("/questions")
def setup_questions() -> dict[str, Any]:
    """The first-run question declaration, for wizard seeding (#443 AC-1).

    Serves ``maistro.config.first_run.FIRST_RUN_QUESTIONS`` — the same
    declarations the terminal wizard reads directly — so the SPA wizard seeds
    its state (labels, defaults, required flags) instead of restating them.
    Public like the rest of ``/v1/setup``: it carries question metadata only,
    never credentials or answers.
    """
    from maistro.config.first_run import (
        FIRST_RUN_QUESTIONS,  # pyright: ignore[reportMissingImports]
    )

    return {
        "kind": "first_run_questions",
        "questions": {key: q.model_dump() for key, q in FIRST_RUN_QUESTIONS.items()},
    }


class SetupCompleteBody(BaseModel):
    """Validated payload for the one-shot first-run provisioning endpoint.

    Field defaults are read from ``maistro.config.first_run`` — the one
    declaration of the first-run questions that the terminal wizard and the
    SPA wizard (via ``GET /v1/setup/questions``) also read (#443). This model
    never restates a default: identical answers must produce an identical
    payload whichever path collected them, defaults included.
    """

    model_config = ConfigDict(extra="ignore")

    hardware_preset: str = DEFAULT_HARDWARE_PRESET
    admin_username: str = DEFAULT_ADMIN_USERNAME
    admin_password: str
    user_username: str = DEFAULT_DAILY_DRIVER_USERNAME
    user_password: str
    optional_modules: list[str] = Field(default_factory=list)
    conductor_name: str = DEFAULT_CONDUCTOR_NAME
    default_model: str | None = DEFAULT_DEFAULT_MODEL
    # #287: set by the Setup wizard's final gateway preflight. Absent (None)
    # means the caller predates the field and made no claim; an explicit
    # "unverified" must be preserved as-is, never silently upgraded.
    model_availability: Literal["verified", "unverified"] | None = None

    @field_validator("hardware_preset")
    @classmethod
    def validate_hardware_preset(cls, value: str) -> str:
        if not value:
            raise ValueError("hardware_preset required")
        return value

    @field_validator("admin_username", "user_username")
    @classmethod
    def validate_usernames_present(cls, value: str) -> str:
        """Blank names are refused, not defaulted.

        A collector that cannot ask (or dropped the field) must omit the key
        and let the declaration default apply; sending an empty string would
        otherwise provision an account with an empty username (#443 DOD-1).
        """
        if not value.strip():
            raise ValueError("username must not be blank")
        return value

    @field_validator("admin_password", "user_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_canonical_password(value)

    @model_validator(mode="after")
    def validate_usernames_differ(self) -> SetupCompleteBody:
        """Reject identical admin/user usernames before either account is written.

        `stores.users` now enforces username uniqueness (#1248), so an admin
        write followed by a same-username user write would fail mid-setup:
        the admin account already exists, so the durable setup claim is
        retained (setup cannot be an unauthenticated do-over after an account
        landed), yet the response is a 500 and the operator has no way to
        retry. Catching this here, before `_provision_first_run` writes
        anything, keeps that failure mode from being reachable at all (Codex
        review, PR #1528).
        """
        if self.admin_username.casefold() == self.user_username.casefold():
            raise ValueError("admin_username and user_username must differ")
        return self


def _validate_direct_setup_body(body: object) -> SetupCompleteBody:
    """Validate direct Python calls too; HTTP calls are validated by FastAPI.

    A few internal callers invoke the route function directly in tests. Keep
    those calls on exactly the same Pydantic path instead of allowing a dict
    compatibility path to bypass credential validation.
    """
    try:
        return SetupCompleteBody.model_validate(body)
    except ValidationError as exc:
        missing = [
            str(error["loc"][0])
            for error in exc.errors()
            if error.get("type") == "missing" and error.get("loc")
        ]
        if len(missing) == 1:
            raise HTTPException(status_code=422, detail=f"{missing[0]} required") from exc
        raise HTTPException(status_code=422, detail=exc.errors()) from exc


def _maybe_generate_identity(
    modules: list[str],
) -> tuple[str | None, list[str] | None, bool]:
    """Generate the ConductorSeed identity root when requested.

    Returns (did, mnemonic_words, persisted). The operator asked for a crypto
    identity root, and this runs BEFORE any account is created: completing
    setup without the mnemonic would lock the one-shot endpoint behind its
    409 guard with no later provisioning step, so a missing `identity` extra
    fails the whole request instead. The operator repairs the dependency and
    retries, or deselects the module.

    The seed is persisted encrypted (vault) BEFORE zero() — the once-shown
    mnemonic is the recovery path, not the only copy. `persisted` reports
    whether that succeeded.
    """
    if "crypto_identity" not in modules:
        return None, None, False
    try:
        from maistro.identity import ConductorSeed  # pyright: ignore[reportMissingImports]

        # The identity extra can also raise lazily at generate() time (the
        # module imports without bip_utils and defers the error) — keep
        # generation inside the same guard so both failure shapes abort setup.
        seed = ConductorSeed.generate()
    except ImportError as exc:
        logger.error("crypto_identity requested but maistro.identity is unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail=(
                "crypto_identity was requested but the identity runtime is not "
                "installed (maistro-core[identity]). Install it and retry setup, "
                "or deselect the crypto identity module. No accounts were created. "
                f"Underlying error: {exc}"
            ),
        ) from exc
    user_did = seed.did_key()
    mnemonic = seed.mnemonic_words()
    persisted = _persist_identity_root(mnemonic)
    seed.zero()
    if not persisted:
        # A selected identity root must survive the one-shot setup response;
        # otherwise setup would report success while every later identity use
        # failed after the only provisioning opportunity was consumed.
        raise HTTPException(
            status_code=503,
            detail=(
                "crypto_identity could not be persisted to the encrypted vault. "
                "No accounts were created; repair the vault and retry setup."
            ),
        )
    return user_did, mnemonic, persisted


def _provision_first_run(
    body: SetupCompleteBody,
    *,
    hardware_preset: str,
    admin_username: str,
    admin_password: str,
    user_username: str,
    user_password: str,
) -> tuple[dict[str, Any], list[str] | None]:
    """The claimed work of first-run setup: accounts, settings, policy close-out.

    Runs only while this request holds the one-time setup claim, so nothing
    here has to defend against a concurrent provisioner — the claim already
    settled which attempt that is. Returns `(config, mnemonic_words)`; the
    mnemonic is None unless the crypto-identity module was requested.

    Kept as a function rather than inlined into `complete_setup` for a
    structural reason a reader cannot see from this file alone: the durable
    settings write below must stay caught only by the narrow handlers around
    it (#334 — a broad handler around it is the exact shape that used to
    report `setup_complete: true` while losing the operator's choice, and
    `test_settings_durability.py` pins that structurally).
    """
    import stores

    from maistro.security.passwords import hash_password  # pyright: ignore[reportMissingImports]

    now_ts = datetime.now(UTC)

    modules = body.optional_modules
    vault_initialized = _init_vault_best_effort()
    user_did, config_mnemonic, identity_persisted = _maybe_generate_identity(modules)

    admin_hash = hash_password(admin_password)
    user_hash = hash_password(user_password)

    from services import username_registry

    admin = stores.users._model_class(
        id="admin",
        username=admin_username,
        password_hash=admin_hash,
        role="admin",
        is_active=True,
        created_at=now_ts,
        did=None,
    )
    daily_user = stores.users._model_class(
        id="user",
        username=user_username,
        password_hash=user_hash,
        role="user",
        is_active=True,
        permissions=list(_DEFAULT_DAILY_USER_PERMISSIONS),
        created_at=now_ts,
        did=user_did,
    )
    try:
        # Bootstrap uses the same canonical allocator as public registration;
        # both identities and both username claims land as one unit.
        username_registry.create_users([admin, daily_user])
    except username_registry.UsernameTakenError as exc:
        raise HTTPException(status_code=409, detail="Username is already taken.") from exc
    except username_registry.UsernameAllocationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Setup could not durably allocate its accounts; please retry.",
        ) from exc

    # v0 fix: persist the Setup-chosen default_model so the Settings page
    # reflects what the user actually picked (was showing the hardcoded legacy
    # cerebras- alias regardless of Setup choice).
    from config import get_settings

    chosen_default_model = body.default_model or get_settings().chat_default_model
    config = {
        "hardware_preset": hardware_preset,
        "optional_modules": modules,
        "conductor_name": body.conductor_name,
        "default_model": chosen_default_model,
        "admin_username": admin_username,
        "user_username": user_username,
        "user_did": user_did,
        "vault_initialized": vault_initialized,
        "identity_persisted": identity_persisted,
        "completed_at": now_ts.isoformat(),
    }
    if body.model_availability is not None:
        # #287: keep the wizard's gateway-preflight verdict next to the model
        # it qualifies, so a degraded install is explicitly recorded as such
        # rather than indistinguishable from a verified one.
        config["model_availability"] = body.model_availability

    # Was `stores.settings.default_model = ...` — an in-place mutation of a
    # module-level object, so the Setup wizard's choice never outlived the
    # process (#334). It goes through the durable record now.
    #
    # Deliberately NOT inside the old best-effort `except Exception`. That
    # handler was written for a settings *shape* mismatch, and wrapping a
    # durable write in it reproduced the exact defect this change exists to
    # remove: setup returning `setup_complete: true` while the operator's
    # model choice was silently lost at the next restart (Codex, #334). A
    # failure here means the install has no durable configuration, which is
    # not a state to report success from.
    from services import settings_store

    try:
        settings_store.save(
            settings_store.current().model_copy(update={"default_model": chosen_default_model})
        )
    except settings_store.SettingsPersistenceError as exc:
        _rollback_setup_accounts([admin, daily_user])
        logging.getLogger("hive.setup").error("setup could not persist settings: %s", exc)
        raise HTTPException(
            status_code=503,
            detail=f"setup did not complete: settings were not persisted ({exc})",
        ) from exc
    except settings_store.SettingsSecretError as exc:
        _rollback_setup_accounts([admin, daily_user])
        raise HTTPException(
            status_code=400,
            detail=(
                f"setup did not complete: field {exc.field!r} carries "
                f"{exc.credential_type} material; store the secret in the vault"
            ),
        ) from exc

    # #313: close registration durably, with the same acknowledgement rule
    # the admin route uses, BEFORE setup reports success. The default is
    # already closed, so a write lost to a crash fails toward closed; what
    # this records is the transition itself — an instance that finished
    # bootstrap holds a policy record saying who closed it and when.
    from services import registration_policy

    try:
        registration_policy.close_after_setup()
    except registration_policy.RegistrationPolicyError as exc:
        _rollback_setup_accounts([admin, daily_user])
        logging.getLogger("hive.setup").error(
            "setup could not persist the registration policy: %s", exc
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "setup did not complete: the registration policy was not "
                "persisted, so registration state would not be durable"
            ),
        ) from exc

    kv = _get_kv()
    if kv is not None:
        try:
            kv[_SETUP_KEY] = config
            # The marker is the durable one-shot boundary for persisted setup. Do
            # not return success while this write is still only queued.
            _flush_setup_marker(config)
        except BaseException:
            # Deliberately no account rollback on this failure. The marker is
            # the LAST durable write: if it is lost, the accounts and their
            # username claims are already complete, and releasing them would
            # re-open this public, unauthenticated endpoint to a retry that
            # could install a new first owner over the restart. Retaining them
            # keeps the instance closed (the setup guard sees the accounts) as
            # one operator-reconcilable reservation — never an ambiguous
            # duplicate identity. Pre-marker failures (settings, policy) above
            # DO roll back, so a failed attempt cannot consume a username.
            logger.error(
                "setup marker was not acknowledged; retaining durable accounts "
                "and the setup claim for operator reconciliation"
            )
            raise
    else:
        # Unpersisted run: the claim was only ever an in-flight lock —
        # "setup happened" in this mode is signalled by the accounts it
        # created, so releasing it here keeps complete ⟺ users-exist, the
        # contract the memory-mode fallback always had. A persisted run
        # keeps the claim forever: it is the durable one-shot marker.
        with _SETUP_LOCK:
            stores.sessions.pop(_SETUP_CLAIM_KEY, None)

    return config, config_mnemonic


@router.post("/complete")
def complete_setup(body: SetupCompleteBody) -> dict[str, Any]:
    import stores

    # Direct Python callers do not pass through FastAPI's model parsing. Keep
    # those callers on the same validated model path rather than creating a
    # second, weaker dictionary contract.
    if isinstance(body, dict):
        body = _validate_direct_setup_body(body)

    # /v1/setup/ is a PUBLIC (unauthenticated) prefix. Setup must be a one-shot
    # first-run operation — once complete, re-running it would let any
    # unauthenticated caller overwrite the admin/user credentials (account
    # takeover). Guard with the same check setup_status() reads.
    if _is_setup_complete():
        raise HTTPException(
            status_code=409,
            detail="Setup already complete. This endpoint is disabled after first-run provisioning.",
        )

    hardware_preset = body.hardware_preset
    admin_username = body.admin_username
    admin_password = body.admin_password
    user_username = body.user_username
    user_password = body.user_password

    # Claim first-run BEFORE any account exists (#313). The insert is
    # conflict-safe at the durable layer, so two concurrent first-user
    # attempts produce exactly one owner: the loser is refused here, before
    # it can write an admin credential over the winner's.
    with _SETUP_LOCK:
        # The first check is a fast path. Re-check while holding the same lock
        # as the claim insert because a failed provisioner may have persisted
        # accounts after this request passed the fast path.
        if _is_setup_complete():
            raise HTTPException(
                status_code=409,
                detail=(
                    "Setup already complete. This endpoint is disabled after "
                    "first-run provisioning."
                ),
            )
        claimed = stores.sessions.put_if_absent(
            _SETUP_CLAIM_KEY, {"claimed_at": datetime.now(UTC).isoformat()}
        )
        if not claimed:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Setup already complete. This endpoint is disabled after "
                    "first-run provisioning."
                ),
            )

    try:
        config, config_mnemonic = _provision_first_run(
            body,
            hardware_preset=hardware_preset,
            admin_username=admin_username,
            admin_password=admin_password,
            user_username=user_username,
            user_password=user_password,
        )
    except BaseException as exc:
        # Release the claim only when the failure left nothing durable behind.
        # Two signals are checked together so the handler can only fail closed:
        # the provisioner's canonical rollback reports a failed account release
        # as SetupRollbackError, and the durable store is inspected directly so
        # an unexpected path that left accounts behind is still classified the
        # same way. Retaining the claim keeps the durable accounts and
        # reservation a closed, operator-reconcilable state rather than letting
        # a second setup attempt compete with them; a retry after a lost setup
        # marker must never be able to overwrite the first owner's credentials.
        # The delete is enqueued, so a crash in the instant between failure and
        # flush can resurrect the claim — fail-closed (setup stays locked,
        # registration stays closed) rather than fail-open, which is the only
        # direction this endpoint is allowed to fail in. The handler re-raises
        # everything it catches — this is rollback, not a swallow.
        with _SETUP_LOCK:
            if isinstance(exc, SetupRollbackError) or (
                len(stores.users) > 0 and _get_kv() is not None
            ):
                logger.error(
                    "setup failed after account creation; retaining the durable setup claim"
                )
            else:
                stores.sessions.pop(_SETUP_CLAIM_KEY, None)
        raise

    result = {"setup_complete": True, "config": config}
    if config_mnemonic is not None:
        result["mnemonic"] = config_mnemonic
        result["mnemonic_warning"] = (
            "Write these words down. This is the only time they will be shown. They are your root of trust for everything."
        )
    return result


@router.get("/presets")
def list_presets() -> dict[str, Any]:
    from maistro.config.presets import HARDWARE_PRESETS  # pyright: ignore[reportMissingImports]

    return {
        "kind": "hardware_presets",
        "presets": {
            name: {
                "name": p.name,
                "label": p.label,
                "description": p.description,
                "max_vcpu": p.max_vcpu,
                "max_memory_gb": p.max_memory_gb,
                "db_backend": p.db_backend,
                "networking": p.networking,
                "gpu_available": p.gpu_available,
                "reactor_enabled": p.reactor_enabled,
                "max_agents": p.max_agents,
            }
            for name, p in HARDWARE_PRESETS.items()
        },
    }


@router.get("/presets/{preset_name}")
def get_preset(preset_name: str) -> dict[str, Any]:
    from maistro.config.presets import HARDWARE_PRESETS  # pyright: ignore[reportMissingImports]

    p = HARDWARE_PRESETS.get(preset_name)
    if p is None:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_name}' not found")
    return {"kind": "hardware_preset", **p.model_dump()}


@router.post("/presets/resolve")
def resolve_preset_auto(body: dict[str, Any] | None = None) -> dict[str, Any]:
    from maistro.config.presets import resolve_preset  # pyright: ignore[reportMissingImports]

    body = body or {}
    name = body.get("name", "auto")
    total_memory_gb = body.get("total_memory_gb")
    p = resolve_preset(name=name, total_memory_gb=total_memory_gb)
    return {
        "kind": "resolved_preset",
        "preset": p.name,
        "config": p.to_config(),
    }
