"""Registration policy (#313): closed after setup, opened only by admin or invitation.

The defect these tests pin: `_registration_allowed()` answered
`len(stores.users) > 0`, so on a provisioned instance — the exact state
conftest seeds — the unauthenticated register route stayed open forever.
Completing initial setup *enabled* public signup instead of closing it.

The policy under test inverts the default: registration is closed unless a
durable record says otherwise, bootstrap mints the first owner exactly once
through a conflict-safe setup claim, invitations are single-use by atomic
insert, and every corrupt-or-missing shape of the policy record reads as
"closed". Covers the issue's six required scenarios: first setup,
post-setup registration, invitation, restart, concurrent bootstrap, and
corrupted state — plus the public-surface leak rule (`/v1/setup/status`
publishes the mode, not the accounts).

HTTP tests use `TestClient(app)` without entering it as a context manager,
matching this suite's convention (see test_security_headers.py): entering it
would run the real lifespan, which starts a Foundation against the host.
"""

from __future__ import annotations

import asyncio
import copy
import json
import multiprocessing
import pathlib
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
_TESTS = pathlib.Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from _scaling_pg_double import pg_conductor  # noqa: E402

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.fixture(autouse=True)
def _isolated_registration_state(monkeypatch: pytest.MonkeyPatch):
    """Each test gets a fresh policy, invitation store, and setup markers.

    `stores.registration_invitations` and the setup records in
    `stores.sessions` are process-global in memory mode; users are
    snapshotted because the invitation tests create real (Argon2-hashed)
    accounts that must not leak into other suites' assumptions.
    """
    import stores
    from services import registration_policy
    from services.model_store import JsonStore

    registration_policy.reset()
    fresh_invitations = JsonStore("registration_invitations")
    monkeypatch.setattr(stores, "registration_invitations", fresh_invitations)
    for key in stores.sessions.keys() & {"__hive_setup__", "__hive_setup_claim__"}:
        stores.sessions.pop(key, None)
    users_snapshot = copy.deepcopy(dict(stores.users.items()))

    yield

    registration_policy.reset()
    # A durability test may leave `stores.registration_invitations` pointing at
    # a store whose SQLite writer is closed; clear the unpersisted one this
    # fixture installed instead, and let monkeypatch restore the module global.
    stores.registration_invitations = fresh_invitations
    for key in list(fresh_invitations.keys()):
        fresh_invitations.pop(key, None)
    for key in stores.sessions.keys() & {"__hive_setup__", "__hive_setup_claim__"}:
        stores.sessions.pop(key, None)
    for key in list(stores.users.keys()):
        if key not in users_snapshot:
            stores.users.pop(key, None)
    for key, value in users_snapshot.items():
        stores.users[key] = value


def _register_body(username: str, invitation: str | None = None) -> dict:
    body = {
        "username": username,
        "password": "securepass1",
        "confirm_password": "securepass1",
    }
    if invitation is not None:
        body["invitation_token"] = invitation
    return body


def _login(client: TestClient, username: str, password: str) -> None:
    r = client.post("/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text


def _durable_registration_worker(db_path: str, barrier: Any, outcomes: Any, worker_id: int) -> None:
    """Run the real register route from an independent state writer."""
    import stores
    from fastapi import Request, Response
    from fastapi.exceptions import HTTPException
    from routes import auth as auth_routes
    from services import registration_policy
    from services.model_store import ModelStore

    from maistro.state import PersistedStore, State

    state = State(db_path)
    persisted = PersistedStore(state)
    persisted.initialize()
    stores.users = ModelStore(
        "users", stores.users._model_class, persisted=persisted, unique_fields=("username",)
    )
    stores.users.initialize()
    registration_policy.reset()
    registration_policy.set_mode("open", actor="test")
    auth_routes._REGISTER_THROTTLE = auth_routes.AuthThrottle(auth_routes._STRICTER.register)
    barrier.wait(timeout=10)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/v1/auth/register",
            "headers": [],
            "client": ("127.0.0.1", 8080 + worker_id),
            "scheme": "http",
            "server": ("127.0.0.1", 8000),
            "query_string": b"",
        }
    )
    response = Response()
    try:
        asyncio.run(
            auth_routes.register(
                auth_routes.RegisterBody(
                    username="cross-process-name",
                    password="securepass1",
                    confirm_password="securepass1",
                ),
                request,
                response,
            )
        )
    except HTTPException as exc:
        outcomes.put(exc.status_code)
    else:
        outcomes.put(200)
    state.close()


class TestPostSetupRegistrationIsClosed:
    """The headline fix: a provisioned hive refuses anonymous signup."""

    def test_stranger_cannot_register_after_setup(self) -> None:
        """conftest seeds users — the state the old gate read as 'open'."""
        from main import app

        client = TestClient(app)
        r = client.post("/v1/auth/register", json=_register_body("stranger"))

        assert r.status_code == 403
        assert r.json()["detail"] == "Registration is closed on this hive."

    def test_blocked_attempts_are_audited_with_a_reason(self) -> None:
        import stores
        from main import app

        client = TestClient(app)
        client.post("/v1/auth/register", json=_register_body("stranger2"))

        blocked = [
            entry
            for entry in stores.audit_log.values()
            if isinstance(entry, dict) and entry.get("action") == "register_blocked"
        ]
        assert blocked, "a refused registration must reach the audit log"
        assert blocked[-1]["detail"]["reason"] == "closed"

    def test_missing_record_means_closed(self) -> None:
        from services import registration_policy as rp

        decision = rp.evaluate_registration(None)
        assert decision.allowed is False
        assert decision.reason == "closed"

    def test_open_policy_cannot_mint_the_first_owner(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Bootstrap belongs to the one-shot setup state alone: even a forced
        `open` record is inert while no account exists (#313 AC)."""
        import stores
        from models.schemas import HiveAccount
        from services import registration_policy as rp
        from services.model_store import ModelStore

        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))
        rp.set_mode("open", actor="admin:test")

        decision = rp.evaluate_registration(None)
        assert decision.allowed is False
        assert decision.reason == "bootstrap_incomplete"

    def test_invitation_cannot_mint_the_first_owner_either(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import stores
        from models.schemas import HiveAccount
        from services import registration_policy as rp
        from services.model_store import ModelStore

        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))
        token = rp.issue_invitation(actor="admin:test")["token"]

        decision = rp.evaluate_registration(token)
        assert decision.allowed is False
        assert decision.reason == "bootstrap_incomplete"


class TestAdminPolicySurface:
    """Registration opens only by explicit, auditable admin action."""

    def test_admin_can_open_and_then_close_registration(self) -> None:
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")

        opened = admin.put("/v1/auth/registration/policy", json={"mode": "open"})
        assert opened.status_code == 200, opened.text
        assert opened.json()["policy"]["mode"] == "open"

        stranger = TestClient(app)
        allowed = stranger.post("/v1/auth/register", json=_register_body("invited-by-policy"))
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["user"]["role"] == "user"

        closed = admin.put("/v1/auth/registration/policy", json={"mode": "closed"})
        assert closed.status_code == 200
        late = TestClient(app)
        refused = late.post("/v1/auth/register", json=_register_body("late-stranger"))
        assert refused.status_code == 403
        assert refused.json()["detail"] == "Registration is closed on this hive."

    def test_daily_account_cannot_change_the_policy(self) -> None:
        from main import app

        daily = TestClient(app)
        _login(daily, "testuser", "testpass")

        r = daily.put("/v1/auth/registration/policy", json={"mode": "open"})
        assert r.status_code == 403

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        view = admin.get("/v1/auth/registration/policy")
        assert view.json()["policy"]["mode"] == "closed"

    def test_anonymous_cannot_read_the_admin_policy_view(self) -> None:
        from main import app

        client = TestClient(app)
        assert client.get("/v1/auth/registration/policy").status_code == 401

    def test_unknown_mode_is_refused_without_touching_the_record(self) -> None:
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")

        r = admin.put("/v1/auth/registration/policy", json={"mode": "banana"})
        assert r.status_code == 422

        view = admin.get("/v1/auth/registration/policy").json()["policy"]
        assert view["mode"] == "closed"

    def test_admin_view_reports_record_health(self) -> None:
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        view = admin.get("/v1/auth/registration/policy").json()["policy"]

        assert view["mode"] == "closed"
        assert view["record_valid"] is True
        assert view["durable"] is False  # tests run the ephemeral record store
        assert "updated_by" in view


def _park_in_store_window(monkeypatch: pytest.MonkeyPatch, seconds: float = 0.05) -> None:
    """Hold `JsonStore.put_if_absent`'s check-to-write window open under racers.

    `json.dumps` is the one step between the store's "key absent" check and
    the write. Slowing it — for the redemption marker only, so the rest of
    the request path runs at normal speed — parks every racing thread inside
    that window with the GIL released, which makes the pre-#1126 unlocked
    check-then-set fail deterministically instead of by timing luck: every
    thread observes the redemption key absent before any of them writes it.
    """
    import services.model_store as model_store

    real_dumps = json.dumps

    def _parking_dumps(value: object, *args: object, **kwargs: object) -> str:
        if isinstance(value, dict) and "redeemed_by_username" in value:
            time.sleep(seconds)
        return real_dumps(value, *args, **kwargs)  # type: ignore[return-value,arg-type]

    monkeypatch.setattr(model_store.json, "dumps", _parking_dumps)


class TestInvitations:
    """A valid invitation is the only anonymous path when the policy is closed."""

    def test_invitation_permits_exactly_one_registration(self) -> None:
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        issued = admin.post("/v1/auth/registration/invitations", json={})
        assert issued.status_code == 200, issued.text
        token = issued.json()["token"]

        stranger = TestClient(app)
        first = stranger.post("/v1/auth/register", json=_register_body("invited-friend", token))
        assert first.status_code == 200, first.text
        who = stranger.get("/v1/auth/whoami").json()
        assert who["authenticated"] is True
        assert who["user"]["username"] == "invited-friend"

        replay = stranger.post("/v1/auth/register", json=_register_body("replay-user", token))
        assert replay.status_code == 403
        assert replay.json()["detail"] == "Invalid or expired invitation."

        listing = admin.get("/v1/auth/registration/invitations").json()["invitations"]
        assert listing[0]["redeemed"] is True
        assert "token" not in listing[0]

    def test_garbage_tokens_are_refused_uniformly(self) -> None:
        from main import app

        client = TestClient(app)
        for bogus in ("not-a-token", "deadbeef", "A" * 128):
            r = client.post("/v1/auth/register", json=_register_body(f"u-{bogus[:4]}", bogus))
            assert r.status_code == 403, bogus
            assert r.json()["detail"] == "Invalid or expired invitation."
        # An over-long code is refused by validation before it reaches the
        # policy — same answer, and it leaks no account information either.
        oversized = client.post("/v1/auth/register", json=_register_body("u-huge", "x" * 512))
        assert oversized.status_code == 422

    def test_expired_invitation_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services import registration_policy as rp

        token = rp.issue_invitation(actor="admin:test")["token"]
        # The default TTL is 7 days; move the policy clock past it.
        monkeypatch.setattr(rp, "_now", lambda: datetime.now(UTC) + timedelta(days=8))

        decision = rp.evaluate_registration(token)
        assert decision.allowed is False
        assert decision.reason == "invalid_invitation"
        assert rp.redeem_invitation(token, username="too-late") is False

    def test_non_admin_cannot_issue_invitations(self) -> None:
        from main import app

        daily = TestClient(app)
        _login(daily, "testuser", "testpass")
        r = daily.post("/v1/auth/registration/invitations", json={})
        assert r.status_code == 403

    def test_out_of_range_ttl_and_long_notes_are_refused(self) -> None:
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")

        too_short = admin.post("/v1/auth/registration/invitations", json={"ttl_seconds": 1})
        assert too_short.status_code == 422
        long_note = admin.post("/v1/auth/registration/invitations", json={"note": "n" * 201})
        assert long_note.status_code == 422

    def test_issued_tokens_are_not_readable_back(self) -> None:
        from services import registration_policy as rp

        issued = rp.issue_invitation(actor="admin:test", note="for the demo")
        listing = rp.list_invitations()

        assert len(listing) == 1
        assert "token" not in listing[0]
        assert issued["token"] not in json.dumps(listing)
        assert listing[0]["note"] == "for the demo"
        assert listing[0]["invitation_id"] == issued["invitation_id"]

    def test_concurrent_redemption_creates_exactly_one_account(self) -> None:
        """One invitation, four simultaneous strangers: the conflict-safe
        insert spends it exactly once, and the losers create nothing."""
        import stores
        from main import app
        from services import registration_policy as rp

        token = rp.issue_invitation(actor="admin:test")["token"]
        before = len(stores.users)
        outcomes: list[int] = []
        barrier = threading.Barrier(4)

        def attempt(i: int) -> None:
            client = TestClient(app)
            barrier.wait()
            r = client.post("/v1/auth/register", json=_register_body(f"race-{i}", token))
            outcomes.append(r.status_code)

        threads = [threading.Thread(target=attempt, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert outcomes.count(200) == 1
        assert outcomes.count(403) == 3
        assert len(stores.users) == before + 1

    def test_concurrent_redeem_invitation_spends_the_token_exactly_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Eight threads, one token, the store window forced open: one winner (#1126).

        `redeem_invitation` is the spend the register route relies on, and in
        the in-memory Foundation fallback (`State unavailable — using
        in-memory stores`) the durable half never runs: single use *is*
        `JsonStore.put_if_absent`'s critical section. With every racer parked
        between the "key absent" check and the write, exactly one insert may
        succeed, and the surviving marker must be the winner's — not the last
        writer's.
        """
        from concurrent.futures import ThreadPoolExecutor

        import stores
        from services import registration_policy as rp

        token = rp.issue_invitation(actor="admin:test")["token"]
        _park_in_store_window(monkeypatch)
        barrier = threading.Barrier(8)

        def redeem(i: int) -> bool:
            barrier.wait(timeout=10)
            return rp.redeem_invitation(token, username=f"racer-{i}")

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(redeem, range(8)))

        assert outcomes.count(True) == 1
        assert outcomes.count(False) == 7
        winner = outcomes.index(True)
        marker = stores.registration_invitations.get(f"used:{rp._token_id(token)}")
        assert isinstance(marker, dict)
        assert marker["redeemed_by_username"] == f"racer-{winner}"

    def test_concurrent_register_race_through_the_open_window_mints_one_account(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The register route itself cannot spend one invitation twice (#1126).

        The acceptance shape of #1126: in the in-memory Foundation fallback,
        two requests that both clear `evaluate_registration` before either
        redemption marker lands must still produce one account. Eight
        requests run the real synchronous route in worker threads — the same
        path FastAPI serves — with the store's check-to-write window held
        open under them; one succeeds, seven are refused, one user exists.
        """
        from concurrent.futures import ThreadPoolExecutor

        import stores
        from main import app
        from routes import auth as auth_routes
        from services import registration_policy as rp

        from maistro.security.auth_throttle import AuthThrottle

        token = rp.issue_invitation(actor="admin:test")["token"]
        _park_in_store_window(monkeypatch)
        # A fresh register throttle: the module-level one is process-global,
        # and failures earlier suites charged to the TestClient's bucket must
        # not turn this race's losers into 429s.
        monkeypatch.setattr(
            auth_routes, "_REGISTER_THROTTLE", AuthThrottle(auth_routes._STRICTER.register)
        )

        before = len(stores.users)
        outcomes: list[int] = []
        barrier = threading.Barrier(8)

        def attempt(i: int) -> None:
            client = TestClient(app)
            barrier.wait(timeout=10)
            r = client.post("/v1/auth/register", json=_register_body(f"forced-race-{i}", token))
            outcomes.append(r.status_code)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(attempt, range(8)))

        assert outcomes.count(200) == 1
        assert outcomes.count(403) == 7
        assert len(stores.users) == before + 1

    def test_concurrent_open_registration_claims_username_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The UUID-keyed user store cannot be the uniqueness boundary (#1248).

        Slow the post-check password step so every pre-fix request observes the
        username as available before any UUID row is written. The route's
        critical section must turn that check-then-write into one winner and
        seven 409 responses, rather than seven identities with one username.
        """
        from concurrent.futures import ThreadPoolExecutor

        import stores
        from main import app
        from routes import auth as auth_routes
        from services import registration_policy as rp

        from maistro.security.auth_throttle import AuthLimits, AuthThrottle

        rp.set_mode("open", actor="admin:test")
        # A fresh throttle isolates this test from the process-global budget,
        # but the production registration budgets (per_client=5,
        # per_account=3) are *below* the eight contenders here, and every 409
        # loser records a failure (`_REGISTER_THROTTLE.record_failure` in
        # routes/auth.py). When machine load staggers the eight `check()`
        # calls, a late arrival reads a filled budget and the route lawfully
        # answers 429 — the assertion then fails on scheduler timing, not on
        # the username claim under test (#1248). Budgets at the contender
        # count keep the route's real check/record path exercised while
        # making the outcome depend on the critical section alone: at most
        # seven failures can be recorded, so no scope can refuse.
        monkeypatch.setattr(
            auth_routes,
            "_REGISTER_THROTTLE",
            AuthThrottle(AuthLimits(per_client=8, per_account=8, global_failures=8)),
        )

        def slow_hash(_password: str) -> str:
            # Release the GIL while the old route's check-to-write window is
            # open, without spending Argon2 work on eight test accounts.
            time.sleep(0.1)
            return "test-registration-hash"

        monkeypatch.setattr(auth_routes, "hash_password", slow_hash)
        before = len(stores.users)
        barrier = threading.Barrier(8)

        def attempt(_index: int) -> int:
            barrier.wait(timeout=10)
            response = TestClient(app).post(
                "/v1/auth/register", json=_register_body("same-username")
            )
            return response.status_code

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(attempt, range(8)))

        assert outcomes.count(200) == 1
        assert outcomes.count(409) == 7
        assert len(stores.users) == before + 1
        assert [u.username for u in stores.users.values()].count("same-username") == 1

    def test_durable_claim_loses_after_the_in_memory_check_passes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The atomic allocation is authoritative even when `_username_taken` said yes (#1248).

        `_username_taken` is only an advisory indexed read; the durable
        claim+row transaction in ``username_registry.create_users`` decides.
        A writer that lost the durable race after its own availability check
        passed (another writer's claim landed between the two steps) must
        still be refused — the route maps the allocation-stage
        ``UsernameTakenError`` to its own 409, not the earlier
        `_username_taken` one, and the throttle still charges the failure.
        Reconciled onto #1061's canonical allocator: the loser is refused by
        the real atomic allocation logic, not a stubbed seam.
        """
        from uuid import uuid4

        import stores
        from main import app
        from models.schemas import HiveAccount
        from routes import auth as auth_routes
        from services import registration_policy as rp
        from services import username_registry

        from maistro.security.auth_throttle import AuthThrottle

        rp.set_mode("open", actor="admin:test")
        monkeypatch.setattr(
            auth_routes, "_REGISTER_THROTTLE", AuthThrottle(auth_routes._STRICTER.register)
        )
        real_create_users = username_registry.create_users
        calls: list[str] = []

        def winning_then_losing_create_users(users: Any) -> None:
            # `_username_taken` has already returned False for this name by
            # the time this runs. Simulate the other replica winning the
            # durable race in that window: allocate a complete account under
            # the same normalized username first, then let this request's own
            # allocation run and observe the claim is no longer free.
            calls.append(users[0].username)
            other_id = str(uuid4())
            real_create_users(
                [
                    HiveAccount(
                        id=other_id,
                        username=users[0].username,
                        password_hash="sha256$reconciled$other",
                        role="user",
                        is_active=True,
                        permissions=[],
                        did=None,
                        created_at=datetime.now(UTC),
                    )
                ]
            )
            real_create_users(users)

        monkeypatch.setattr(
            auth_routes.username_registry,
            "create_users",
            winning_then_losing_create_users,
        )
        before = len(stores.users)
        before_failures = {
            key: len(times)
            for key, times in auth_routes._REGISTER_THROTTLE._store._failures.items()
        }

        client = TestClient(app)
        response = client.post("/v1/auth/register", json=_register_body("durable-race-loser"))

        assert response.status_code == 409
        assert response.json()["detail"] == "Username is already taken."
        assert calls, "the atomic allocation must have been reached"
        assert len(stores.users) == before + 1, "only the race winner gets a row"
        # Exactly one canonical identity holds the name, and login resolves
        # to the winner through the claim index — including across casing.
        resolved = username_registry.resolve("DURABLE-RACE-LOSER")
        assert resolved is not None
        matching = [
            u
            for u in stores.users.values()
            if username_registry.normalize_username(u.username) == "durable-race-loser"
        ]
        assert len(matching) == 1 and resolved.id == matching[0].id
        after_failures = {
            key: len(times)
            for key, times in auth_routes._REGISTER_THROTTLE._store._failures.items()
        }
        assert after_failures != before_failures

    def test_allocation_outage_answers_503_with_a_retry_hint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A persistence outage during allocation is 503, not a half-made user.

        When the durable claim transaction cannot complete (a storage outage,
        not a name conflict), the route must answer 503 with a retry hint and
        leave no account row behind.
        """
        import stores
        from main import app
        from routes import auth as auth_routes
        from services import registration_policy as rp
        from services import username_registry

        from maistro.security.auth_throttle import AuthThrottle

        rp.set_mode("open", actor="admin:test")
        monkeypatch.setattr(
            auth_routes, "_REGISTER_THROTTLE", AuthThrottle(auth_routes._STRICTER.register)
        )

        def _outage(_users: Any) -> None:
            raise username_registry.UsernameAllocationError("durable store offline")

        monkeypatch.setattr(username_registry, "create_users", _outage)
        before = len(stores.users)

        response = TestClient(app).post("/v1/auth/register", json=_register_body("outage-user"))

        assert response.status_code == 503
        assert "durably allocated" in response.json()["detail"]
        assert len(stores.users) == before

    def test_independent_process_writers_publish_one_username(self, tmp_path: pathlib.Path) -> None:
        """The SQLite uniqueness claim survives separate application processes (#1248)."""
        from models.schemas import HiveAccount

        from maistro.state import PersistedStore, State

        db_path = tmp_path / "registration-race.db"
        bootstrap = State(db_path)
        persisted = PersistedStore(bootstrap)
        persisted.initialize()
        from services.model_store import ModelStore

        users = ModelStore("users", HiveAccount, persisted=persisted, unique_fields=("username",))
        assert users.put_if_unique(
            "existing-user",
            HiveAccount(
                id="existing-user",
                username="existing-user",
                password_hash="test-hash",
                role="user",
                created_at=datetime.now(UTC),
            ),
            "username",
        )
        bootstrap.close()

        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        outcomes = ctx.Queue()
        workers = [
            ctx.Process(
                target=_durable_registration_worker,
                args=(str(db_path), barrier, outcomes, worker_id),
            )
            for worker_id in range(2)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
            assert worker.exitcode == 0

        assert sorted(outcomes.get(timeout=5) for _ in workers) == [200, 409]

        state = State(db_path)
        persisted = PersistedStore(state)
        persisted.initialize()
        users = persisted.list_all("users", HiveAccount)
        state.close()
        usernames = [user.username for user in users]
        assert usernames.count("existing-user") == 1
        assert usernames.count("cross-process-name") == 1

    def test_invitation_that_loses_the_redemption_race_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The spend must win, not the check: a token that passed
        `evaluate_registration` but fails `redeem_invitation` — the window a
        concurrent redemption or a just-landed expiry opens — is refused, and
        audited as `invitation_race` rather than as a closed hive."""
        import stores
        from main import app
        from services import registration_policy as rp

        token = rp.issue_invitation(actor="admin:test")["token"]
        before = len(stores.users)
        # Deterministic stand-in for losing the race: the check already said
        # yes, so only the spend's verdict can refuse the attempt now.
        monkeypatch.setattr(rp, "redeem_invitation", lambda *_args, **_kwargs: False)

        client = TestClient(app)
        r = client.post("/v1/auth/register", json=_register_body("race-loser", token))

        assert r.status_code == 403
        assert r.json()["detail"] == "Invalid or expired invitation."
        blocked = [
            entry
            for entry in stores.audit_log.values()
            if isinstance(entry, dict) and entry.get("action") == "register_blocked"
        ]
        assert blocked, "the race refusal must reach the audit log"
        assert blocked[-1]["detail"]["reason"] == "invitation_race"
        assert len(stores.users) == before


class TestRegisterBodyNormalizesInvitationTokens:
    """A blank code is the absence of a code, not an invalid one.

    The validator folds `null` and whitespace-only tokens to `None`, so they
    meet the same "closed" refusal as no token at all — the uniform refusal,
    with no account information carried back either way.
    """

    def test_explicit_null_invitation_token_reads_as_absent(self) -> None:
        from main import app

        client = TestClient(app)
        r = client.post(
            "/v1/auth/register",
            json={
                "username": "null-token",
                "password": "securepass1",
                "confirm_password": "securepass1",
                "invitation_token": None,
            },
        )

        assert r.status_code == 403
        assert r.json()["detail"] == "Registration is closed on this hive."

    def test_whitespace_invitation_token_reads_as_absent(self) -> None:
        from main import app

        client = TestClient(app)
        r = client.post(
            "/v1/auth/register",
            json={
                "username": "blank-token",
                "password": "securepass1",
                "confirm_password": "securepass1",
                "invitation_token": "   ",
            },
        )

        assert r.status_code == 403
        assert r.json()["detail"] == "Registration is closed on this hive."


class TestAdminSurfaceFailClosedOnLostWrites:
    """The admin surface refuses loudly when a write cannot be trusted."""

    def test_bearer_only_auth_does_not_satisfy_the_route_level_guard(self) -> None:
        """The middleware honours `Authorization: Bearer <session>`; the
        registration-policy routes read only the `hive_session` cookie. A
        bearer-only caller passes the middleware and is still refused by the
        route's own 401 — a different detail than the middleware's, which is
        how the guard under test is the one answering."""
        from main import app

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        session_id = admin.cookies.get("hive_session")
        assert session_id, "login must set the session cookie the routes read"

        bearer_only = TestClient(app)
        r = bearer_only.get(
            "/v1/auth/registration/policy",
            headers={"Authorization": f"Bearer {session_id}"},
        )

        assert r.status_code == 401
        assert r.json()["detail"] == "No session"

    def test_policy_change_that_cannot_persist_answers_503(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mode change whose write was not observed back is reported as
        `not persisted`, never as success (#334's rule, applied to #313)."""
        from main import app
        from services import registration_policy

        def _lost(*_args: object, **_kwargs: object) -> dict:
            raise registration_policy.RegistrationPolicyError("simulated write loss")

        monkeypatch.setattr(registration_policy, "set_mode", _lost)

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        r = admin.put("/v1/auth/registration/policy", json={"mode": "open"})

        assert r.status_code == 503
        assert "registration policy was not persisted" in r.json()["detail"]
        # And the record did not move.
        view = admin.get("/v1/auth/registration/policy").json()["policy"]
        assert view["mode"] == "closed"

    def test_invitation_issue_that_cannot_persist_answers_503(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from main import app
        from services import registration_policy

        def _lost(*_args: object, **_kwargs: object) -> dict:
            raise registration_policy.RegistrationPolicyError("simulated write loss")

        monkeypatch.setattr(registration_policy, "issue_invitation", _lost)

        admin = TestClient(app)
        _login(admin, "testadmin", "adminpass")
        r = admin.post("/v1/auth/registration/invitations", json={})

        assert r.status_code == 503
        assert "invitation was not persisted" in r.json()["detail"]
        assert registration_policy.list_invitations() == []


class TestFirstSetupIsOneShot:
    """Bootstrap: first owner via setup only, exactly once, fail-closed."""

    @staticmethod
    def _fresh_instance(monkeypatch: pytest.MonkeyPatch) -> None:
        import stores
        from models.schemas import HiveAccount
        from routes import setup as setup_routes
        from services.model_store import JsonStore, ModelStore

        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))
        # The claim index is process-global like the users store; isolate it
        # with the same lifetime as the users store so this class's usernames
        # (firstadmin, racer-*, ...) cannot leave active claims that a later
        # persisted-mode test would read as stale claims needing repair.
        monkeypatch.setattr(stores, "username_claims", JsonStore("username_claims"))
        monkeypatch.setattr(setup_routes, "_get_kv", lambda: None)

    def test_first_setup_creates_the_owner_and_closes_registration(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import stores
        from routes.setup import complete_setup
        from services import registration_policy as rp

        self._fresh_instance(monkeypatch)

        out = complete_setup(
            {
                "hardware_preset": "auto",
                "admin_username": "firstadmin",
                "admin_password": "s3cret-admin",
                "user_username": "firstuser",
                "user_password": "s3cret-user",
            }
        )

        assert out["setup_complete"] is True
        assert stores.users["admin"].username == "firstadmin"
        policy = rp.describe()
        assert policy["mode"] == "closed"
        assert policy["updated_by"] == "setup"

    def test_failed_first_run_releases_the_claim_so_setup_stays_retryable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Partial initialization must not brick bootstrap (#313: the failure
        direction is closed-for-registration, never locked-for-setup)."""
        import stores
        from routes.setup import complete_setup

        self._fresh_instance(monkeypatch)

        # A None entry makes `from maistro.identity import ...` raise
        # ImportError — the missing-extra failure setup must survive.
        saved = sys.modules.get("maistro.identity")
        sys.modules["maistro.identity"] = None  # type: ignore[assignment]
        try:
            with pytest.raises(HTTPException) as exc_info:
                complete_setup(
                    {
                        "hardware_preset": "auto",
                        "admin_username": "firsttry",
                        "admin_password": "s3cret-admin",
                        "user_username": "firstuser",
                        "user_password": "s3cret-user",
                        "optional_modules": ["crypto_identity"],
                    }
                )
            assert exc_info.value.status_code == 503
        finally:
            if saved is None:
                del sys.modules["maistro.identity"]
            else:
                sys.modules["maistro.identity"] = saved

        assert "__hive_setup_claim__" not in stores.sessions
        assert len(stores.users) == 0

        retry = complete_setup(
            {
                "hardware_preset": "auto",
                "admin_username": "secondtry",
                "admin_password": "s3cret-admin",
                "user_username": "u2",
                "user_password": "s3cret-user",
            }
        )
        assert retry["setup_complete"] is True
        assert stores.users["admin"].username == "secondtry"

    def test_concurrent_first_user_attempts_create_exactly_one_owner(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import stores
        from routes.setup import complete_setup

        self._fresh_instance(monkeypatch)
        outcomes: list[tuple[str, int]] = []
        barrier = threading.Barrier(4)

        def attempt(i: int) -> None:
            try:
                barrier.wait()
                complete_setup(
                    {
                        "hardware_preset": "auto",
                        "admin_username": f"racer-{i}",
                        "admin_password": "s3cret-admin",
                        "user_username": f"raceru-{i}",
                        "user_password": "s3cret-user",
                    }
                )
                outcomes.append(("ok", i))
            except HTTPException as exc:
                outcomes.append(("refused", exc.status_code))

        threads = [threading.Thread(target=attempt, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert [outcome for outcome, _ in outcomes].count("ok") == 1
        assert {status for outcome, status in outcomes if outcome == "refused"} == {409}
        # Exactly one owner: the winner's two accounts, nobody else's.
        assert len(stores.users) == 2
        admins = [user for user in stores.users.values() if user.role == "admin"]
        assert len(admins) == 1
        winner = next(i for outcome, i in outcomes if outcome == "ok")
        assert admins[0].username == f"racer-{winner}"


class TestSetupGuardEdges:
    """The one-shot guard's refusal shapes, each pinned deterministically.

    The barrier test above exercises the claim race statistically; here each
    loser shape is forced on purpose, because a race whose timing CI never
    produced reads as covered-in-principle and uncovered-in-fact — exactly
    the hole the diff-coverage gate exists to name.
    """

    @staticmethod
    def _retryable_instance(monkeypatch: pytest.MonkeyPatch) -> None:
        """A first-run-shaped instance: guard says incomplete, users empty.

        Same arrangement as test_settings_durability.py's direct-call tests:
        the conftest-seeded session is always past setup, and un-provisioning
        the app would test the fixture rather than the handler.
        """
        import stores
        from models.schemas import HiveAccount
        from routes import setup as setup_routes
        from services.model_store import ModelStore

        monkeypatch.setattr(setup_routes, "_is_setup_complete", lambda: False)
        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))

    @staticmethod
    def _full_body() -> dict:
        return {
            "hardware_preset": "auto",
            "admin_username": "guardadmin",
            "admin_password": "s3cret-admin",
            "user_username": "guarduser",
            "user_password": "s3cret-user",
        }

    @pytest.mark.parametrize(
        "missing",
        # hardware_preset used to be here, but #443 gave it the declared
        # default ("auto"): the terminal path states the documented default
        # and the SPA states its pick or the same default, so omitting it is
        # no longer a contract violation. admin/user passwords stay required.
        ["admin_password", "user_password"],
    )
    def test_missing_required_fields_are_refused_422(
        self, monkeypatch: pytest.MonkeyPatch, missing: str
    ) -> None:
        from routes.setup import complete_setup

        self._retryable_instance(monkeypatch)
        body = self._full_body()
        del body[missing]

        with pytest.raises(HTTPException) as exc_info:
            complete_setup(body)

        assert exc_info.value.status_code == 422
        assert exc_info.value.detail == f"{missing} required"
        # Refused before the claim, so before any account exists.
        import stores

        assert "__hive_setup_claim__" not in stores.sessions
        assert len(stores.users) == 0

    def test_first_run_that_loses_the_claim_race_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Guard passed, insert lost: the deterministic shape of the race —
        another writer claimed between the completeness check and the
        conflict-safe insert, and this attempt must be refused before it can
        write an admin credential over the winner's."""
        import stores
        from routes.setup import complete_setup

        self._retryable_instance(monkeypatch)
        monkeypatch.setattr(stores.sessions, "put_if_absent", lambda *_a, **_k: False)

        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 409
        assert "Setup already complete" in exc_info.value.detail
        assert len(stores.users) == 0

    def test_settings_failure_releases_accounts_and_username_claims(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A post-allocation setup failure must not make retry report a taken name."""
        import stores
        from routes.setup import complete_setup
        from services import settings_store

        self._retryable_instance(monkeypatch)

        real_save = settings_store.save

        def _lost(_settings: object) -> None:
            raise settings_store.SettingsPersistenceError("simulated write loss")

        monkeypatch.setattr(settings_store, "save", _lost)
        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 503
        assert len(stores.users) == 0
        assert "username:guardadmin" not in stores.username_claims
        assert "username:guarduser" not in stores.username_claims
        assert "__hive_setup_claim__" not in stores.sessions

        # The same names are available after the failed account transaction.
        monkeypatch.setattr(settings_store, "save", real_save)
        retry = complete_setup(self._full_body())
        assert retry["setup_complete"] is True
        for user_id in ("admin", "user"):
            stores.users.pop(user_id, None)
        for username in ("guardadmin", "guarduser"):
            stores.username_claims.pop(f"username:{username}", None)

    def test_rollback_failure_demands_operator_reconciliation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A rollback that cannot prove the pair is its own fails closed."""
        from routes.setup import SetupRollbackError, _rollback_setup_accounts
        from services import username_registry

        def _refuses(_accounts: list[Any]) -> None:
            raise username_registry.UsernameAllocationError("backend refused the rollback")

        monkeypatch.setattr(username_registry, "rollback_users", _refuses)

        with pytest.raises(SetupRollbackError, match="operator reconciliation"):
            _rollback_setup_accounts([object()])

    def test_setup_that_loses_the_username_race_is_refused_409(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another writer claimed a setup name first: bootstrap refuses cleanly."""
        import stores
        from routes.setup import complete_setup
        from services import username_registry

        self._retryable_instance(monkeypatch)

        def _taken(_users: Any) -> None:
            raise username_registry.UsernameTakenError("username is already claimed")

        monkeypatch.setattr(username_registry, "create_users", _taken)

        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == "Username is already taken."
        assert len(stores.users) == 0

    def test_setup_allocation_outage_answers_503(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A storage outage during bootstrap allocation is a retryable 503."""
        import stores
        from routes.setup import complete_setup
        from services import username_registry

        self._retryable_instance(monkeypatch)

        def _outage(_users: Any) -> None:
            raise username_registry.UsernameAllocationError("durable store offline")

        monkeypatch.setattr(username_registry, "create_users", _outage)

        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 503
        assert "could not durably allocate" in exc_info.value.detail
        assert len(stores.users) == 0

    def test_setup_completed_between_check_and_lock_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Guard flipped mid-request: the deterministic shape of a failed
        provisioner whose account writes landed after this request passed
        the fast path. The in-lock re-check must refuse before the claim
        insert — the whole reason the check is repeated under the same lock
        as the claim is that passing it once, outside, proves nothing about
        the state by the time the insert would run."""
        import stores
        from models.schemas import HiveAccount
        from routes import setup as setup_routes
        from routes.setup import complete_setup
        from services.model_store import ModelStore

        guard_results = iter([False, True])
        monkeypatch.setattr(
            setup_routes,
            "_is_setup_complete",
            lambda: next(guard_results, True),
        )
        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))

        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 409
        assert "Setup already complete" in exc_info.value.detail
        # Refused before the claim insert, and before any account exists.
        assert "__hive_setup_claim__" not in stores.sessions
        assert len(stores.users) == 0

    def test_policy_closeout_that_cannot_persist_fails_setup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The #313 close-out write is part of setup's contract: if the
        registration-policy record cannot be persisted, setup must not
        report success — and must stay retryable (the claim is released)."""
        import stores
        from routes.setup import complete_setup
        from services import registration_policy as rp

        self._retryable_instance(monkeypatch)

        def _lost() -> None:
            raise rp.RegistrationPolicyError("simulated write loss")

        monkeypatch.setattr(rp, "close_after_setup", _lost)
        with pytest.raises(HTTPException) as exc_info:
            complete_setup(self._full_body())

        assert exc_info.value.status_code == 503
        assert "registration policy was not persisted" in str(exc_info.value.detail)
        # This test uses an ephemeral store, so the failed run remains
        # retryable; a persisted run retains the claim (covered below).
        assert "__hive_setup_claim__" not in stores.sessions


class TestPersistedSetupIsOneShot:
    """A persisted run: the setup record in the KV store, not the account
    list, is the "setup happened" signal (#313's inversion of #334's
    loud-failure pattern)."""

    def test_setup_is_one_shot_against_the_persisted_record(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        import stores
        from models.schemas import HiveAccount
        from routes import setup as setup_routes
        from services.model_store import JsonStore, ModelStore

        from maistro.state import PersistedStore, State

        state = State(db_path=tmp_path / "one-shot.db")
        persisted = PersistedStore(state)
        persisted.initialize()
        monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))
        kv_sessions = JsonStore("sessions", persisted=persisted)
        kv_sessions.initialize()
        # Restored by hand rather than monkeypatch: the module autouse fixture
        # pops the setup markers from whatever `stores.sessions` is at ITS
        # teardown, which runs after monkeypatch's — popping from a KV store
        # whose State is already closed would raise. Restoring first keeps the
        # fixture's teardown on the ephemeral store it expects.
        original_sessions = stores.sessions
        stores.sessions = kv_sessions
        try:
            body = {
                "hardware_preset": "auto",
                "admin_username": "kv-admin",
                "admin_password": "s3cret-admin",
                "user_username": "kv-user",
                "user_password": "s3cret-user",
            }
            out = setup_routes.complete_setup(body)
            assert out["setup_complete"] is True
            # The durable marker is what the guard reads now, not the users it
            # created: the record is present, so the answer is one-shot.
            assert setup_routes._is_setup_complete() is True

            # A second State reader observes the marker before the original
            # writer is closed. This catches a setup route that only enqueues
            # the marker and reports success before it is durable.
            reader_state = State(db_path=tmp_path / "one-shot.db")
            reader_persisted = PersistedStore(reader_state)
            reader_persisted.initialize()
            reader_sessions = JsonStore("sessions", persisted=reader_persisted)
            reader_sessions.initialize()
            assert "__hive_setup__" in reader_sessions
            reader_state.close()

            with pytest.raises(HTTPException) as exc_info:
                setup_routes.complete_setup({**body, "admin_username": "second-run"})
            assert exc_info.value.status_code == 409
            assert "Setup already complete" in exc_info.value.detail
            # The winner's accounts survived the refused re-run.
            assert stores.users["admin"].username == "kv-admin"
        finally:
            stores.sessions = original_sessions
            state.flush()
            state.close()


class TestLostSetupMarkerCannotReopenBootstrap:
    def test_lost_marker_and_restart_cannot_take_over_persisted_accounts(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        """A marker fault after account writes must fail closed across restart."""
        import stores
        from models.schemas import HiveAccount
        from routes import setup as setup_routes
        from services.model_store import JsonStore, ModelStore

        from maistro.state import PersistedStore, State

        original_users = stores.users
        original_sessions = stores.sessions
        state: State | None = None
        restarted_state: State | None = None
        try:
            db = tmp_path / "lost-setup-marker.db"
            state = State(db_path=db)
            persisted = PersistedStore(state)
            persisted.initialize()
            first_users = ModelStore("users", HiveAccount, persisted=persisted)
            first_users.initialize()
            first_sessions = JsonStore("sessions", persisted=persisted)
            first_sessions.initialize()
            stores.users = first_users
            stores.sessions = first_sessions

            real_put_raw = persisted.put_raw

            def drop_setup_marker(store_name: str, key: str, document: str) -> None:
                if store_name == "sessions" and key == "__hive_setup__":
                    return
                real_put_raw(store_name, key, document)

            # Simulate the real failure shape: account writes are accepted and
            # flushed, but the one-shot completion marker is silently lost.
            monkeypatch.setattr(persisted, "put_raw", drop_setup_marker)
            with pytest.raises(RuntimeError, match="not acknowledged"):
                setup_routes.complete_setup(
                    {
                        "hardware_preset": "auto",
                        "admin_username": "firstadmin",
                        "admin_password": "s3cret-admin",
                        "user_username": "firstuser",
                        "user_password": "s3cret-user",
                    }
                )

            state.close()
            state = None

            # Rehydrate the same stores as a fresh process would. The marker is
            # absent, while both accounts and the retained claim are durable.
            restarted_state = State(db_path=db)
            restarted = PersistedStore(restarted_state)
            restarted.initialize()
            restarted_users = ModelStore("users", HiveAccount, persisted=restarted)
            restarted_users.initialize()
            restarted_sessions = JsonStore("sessions", persisted=restarted)
            restarted_sessions.initialize()
            stores.users = restarted_users
            stores.sessions = restarted_sessions

            assert len(restarted_users) == 2
            assert "__hive_setup__" not in restarted_sessions
            assert "__hive_setup_claim__" in restarted_sessions

            with pytest.raises(HTTPException) as exc_info:
                setup_routes.complete_setup(
                    {
                        "hardware_preset": "auto",
                        "admin_username": "attacker-admin",
                        "admin_password": "s3cret-admin",
                        "user_username": "attacker-user",
                        "user_password": "s3cret-user",
                    }
                )
            assert exc_info.value.status_code == 409
            assert restarted_users["admin"].username == "firstadmin"
        finally:
            stores.users = original_users
            stores.sessions = original_sessions
            if state is not None:
                state.close()
            if restarted_state is not None:
                restarted_state.close()


class TestPersistedSetupMarkerBoundary:
    def test_marker_flush_helper_uses_the_persisted_state_boundary(self) -> None:
        """A persisted bootstrap marker must have an explicit drain boundary."""
        import stores
        from routes import setup as setup_routes

        class _State:
            def __init__(self) -> None:
                self.timeouts: list[float] = []

            def flush(self, *, timeout: float) -> None:
                self.timeouts.append(timeout)

        state = _State()

        config = {"completed_at": "now", "admin_username": "admin"}

        class _Persisted:
            _state = state

            @staticmethod
            def get_raw(store_name: str, key: str) -> str:
                assert (store_name, key) == ("sessions", "__hive_setup__")
                return json.dumps(config, default=str)

        class _Sessions:
            _persisted = _Persisted()

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = _Sessions()._persisted
        try:
            setup_routes._flush_setup_marker(config)
        finally:
            stores.sessions._persisted = original_persisted

        assert state.timeouts == [10.0]

    def test_marker_flush_rejects_a_lost_write(self) -> None:
        """A flush that leaves no marker must not acknowledge setup."""
        import stores
        from routes import setup as setup_routes

        class _State:
            def flush(self, *, timeout: float) -> None:
                return None

        class _Persisted:
            _state = _State()

            @staticmethod
            def get_raw(store_name: str, key: str) -> None:
                return None

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = _Persisted()
        try:
            with pytest.raises(RuntimeError, match="not acknowledged"):
                setup_routes._flush_setup_marker({"admin_username": "admin"})
        finally:
            stores.sessions._persisted = original_persisted

    def test_marker_flush_is_a_no_op_without_a_persisted_backend(self) -> None:
        """No durable backend bound: the marker is memory-only and there is
        nothing to acknowledge, so the helper must return without touching
        an acknowledgement boundary that does not exist."""
        import stores
        from routes import setup as setup_routes

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = None
        try:
            setup_routes._flush_setup_marker({"admin_username": "admin"})
        finally:
            stores.sessions._persisted = original_persisted

    def test_marker_flush_rejects_a_backend_without_a_boundary(self) -> None:
        """A persisted backend that cannot drain-and-read-back must fail
        loudly rather than be silently trusted to have landed the marker:
        an acknowledgement boundary is the entire point of the helper."""
        import stores
        from routes import setup as setup_routes

        class _State:
            """PersistedState-shaped, but with no flush to call."""

        class _Persisted:
            _state = _State()  # no callable flush, no get_raw

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = _Persisted()
        try:
            with pytest.raises(RuntimeError, match="no acknowledgement boundary"):
                setup_routes._flush_setup_marker({"admin_username": "admin"})
        finally:
            stores.sessions._persisted = original_persisted

    async def test_marker_written_to_postgres_is_acknowledged_by_reading_it_back(self) -> None:
        """PostgreSQL commits before the write returns, so there is no queue
        to drain: the acknowledgement is the marker read back from the store."""
        import stores
        from routes import setup as setup_routes

        config = {"completed_at": "now", "admin_username": "admin", "deployment": "cluster"}

        def _write_then_acknowledge() -> None:
            stores.sessions[setup_routes._SETUP_KEY] = config
            setup_routes._flush_setup_marker(config)

        async with pg_conductor() as pg:
            # As the setup route does: from a worker thread, not the event loop.
            await asyncio.to_thread(_write_then_acknowledge)

            stored = await pg.backend.get_raw("sessions", setup_routes._SETUP_KEY)
            assert stored is not None
            assert json.loads(stored) == config

    async def test_postgres_marker_is_acknowledged_whatever_order_its_keys_come_back_in(
        self,
    ) -> None:
        """JSONB does not preserve key order, so the comparison cannot be textual."""
        from routes import setup as setup_routes

        config = {"completed_at": "now", "admin_username": "admin", "deployment": "cluster"}
        reordered = json.dumps(dict(reversed(list(config.items()))))
        assert reordered != json.dumps(config)

        async with pg_conductor() as pg:
            await pg.backend.put_raw("sessions", setup_routes._SETUP_KEY, reordered)

            await asyncio.to_thread(setup_routes._flush_setup_marker, config)

    @pytest.mark.parametrize(
        "stored",
        [None, {"completed_at": "now", "admin_username": "someone-else"}],
        ids=["missing", "different-owner"],
    )
    async def test_postgres_marker_that_does_not_match_is_not_acknowledged(
        self, stored: dict[str, Any] | None
    ) -> None:
        from routes import setup as setup_routes

        config = {"completed_at": "now", "admin_username": "admin"}

        async with pg_conductor() as pg:
            if stored is not None:
                await pg.backend.put_raw("sessions", setup_routes._SETUP_KEY, json.dumps(stored))

            with pytest.raises(RuntimeError, match="not acknowledged"):
                await asyncio.to_thread(setup_routes._flush_setup_marker, config)

    def test_postgres_marker_that_reads_back_unparseable_is_not_acknowledged(self) -> None:
        import stores
        from routes import setup as setup_routes

        class _Persisted:
            backend_kind = "postgres"

            @staticmethod
            def get_raw(store_name: str, key: str) -> str:
                return '{"completed_at": "now", "admin_usern'

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = _Persisted()
        try:
            with pytest.raises(RuntimeError, match="not acknowledged"):
                setup_routes._flush_setup_marker({"admin_username": "admin"})
        finally:
            stores.sessions._persisted = original_persisted

    def test_postgres_backend_that_cannot_read_back_has_no_boundary(self) -> None:
        import stores
        from routes import setup as setup_routes

        class _Persisted:
            backend_kind = "postgres"  # and no get_raw

        original_persisted = stores.sessions._persisted
        stores.sessions._persisted = _Persisted()
        try:
            with pytest.raises(RuntimeError, match="no acknowledgement boundary"):
                setup_routes._flush_setup_marker({"admin_username": "admin"})
        finally:
            stores.sessions._persisted = original_persisted


class TestCorruptedStateFailsClosed:
    """Every unreadable record shape reads as `closed`."""

    class _JunkRecordStore:
        """A record store holding exactly the corrupt document given."""

        def __init__(self, document: str) -> None:
            self._document = document

        @property
        def durable(self) -> bool:
            return False

        def read(self) -> str | None:
            return self._document

        def write(self, document: str) -> None:  # pragma: no cover - read-side fixture
            self._document = document

    @pytest.mark.parametrize(
        "document",
        [
            "not json at all {{{",
            '"closed"',  # valid JSON, not an object
            '{"schema_version": 1, "mode": "banana"}',  # unknown mode
            '{"schema_version": 2, "mode": "closed"}',  # newer build's record
            '{"mode": "open"}',  # missing envelope version
        ],
    )
    def test_corrupt_records_read_as_closed(self, document: str) -> None:
        from services import registration_policy as rp

        rp.configure(store=self._JunkRecordStore(document))

        assert rp.current_mode() == "closed"
        decision = rp.evaluate_registration(None)
        assert decision.allowed is False
        assert decision.reason == "closed"
        view = rp.describe()
        assert view["record_present"] is True
        assert view["record_valid"] is False

    def test_corrupt_record_does_not_stop_an_admin_repair(self) -> None:
        from services import registration_policy as rp

        rp.configure(store=self._JunkRecordStore('{"schema_version": 1, "mode": "banana"}'))
        policy = rp.set_mode("closed", actor="admin:testadmin")
        assert policy["record_valid"] is True
        assert rp.current_mode() == "closed"


class TestRestartDurability:
    """The policy and its invitations are records, not process state."""

    def test_policy_and_invitations_survive_a_restart(self, tmp_path: pathlib.Path) -> None:
        import stores
        from services import registration_policy as rp
        from services.model_store import JsonStore

        from maistro.state import PersistedStore, State

        db = tmp_path / "restart.db"

        first = State(db_path=db)
        persisted_first = PersistedStore(first)
        persisted_first.initialize()
        rp.configure(store=rp.PersistedRegistrationRecordStore(persisted_first))
        invitations_first = JsonStore("registration_invitations", persisted=persisted_first)
        invitations_first.initialize()
        stores.registration_invitations = invitations_first

        rp.set_mode("open", actor="admin:before-restart")
        token = rp.issue_invitation(actor="admin:before-restart")["token"]
        first.flush()
        first.close()

        second = State(db_path=db)
        persisted_second = PersistedStore(second)
        persisted_second.initialize()
        rp.configure(store=rp.PersistedRegistrationRecordStore(persisted_second))
        rehydrated = JsonStore("registration_invitations", persisted=persisted_second)
        rehydrated.initialize()
        stores.registration_invitations = rehydrated

        # Neither an admin's "open" nor the token was process state.
        assert rp.current_mode() == "open"
        assert rp.redeem_invitation(token, username="after-restart") is True
        assert rp.redeem_invitation(token, username="after-restart-2") is False

        # And a restart cannot reopen what an administrator closed.
        rp.set_mode("closed", actor="admin:after-restart")
        second.flush()
        second.close()

        third = State(db_path=db)
        persisted_third = PersistedStore(third)
        persisted_third.initialize()
        rp.configure(store=rp.PersistedRegistrationRecordStore(persisted_third))
        closed_invitations = JsonStore("registration_invitations", persisted=persisted_third)
        closed_invitations.initialize()
        stores.registration_invitations = closed_invitations

        assert rp.current_mode() == "closed"
        third.close()


class TestHostUserRole:
    """The host-assigned role seam (#60): resolved from the user store, never
    a request field; an anonymous actor resolves to no role (fail-closed)."""

    def test_anonymous_actor_resolves_to_no_role(self) -> None:
        from services import registration_policy

        assert registration_policy.host_user_role("") == ""


class TestPublicSurfaceDoesNotLeakAccounts:
    """`/v1/setup/status` publishes the mode, not the user list (#313 AC)."""

    def test_status_has_no_config_and_no_usernames(self) -> None:
        from main import app

        client = TestClient(app)
        r = client.get("/v1/setup/status")

        assert r.status_code == 200
        body = r.json()
        assert body["setup_complete"] is True
        assert body["registration"]["mode"] == "closed"
        assert "config" not in body
        assert "testadmin" not in r.text
        assert "testuser" not in r.text

    def test_public_view_carries_the_mode_only(self) -> None:
        from services import registration_policy as rp

        rp.set_mode("open", actor="admin:test")
        assert rp.public_view() == {"mode": "open"}


class TestExpiredInvitationAccountingAndConcurrentDistinctInvitations:
    """Close remaining #313 and #1248 edge cases: expired-invitation reporting
    and concurrent distinct invitations racing case-variant usernames."""

    def test_describe_excludes_expired_invitations_from_pending_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import registration_policy as rp

        base = datetime.now(UTC)
        monkeypatch.setattr(rp, "_now", lambda: base)
        rp.issue_invitation(actor="admin:test", ttl_seconds=600)
        rp.issue_invitation(actor="admin:test", ttl_seconds=3600)

        # Advance past the first invitation's TTL while the second stays valid.
        monkeypatch.setattr(rp, "_now", lambda: base + timedelta(seconds=1200))
        summary = rp.describe()
        assert summary["pending_invitations"] == 1

    def test_concurrent_distinct_invitations_racing_case_variant_username_create_one_account(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Six distinct invitations racing case variants of one username admit one identity (#313, #1248)."""
        from concurrent.futures import ThreadPoolExecutor

        import stores
        from main import app
        from routes import auth as auth_routes
        from services import registration_policy as rp

        from maistro.security.auth_throttle import AuthLimits, AuthThrottle

        tokens = [rp.issue_invitation(actor="admin:test")["token"] for _ in range(6)]
        variants = ["CaseRace", "caserace", "CASERACE", "CaSeRaCe", "caseRACE", "CASerace"]
        monkeypatch.setattr(
            auth_routes,
            "_REGISTER_THROTTLE",
            AuthThrottle(AuthLimits(per_client=12, per_account=12, global_failures=12)),
        )

        def slow_hash(_password: str) -> str:
            time.sleep(0.05)
            return "test-registration-hash"

        monkeypatch.setattr(auth_routes, "hash_password", slow_hash)
        before = len(stores.users)
        barrier = threading.Barrier(6)

        def attempt(index: int) -> int:
            barrier.wait(timeout=10)
            r = TestClient(app).post(
                "/v1/auth/register", json=_register_body(variants[index], tokens[index])
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(attempt, range(6)))

        assert outcomes.count(200) == 1
        assert outcomes.count(409) == 5
        assert len(stores.users) == before + 1
        matched = [u for u in stores.users.values() if u.username.casefold() == "caserace"]
        assert len(matched) == 1
