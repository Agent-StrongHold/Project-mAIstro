"""One-time external interaction invitation lifecycle (#2713, epic #2703 A4).

Two layers, because the acceptance criteria split cleanly between them:

* the **service** layer owns the credential contract — hashed at rest, pure
  inspection, one conflict-safe redemption, expiry/revocation/version
  invalidation, restart durability — and it is exercised against the shipped
  durable store shape (`maistro.state`), not only the in-memory one;
* the **HTTP** layer owns authority and leakage — who may issue/revoke, which
  verified identity may redeem, that a GET spends or settles nothing, and that
  a redeemed invitation hands out no route authority.

The route tests drive the real FastAPI app and the real canonical store seam
(`services.dag_agents.get_canonical_run_store`), not a mocked service method:
"atomic redemption after identity verification" is a property of the shipped
path, and a mock would only prove the route calls what the test told it to.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from services import interaction_invitations as invitations
from services.interaction_invitations import RecipientIdentity

from maistro.graph import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

pytestmark = [pytest.mark.contract("behavioral")]

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
_RECIPIENT = RecipientIdentity(provider="google", subject="recipient-subject")
_OTHER = RecipientIdentity(provider="google", subject="somebody-else")

_INVITATION_HEADER = "X-Interaction-Invitation"


# --- fixtures --------------------------------------------------------------


def _paused_node_run(run_id: str, node_id: str, ordinal: int, node_run_id: str | None = None):
    node_run = NodeRun(run_id=run_id, node_id=node_id, ordinal=ordinal)
    if node_run_id is not None:
        node_run = node_run.model_copy(update={"node_run_id": node_run_id})
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    return transition_node_run(node_run, RunStatus.PAUSED)


def _paused_record(
    run_id: str,
    *,
    workspace_id: str = "ws-invitation",
    project_id: str = "project-invitation",
    node_id: str = "ask",
    node_run_id: str | None = None,
    request_digest: str | None = None,
    timeout: timedelta | None = None,
) -> DurableRunRecord:
    """A Run paused on one HITL node, the way the durable executor leaves one."""
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="invitation",
        nodes=[Node(node_id=node_id, node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run = transition_run(run, RunStatus.QUEUED)
    run = transition_run(run, RunStatus.RUNNING)
    run = transition_run(run, RunStatus.PAUSED)
    metadata: dict[str, Any] = {"question": "Approve the release?"}
    if request_digest is not None:
        metadata["request_digest"] = request_digest
    pause: dict[str, Any] = {"kind": "hitl", "metadata": metadata}
    if timeout is not None:
        pause["resume_at"] = (_NOW + timeout).isoformat()
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=(node_id,),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {node_id: pause},
        },
    )
    return DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(_paused_node_run(run_id, node_id, 1, node_run_id),),
        version=1,
    )


@pytest.fixture
def store() -> InMemoryDurableRunStore:
    return InMemoryDurableRunStore()


@pytest.fixture(autouse=True)
def _fresh_invitation_ledger():
    """Every test starts with an empty, explicitly in-memory ledger."""
    invitations.reset()
    yield
    invitations.reset()


def _issue(run_store: Any, run_id: str = "run-invitation", **kwargs: Any):
    options: dict[str, Any] = {
        "run_id": run_id,
        "node_id": "ask",
        "recipient": _RECIPIENT,
        "issued_by": "admin",
        "at": _NOW,
    }
    options.update(kwargs)
    return asyncio.run(invitations.issue_invitation(run_store, **options))


# --- credential contract ---------------------------------------------------


def test_issue_binds_the_live_pause_and_stores_only_a_digest(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))

    issued = _issue(store, delivery_contact="someone@example.test", ttl_seconds=900)

    stored = invitations.resolve_invitation(issued.invitation_id)
    assert stored.run_id == "run-invitation"
    assert stored.node_id == "ask"
    assert stored.workspace_id == "ws-invitation"
    assert stored.project_id == "project-invitation"
    assert stored.recipient == _RECIPIENT
    assert stored.request_version == issued.request_version
    assert stored.expires_at == _NOW + timedelta(seconds=900)

    # The durable rows are keyed by the digest and cannot be read back out as
    # usable invitations: the token appears nowhere in stored state.
    digest = hashlib.sha256(issued.token.encode()).hexdigest()
    record = invitations._store.get(invitations.INVITATION_KEY_PREFIX + digest)
    assert record is not None
    assert issued.token not in record
    for key in invitations._store.iter_keys():
        document = invitations._store.get(key)
        assert document is None or issued.token not in document


def test_issue_refuses_a_run_that_is_not_waiting_on_a_human(store) -> None:
    with pytest.raises(invitations.InvitationUnavailable):
        _issue(store, run_id="run-absent")


def test_request_version_tracks_the_paused_request_not_the_record_clock(store) -> None:
    record = _paused_record("run-invitation", request_digest="digest-a")
    first = invitations.interaction_version(record, "ask")

    # Unrelated progress elsewhere on the Run (the optimistic record version)
    # must not expire a valid invitation.
    bumped = record.model_copy(update={"version": 7})
    assert invitations.interaction_version(bumped, "ask") == first

    # A re-paused request (a new NodeRun and/or a new request digest) does.
    repaused = _paused_record(
        "run-invitation", node_run_id="node-run-second", request_digest="digest-b"
    )
    assert invitations.interaction_version(repaused, "ask") != first


# --- inspection never spends ----------------------------------------------


def test_inspection_never_consumes(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)

    for _ in range(5):
        preview = asyncio.run(
            invitations.inspect_invitation(
                store, issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
        assert preview.status == "pending"
    # The invitation is still spendable after every read.
    result = asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    assert result.replayed is False


def test_inspection_does_not_disclose_a_foreign_invitation(store) -> None:
    """A forwarded link's preview is indistinguishable from any dead token."""
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)

    preview = asyncio.run(
        invitations.inspect_invitation(store, issued.token, recipient_bindings=[_OTHER], at=_NOW)
    )
    assert preview.status == "unavailable"

    malformed = asyncio.run(invitations.inspect_invitation(store, "not a token!", at=_NOW))
    assert malformed.status == "unavailable"


# --- redemption ------------------------------------------------------------


def test_redeem_is_single_use_and_idempotent_for_the_same_recipient(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)

    first = asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    retry = asyncio.run(
        invitations.redeem_invitation(
            store,
            token=issued.token,
            recipient_bindings=[_RECIPIENT],
            at=_NOW + timedelta(minutes=1),
        )
    )
    assert first.replayed is False
    assert retry.replayed is True
    assert retry.receipt_id == first.receipt_id
    assert retry.redeemed_at == first.redeemed_at, "a retry must not re-stamp the decision"


def test_forwarded_link_is_refused_without_spending_the_invitation(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)

    with pytest.raises(invitations.InvitationBindingMismatch):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_OTHER], at=_NOW
            )
        )
    with pytest.raises(invitations.InvitationBindingMismatch):
        asyncio.run(
            invitations.redeem_invitation(store, token=issued.token, recipient_bindings=[], at=_NOW)
        )

    # The refusal was not a consumption: the invited recipient still redeems.
    result = asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    assert result.replayed is False


def test_a_spent_invitation_refuses_a_different_identity(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)
    asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )

    with pytest.raises(invitations.InvitationBindingMismatch):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_OTHER], at=_NOW
            )
        )


def test_concurrent_redemption_has_exactly_one_winner(store) -> None:
    """Eight racers, one token: one redemption record, one receipt id."""
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)
    ready = threading.Barrier(8)
    results: list[Any] = []
    errors: list[BaseException] = []

    def _race() -> None:
        ready.wait()
        try:
            results.append(
                asyncio.run(
                    invitations.redeem_invitation(
                        store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
                    )
                )
            )
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=_race) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 8
    assert {result.receipt_id for result in results} == {results[0].receipt_id}
    assert sum(1 for result in results if not result.replayed) == 1
    markers = [
        key
        for key in invitations._store.iter_keys()
        if key.startswith(invitations.REDEMPTION_KEY_PREFIX)
    ]
    assert len(markers) == 1


def test_expiry_revocation_and_reissue_all_invalidate(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    long_lived = _issue(store, ttl_seconds=3600)
    expired = _issue(store, ttl_seconds=300)

    preview = asyncio.run(
        invitations.inspect_invitation(
            store, expired.token, recipient_bindings=[_RECIPIENT], at=_NOW + timedelta(seconds=301)
        )
    )
    assert preview.status == "unavailable"
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store,
                token=expired.token,
                recipient_bindings=[_RECIPIENT],
                at=_NOW + timedelta(seconds=301),
            )
        )

    invitations.revoke_invitation(long_lived.invitation_id, revoked_by="admin", at=_NOW)
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=long_lived.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    # Revoking is idempotent and never re-stamps when access ended.
    again = invitations.revoke_invitation(
        long_lived.invitation_id, revoked_by="another-admin", at=_NOW + timedelta(minutes=5)
    )
    assert again.revoked_at == _NOW
    assert again.revoked_by == "admin"

    fresh = _issue(store)
    successor = asyncio.run(
        invitations.reissue_invitation(
            store, fresh.invitation_id, issued_by="admin", at=_NOW + timedelta(seconds=10)
        )
    )
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=fresh.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    assert successor.token != fresh.token
    result = asyncio.run(
        invitations.redeem_invitation(
            store,
            token=successor.token,
            recipient_bindings=[_RECIPIENT],
            at=_NOW + timedelta(seconds=10),
        )
    )
    assert result.replayed is False


def test_answered_or_repaused_interaction_invalidates_the_invitation(store) -> None:
    record = _paused_record("run-invitation")
    asyncio.run(store.create(record))
    issued = _issue(store)

    repaused = _paused_record("run-invitation", node_run_id="node-run-after-repause")
    asyncio.run(store.update(repaused.model_copy(update={"version": 2})))

    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    preview = asyncio.run(
        invitations.inspect_invitation(
            store, issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    assert preview.status == "unavailable"


def test_invitation_cannot_outlive_the_pause_deadline(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation", timeout=timedelta(seconds=60))))
    issued = _issue(store, ttl_seconds=3600)

    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store,
                token=issued.token,
                recipient_bindings=[_RECIPIENT],
                at=_NOW + timedelta(seconds=61),
            )
        )


def test_listing_reports_status_without_tokens(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)
    asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )

    views = invitations.list_invitations(run_id="run-invitation", at=_NOW)
    assert [view.status for view in views] == ["redeemed"]
    assert issued.token not in repr(views)


def test_listing_reports_ttl_expiry_as_expired_not_revoked(store) -> None:
    """Ordinary TTL expiry is not an explicit revocation (#2713).

    The first cut read every expired invitation as ``revoked`` (``_dead`` is
    true for expiry too), which made the operator listing unable to tell a
    natural end from an operator action and left the ``expired`` status
    unreachable. Expiration must be evaluated before the revocation marker
    when the listing status is derived.
    """
    asyncio.run(store.create(_paused_record("run-invitation")))
    _issue(store, ttl_seconds=300)

    later = _NOW + timedelta(seconds=301)
    assert [
        view.status for view in invitations.list_invitations(run_id="run-invitation", at=later)
    ] == ["expired"]


def test_redemption_and_revocation_survive_a_restart(store, tmp_path: Path) -> None:
    from maistro.state import PersistedStore, State

    db = tmp_path / "invitations.db"
    asyncio.run(store.create(_paused_record("run-invitation")))

    first_state = State(db_path=db)
    first = PersistedStore(first_state)
    first.initialize()
    invitations.reset(store=invitations.PersistedInvitationRecordStore(first))
    try:
        issued = _issue(store)
        revoked = _issue(store)
        landed = asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
        invitations.revoke_invitation(revoked.invitation_id, revoked_by="admin", at=_NOW)
    finally:
        first_state.close()

    second_state = State(db_path=db)
    second = PersistedStore(second_state)
    second.initialize()
    invitations.reset(store=invitations.PersistedInvitationRecordStore(second))
    try:
        # A spent token stays spent across a restart: this is the safe-retry
        # path, not a second redemption.
        retry = asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
        assert retry.replayed is True
        assert retry.receipt_id == landed.receipt_id
        # And a revoked one stays revoked.
        with pytest.raises(invitations.InvitationUnavailable):
            asyncio.run(
                invitations.redeem_invitation(
                    store, token=revoked.token, recipient_bindings=[_RECIPIENT], at=_NOW
                )
            )
    finally:
        second_state.close()


# --- HTTP door: authority, leakage, and GET safety -------------------------


@pytest.fixture
def ephemeral_users():
    """A second ordinary account whose OIDC link this test controls."""
    import stores

    created: list[str] = []
    linked: list[str] = []

    def _make(user_id: str, *, provider: str, subject: str) -> TestClient:
        from datetime import UTC as _UTC
        from datetime import datetime as _datetime

        from services.oauth_login import _identity_link_key

        if user_id not in stores.users:
            stores.users[user_id] = stores.users._model_class(
                id=user_id,
                username=user_id,
                password_hash=("$2b$12$hmpbR.C6bkLEJ4d9PYzoqOthlZNKk.WOSjXnLxHpC0Y3S6sgdYfPq"),
                role="user",
                is_active=True,
                permissions=[],
                created_at=_datetime.now(_UTC),
            )
            created.append(user_id)
        key = _identity_link_key(provider, subject)
        stores.oauth_identity_links[key] = {
            "provider": provider,
            "subject": subject,
            "local_user_id": user_id,
        }
        linked.append(key)
        from main import app

        client = TestClient(app)
        response = client.post("/v1/auth/login", json={"username": user_id, "password": "testpass"})
        assert response.status_code == 200
        return client

    yield _make
    for key in linked:
        stores.oauth_identity_links.pop(key, None)
    for user_id in created:
        stores.users.pop(user_id, None)


@pytest.fixture
def seeded_run(admin_client, monkeypatch: pytest.MonkeyPatch):
    """Canonical store seam plus a Run paused in an admin-owned Workspace."""
    from services import dag_agents
    from services.workspace_authority import canonical_store_for_tests, create_workspace

    run_store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: run_store)
    created: list[str] = []

    async def _seed(run_id: str, **kwargs: Any) -> tuple[str, str]:
        workspace = await create_workspace(
            creator_user_id="admin",
            name=f"Invitation Workspace-{run_id}",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
        root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
        await run_store.create(
            _paused_record(run_id, workspace_id=workspace.id, project_id=root.project_id, **kwargs)
        )
        created.append(run_id)
        return workspace.id, root.project_id

    yield admin_client, run_store, _seed
    for run_id in created:
        run_store._rows.pop(run_id, None)


def _issue_over_http(client: TestClient, run_id: str, **body: Any) -> Any:
    payload: dict[str, Any] = {
        "provider": _RECIPIENT.provider,
        "subject": _RECIPIENT.subject,
    }
    payload.update(body)
    return client.post(f"/v1/hitl/{run_id}/ask/invitations", json=payload)


def test_issuing_requires_answer_authority_and_a_pending_pause(seeded_run) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))

    from main import app

    unscoped = TestClient(app)
    login = unscoped.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert login.status_code == 200
    assert _issue_over_http(unscoped, "run-http").status_code == 403

    issued = _issue_over_http(client, "run-http")
    assert issued.status_code == 200
    body = issued.json()
    assert body["token"] and body["invitation_id"]
    assert issued.headers["cache-control"] == "no-store"
    assert issued.headers["referrer-policy"] == "no-referrer"


def test_preview_get_never_consumes_and_a_scanner_gets_nothing(seeded_run, ephemeral_users) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]

    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)
    for _ in range(3):
        preview = invitee.get(
            "/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token}
        )
        assert preview.status_code == 200
        assert preview.json()["status"] == "pending"

    # A mail scanner has no session: it reaches nothing and spends nothing.
    from main import app

    scanner = TestClient(app)
    leaked = scanner.get("/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token})
    assert leaked.status_code == 401
    # GET is not a redemption verb, whichever URL a prefetcher guesses.
    assert scanner.get("/v1/auth/interaction-access/redeem").status_code in {401, 405}

    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert redeemed.status_code == 200
    assert redeemed.json()["replayed"] is False
    assert redeemed.headers["cache-control"] == "no-store"


def test_forwarded_link_is_refused_over_http_and_remains_spendable(
    seeded_run, ephemeral_users
) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]

    bystander = ephemeral_users("bystander", provider=_RECIPIENT.provider, subject="other-subject")
    refused = bystander.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert refused.status_code == 403

    # Still unspent, so the real recipient can use it.
    preview = bystander.get(
        "/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token}
    )
    assert preview.json()["status"] == "unavailable"
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)
    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert redeemed.status_code == 200
    assert redeemed.json()["receipt_id"]


def test_redeem_requires_a_verified_federated_identity(seeded_run) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]

    # `testuser` holds a password session but no OIDC link, so there is no
    # stable verified identity to bind the invitation to.
    from main import app

    unlinked = TestClient(app)
    unlinked.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    refused = unlinked.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert refused.status_code == 403
    assert "verified federated identity" in refused.json()["detail"]


def test_revoked_and_reissued_invitations_over_http(seeded_run, ephemeral_users) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))
    issued = _issue_over_http(client, "run-http").json()

    listing = client.get("/v1/hitl/invitations", params={"run_id": "run-http"})
    assert listing.status_code == 200
    rows = listing.json()
    assert [row["invitation_id"] for row in rows] == [issued["invitation_id"]]
    assert "token" not in repr(rows)

    revoked = client.post(f"/v1/hitl/invitations/{issued['invitation_id']}/revoke")
    assert revoked.status_code == 200

    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)
    assert (
        invitee.post(
            "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: issued["token"]}
        ).status_code
        == 404
    )

    fresh = _issue_over_http(client, "run-http").json()
    successor = client.post(f"/v1/hitl/invitations/{fresh['invitation_id']}/reissue")
    assert successor.status_code == 200
    new_token = successor.json()["token"]
    assert new_token != fresh["token"]
    assert (
        invitee.post(
            "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: fresh["token"]}
        ).status_code
        == 404
    )
    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: new_token}
    )
    assert redeemed.status_code == 200


def test_retried_redemption_returns_the_same_receipt_over_http(seeded_run, ephemeral_users) -> None:
    client, _store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    first = invitee.post("/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token})
    second = invitee.post("/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token})
    assert first.status_code == second.status_code == 200
    assert first.json()["receipt_id"] == second.json()["receipt_id"]
    assert second.json()["replayed"] is True


def test_no_route_carries_the_invitation_token_in_its_url() -> None:
    """A one-time credential must not be able to reach logs or referrers.

    The token is a header/body credential, so no path template may accept it —
    a URL segment would land in reverse-proxy access logs and (once rendered)
    in every outbound ``Referer`` header.
    """
    from main import app

    from maistro_server.api.route_table import iter_effective_routes

    access_paths = []
    invitation_paths = []
    for row in iter_effective_routes(app.routes):
        path = str(row[0] if isinstance(row, tuple) else row.path)
        assert "token" not in path.lower()
        if path.startswith("/v1/hitl") and "invitation" in path:
            invitation_paths.append(path)
        if path.startswith("/v1/auth/interaction-access"):
            access_paths.append(path)
            assert "{" not in path, "the invitation credential must not be a path parameter"
    assert sorted(access_paths) == [
        "/v1/auth/interaction-access/preview",
        "/v1/auth/interaction-access/redeem",
    ]
    # The whole interaction-invitation surface, pinned (account registration
    # invitations are #313's separate feature). A new route that carried the
    # credential in a path segment — where a reverse-proxy access log and every
    # outbound Referer would read it — would appear here as an identity nobody
    # reviewed.
    assert sorted(invitation_paths) == [
        "/v1/hitl/invitations",
        "/v1/hitl/invitations/{invitation_id}/reissue",
        "/v1/hitl/invitations/{invitation_id}/revoke",
        "/v1/hitl/{run_id}/{node_id}/invitations",
    ]


# --- the durable ledger (production store shape) ---------------------------


class _LedgerPersisted:
    """The `PersistedStore` seam this module calls, with a failure switch.

    Dict-backed but reached through the same raw methods, so the shipped
    `PersistedInvitationRecordStore` code runs — including the health witness
    and the typed refusal when the writer says no. It implements *only* the
    insert-if-absent seam on purpose: an overwrite method the ledger does not
    use would let this file pass while the module quietly grew a rewrite path.
    """

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}
        self.refuse = False

    @staticmethod
    def _key(store_name: str, key: str) -> str:
        return f"{store_name}/{key}"

    def get_raw(self, store_name: str, key: str) -> str | None:
        return self.rows.get(self._key(store_name, key))

    def put_raw_if_absent(self, store_name: str, key: str, value: str) -> bool:
        if self.refuse:
            raise TimeoutError("timed out waiting for conflict-safe state insert")
        composite = self._key(store_name, key)
        if composite in self.rows:
            return False
        self.rows[composite] = value
        return True

    def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        prefix = f"{store_name}/"
        return [
            (key.removeprefix(prefix), value)
            for key, value in self.rows.items()
            if key.startswith(prefix)
        ]


def test_the_ledger_exposes_no_overwrite_primitive() -> None:
    """A spent, revoked or expired row cannot be edited back to life.

    The lifecycle's guarantees all rest on records being append-only: if any
    store the ledger can be configured with offered an unconditional write, a
    later bug could un-spend a token or un-revoke an invitation. Refusing to
    offer one is stronger than documenting not to use it.
    """
    stores = (
        invitations.EphemeralInvitationRecordStore(),
        invitations.PersistedInvitationRecordStore(object()),
    )
    for store in stores:
        assert not hasattr(store, "put"), "the invitation ledger must stay insert-only"
        assert hasattr(store, "put_if_absent")
    assert not hasattr(invitations.InvitationRecordStore, "put")


def test_the_persisted_ledger_lists_statuses_and_stores_only_digests(store) -> None:
    """`list_invitations` against the shipped store shape, not only the test one.

    The listing is what an operator actually uses, and on the durable path it
    reads through `list_all_raw`; proving it only against the in-memory dict
    would leave the production read unexercised.
    """
    asyncio.run(store.create(_paused_record("run-invitation")))
    persisted = _LedgerPersisted()
    invitations.reset(store=invitations.PersistedInvitationRecordStore(persisted))
    assert invitations.durable() is True

    issued = _issue(store)
    assert [
        view.status for view in invitations.list_invitations(run_id="run-invitation", at=_NOW)
    ] == ["pending"]

    landed = asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    assert landed.replayed is False
    assert [
        view.status for view in invitations.list_invitations(run_id="run-invitation", at=_NOW)
    ] == ["redeemed"]

    for key, document in persisted.rows.items():
        assert issued.token not in key
        assert issued.token not in document


def test_a_refused_durable_write_fails_closed_and_is_witnessed(store) -> None:
    """A store refusal is not a spent token, and it is not an invisible one.

    Two properties at once: the caller gets a typed `InvitationStateConflict`
    (which the routes map to a 503) instead of a success it cannot honour, and
    the persistence-health family `/health` names records the failure. Calling
    this ledger "durable-ack" while its refusals went unrecorded is exactly
    the stale mode label #333 exists to prevent.
    """
    from services import persistence_health

    asyncio.run(store.create(_paused_record("run-invitation")))
    persisted = _LedgerPersisted()
    invitations.reset(store=invitations.PersistedInvitationRecordStore(persisted))
    persistence_health.reset_for_tests()
    family = persistence_health.FAMILY_INTERACTION_INVITATIONS
    try:
        issued = _issue(store)
        assert persistence_health.recovery_report()[family] == persistence_health.RECOVERY_OK

        persisted.refuse = True
        with pytest.raises(invitations.InvitationStateConflict):
            _issue(store, ttl_seconds=900)
        with pytest.raises(invitations.InvitationStateConflict):
            asyncio.run(
                invitations.redeem_invitation(
                    store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
                )
            )
        assert (
            persistence_health.recovery_report()[family] == persistence_health.RECOVERY_WRITE_FAILED
        )

        # Nothing was claimed and nothing was spent: once the writer recovers,
        # the same token redeems exactly once, as the first redemption rather
        # than a replay of one that never landed.
        persisted.refuse = False
        landed = asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
        assert landed.replayed is False
        assert persistence_health.recovery_report()[family] == persistence_health.RECOVERY_RECOVERED
    finally:
        persistence_health.reset_for_tests()


def test_concurrent_redemption_on_the_durable_ledger_has_one_winner(store, tmp_path) -> None:
    """The race is decided by real SQLite, not by the in-memory test lock."""
    from maistro.state import PersistedStore, State

    asyncio.run(store.create(_paused_record("run-invitation")))
    state = State(db_path=tmp_path / "invitations-concurrent.db")
    persisted = PersistedStore(state)
    persisted.initialize()
    invitations.reset(store=invitations.PersistedInvitationRecordStore(persisted))
    try:
        issued = _issue(store)
        ready = threading.Barrier(6)
        results: list[Any] = []
        errors: list[BaseException] = []

        def _race() -> None:
            ready.wait()
            try:
                results.append(
                    asyncio.run(
                        invitations.redeem_invitation(
                            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
                        )
                    )
                )
            except BaseException as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=_race) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert len(results) == 6
        assert {result.receipt_id for result in results} == {results[0].receipt_id}
        assert sum(1 for result in results if not result.replayed) == 1
        markers = [
            key
            for key, _value in persisted.list_all_raw(invitations.STORE_NAME)
            if key.startswith(invitations.REDEMPTION_KEY_PREFIX)
        ]
        assert len(markers) == 1
    finally:
        state.close()


# --- HTTP: reads write nothing, redemption grants nothing ------------------


def test_preview_and_listing_write_nothing_to_the_ledger_or_the_record(
    seeded_run, ephemeral_users
) -> None:
    """A scanner's GET cannot consume or approve: proven structurally.

    A status assertion alone would still pass for a GET that wrote a spend
    marker or bumped the record. So this compares the entire ledger key set and
    the canonical record's optimistic version before and after every read verb
    on the surface — invitee preview, operator listing, unauthenticated
    scanner — and only then redeems.
    """
    client, run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    ledger_before = sorted(invitations._store.iter_keys())
    assert len(ledger_before) >= 2, "issuance must have written the ledger this test protects"
    record_before = asyncio.run(run_store.get("run-http"))

    for _ in range(3):
        preview = invitee.get(
            "/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token}
        )
        assert preview.status_code == 200
        assert preview.json()["status"] == "pending"
    assert client.get("/v1/hitl/invitations", params={"run_id": "run-http"}).status_code == 200

    from main import app

    scanner = TestClient(app)
    scanner_read = scanner.get(
        "/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token}
    )
    assert scanner_read.status_code == 401

    assert sorted(invitations._store.iter_keys()) == ledger_before
    record_after = asyncio.run(run_store.get("run-http"))
    assert record_after.version == record_before.version
    assert record_after.run.status is RunStatus.PAUSED

    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert redeemed.status_code == 200
    assert redeemed.json()["replayed"] is False


def test_redemption_settles_nothing_and_grants_no_authority(seeded_run, ephemeral_users) -> None:
    """A redeemed invitation is a receipt, not an approval and not a role.

    "A forwarded link cannot grant authority" only means something if the
    *successful* redemption also grants nothing: if spending a token could
    resume a Run, then anyone holding one — forwarded or not — would hold
    execution authority. So the canonical record must be untouched, the invitee
    must still be refused on every answer/issuer route, and the only settlement
    path must remain `routes/hitl.py`.
    """
    client, run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    before = asyncio.run(run_store.get("run-http"))
    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert redeemed.status_code == 200

    after = asyncio.run(run_store.get("run-http"))
    assert after.version == before.version
    assert after.run.status is RunStatus.PAUSED, "redemption must not settle the NodeRun"

    assert (
        invitee.post("/v1/hitl/run-http/ask/answer", json={"answer": "approve"}).status_code == 403
    )
    assert invitee.post("/v1/hitl/run-http/ask/cancel").status_code == 403
    assert invitee.get("/v1/hitl/invitations", params={"run_id": "run-http"}).status_code == 403

    answered = client.post("/v1/hitl/run-http/ask/answer", json={"answer": "approve"})
    assert answered.status_code == 200
    assert answered.json()["run_status"] != RunStatus.PAUSED.value


def test_an_invitation_id_grants_no_issuer_authority(seeded_run) -> None:
    """Knowing an invitation id must not let a caller revoke or reissue it.

    Reissue hands back a fresh one-time token, so an id-guessing caller would
    mint the very credential it is trying to spend. Both issuer mutations
    re-derive the Run's tenant from canonical state and refuse anyone without
    answer authority over it — and a refusal must leave the ledger untouched.
    """
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    issued = _issue_over_http(client, "run-http").json()

    from main import app

    unscoped = TestClient(app)
    login = unscoped.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert login.status_code == 200

    assert unscoped.get("/v1/hitl/invitations", params={"run_id": "run-http"}).status_code == 403
    assert (
        unscoped.post(f"/v1/hitl/invitations/{issued['invitation_id']}/revoke").status_code == 403
    )
    assert (
        unscoped.post(f"/v1/hitl/invitations/{issued['invitation_id']}/reissue").status_code == 403
    )

    rows = client.get("/v1/hitl/invitations", params={"run_id": "run-http"}).json()
    assert [row["invitation_id"] for row in rows] == [issued["invitation_id"]]
    assert [row["status"] for row in rows] == ["pending"]


def test_the_token_never_reaches_the_audit_trail(seeded_run, ephemeral_users) -> None:
    """Leakage in logs is refused: the trail names the invitation, never the key.

    The audit log is paged by other principals and exported; a token in a
    detail field would be a second delivery channel for a credential that is
    meant to be shown once. The digest is refused too — it is the ledger's key,
    so logging it logs the record.
    """
    import stores

    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    issued = _issue_over_http(client, "run-http").json()
    token = issued["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)
    redeemed = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
    )
    assert redeemed.status_code == 200

    named = [
        entry
        for entry in stores.audit_log.values()
        if isinstance(entry, dict)
        and str(entry.get("action", "")).startswith("interaction_invitation")
        and isinstance(entry.get("detail"), dict)
        and entry["detail"].get("invitation_id") == issued["invitation_id"]
    ]
    assert {entry["action"] for entry in named} == {
        "interaction_invitation_issued",
        "interaction_invitation_redeemed",
    }
    encoded = json.dumps(named)
    assert issued["invitation_id"] in encoded, "the redacted reference is what gets recorded"
    assert token not in encoded
    assert hashlib.sha256(token.encode("utf-8")).hexdigest() not in encoded


# --- damaged and contradictory ledger state (fail closed) -----------------


class _RawLedger:
    """A ledger the tests can plant arbitrary rows in.

    Production cannot overwrite anything: the shipped seam is insert-only. This
    double exists so the module's *reads* of a damaged, foreign-version or
    self-contradictory durable record can be proven to fail closed, which is
    the only way such a record can ever arrive (an older build, a torn file).
    """

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}

    @property
    def durable(self) -> bool:
        return True

    def get(self, key: str) -> str | None:
        return self.rows.get(key)

    def put_if_absent(self, key: str, document: str) -> bool:
        if key in self.rows:
            return False
        self.rows[key] = document
        return True

    def iter_keys(self) -> list[str]:
        return list(self.rows)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def test_a_damaged_or_foreign_shaped_invitation_reads_as_unavailable(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    ledger = _RawLedger()
    invitations.reset(store=ledger)

    corrupt = "a" * 43
    ledger.rows[invitations.INVITATION_KEY_PREFIX + _digest(corrupt)] = "{ not json"
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=corrupt, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    preview = asyncio.run(
        invitations.inspect_invitation(store, corrupt, recipient_bindings=[_RECIPIENT], at=_NOW)
    )
    assert preview.status == "unavailable"

    future_version = invitations.InteractionInvitation(
        schema_version=invitations.SCHEMA_VERSION + 1,
        invitation_id="f" * 16,
        workspace_id="ws-invitation",
        project_id="project-invitation",
        run_id="run-invitation",
        node_id="ask",
        node_run_id="node-run-1",
        request_version="some-version",
        recipient=_RECIPIENT,
        issued_at=_NOW,
        expires_at=_NOW + timedelta(hours=1),
        issued_by="admin",
    )
    foreign = "b" * 43
    ledger.rows[invitations.INVITATION_KEY_PREFIX + _digest(foreign)] = (
        future_version.model_dump_json()
    )
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=foreign, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    # A row nobody can read is neither listed nor redeemable, and it is not
    # treated as an outstanding invitation.
    assert invitations.list_invitations(at=_NOW) == []


def test_damaged_markers_are_never_read_as_not_revoked_and_not_spent(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    ledger = _RawLedger()
    invitations.reset(store=ledger)
    issued = _issue(store)
    digest = _digest(issued.token)

    # A spend marker that cannot be read means "may already be spent".
    ledger.rows[invitations.REDEMPTION_KEY_PREFIX + digest] = "{ corrupt"
    with pytest.raises(invitations.InvitationStateConflict):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    assert (
        asyncio.run(
            invitations.inspect_invitation(
                store, issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        ).status
        == "unavailable"
    )
    assert [
        view.status for view in invitations.list_invitations(run_id="run-invitation", at=_NOW)
    ] == ["redeemed"]

    # Now the revocation marker: an unreadable one must not resurrect the
    # invitation, and a damaged expiry must not read as "outstanding".
    other = _issue(store, ttl_seconds=3600)
    other_digest = _digest(other.token)
    ledger.rows[invitations.REVOCATION_KEY_PREFIX + other_digest] = "{ corrupt"
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=other.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    assert (
        asyncio.run(
            invitations.inspect_invitation(
                store, other.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        ).status
        == "unavailable"
    )
    assert [
        view.status
        for view in invitations.list_invitations(run_id="run-invitation", at=_NOW)
        if view.invitation_id == other.invitation_id
    ] == ["revoked"]


def test_a_contradictory_spend_marker_refuses_instead_of_handing_out_a_receipt(
    store,
) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    ledger = _RawLedger()
    invitations.reset(store=ledger)
    issued = _issue(store)
    digest = _digest(issued.token)
    forged = invitations.InvitationRedemptionRecord(
        invitation_id=issued.invitation_id,
        run_id="another-run",
        node_id="another-node",
        node_run_id="another-node-run",
        request_version="another-version",
        recipient=_OTHER,
        redeemed_at=_NOW,
        receipt_id="forged-receipt",
    )
    ledger.rows[invitations.REDEMPTION_KEY_PREFIX + digest] = forged.model_dump_json()

    with pytest.raises(invitations.InvitationReplayRefused):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )
    # And the forged record is not usable as a listing either: the invitation
    # simply is not outstanding any more.
    assert issued.token not in repr(invitations.list_invitations(run_id="run-invitation", at=_NOW))


def test_naive_and_out_of_range_inputs_are_refused_before_any_write(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    naive = _NOW.replace(tzinfo=None)
    with pytest.raises(ValueError, match="timezone"):
        asyncio.run(
            invitations.issue_invitation(
                store,
                run_id="run-invitation",
                node_id="ask",
                recipient=_RECIPIENT,
                issued_by="admin",
                at=naive,
            )
        )
    with pytest.raises(ValueError, match="issued_by"):
        asyncio.run(
            invitations.issue_invitation(
                store,
                run_id="run-invitation",
                node_id="ask",
                recipient=_RECIPIENT,
                issued_by="   ",
                at=_NOW,
            )
        )
    for bad_ttl in (30, invitations.MAX_INVITATION_TTL_SECONDS + 1, True, "3600"):
        with pytest.raises(ValueError):
            asyncio.run(
                invitations.issue_invitation(
                    store,
                    run_id="run-invitation",
                    node_id="ask",
                    recipient=_RECIPIENT,
                    issued_by="admin",
                    ttl_seconds=bad_ttl,  # type: ignore[arg-type]
                    at=_NOW,
                )
            )
    with pytest.raises(ValueError):
        asyncio.run(
            invitations.issue_invitation(
                store,
                run_id="run-invitation",
                node_id="ask",
                recipient=_RECIPIENT,
                issued_by="admin",
                delivery_contact="x" * 400,
                at=_NOW,
            )
        )
    with pytest.raises(ValueError):
        asyncio.run(
            invitations.issue_invitation(
                store,
                run_id="run-invitation",
                node_id="ask",
                recipient=_RECIPIENT,
                issued_by="admin",
                delivery_contact="bad\ncontact",
                at=_NOW,
            )
        )
    assert invitations.list_invitations(at=_NOW) == []


def _resumed_record(run_id: str) -> Any:
    """The same interaction after its Run left PAUSED (answered, resumed)."""
    record = _paused_record(run_id)
    resumed = record.run.model_copy(update={"status": RunStatus.RUNNING})
    return record.model_copy(update={"run": resumed, "version": 2})


def test_revocation_input_and_state_rules(store) -> None:
    asyncio.run(store.create(_paused_record("run-invitation")))
    ledger = _RawLedger()
    invitations.reset(store=ledger)
    issued = _issue(store)

    with pytest.raises(ValueError, match="unknown revocation reason"):
        invitations.revoke_invitation(
            issued.invitation_id, revoked_by="admin", reason="un-revoke", at=_NOW
        )
    with pytest.raises(ValueError, match="revoked_by is required"):
        invitations.revoke_invitation(issued.invitation_id, revoked_by=" ", at=_NOW)
    with pytest.raises(invitations.InvitationUnavailable):
        invitations.revoke_invitation("ffffffffffffffff", revoked_by="admin", at=_NOW)
    naive = _NOW.replace(tzinfo=None)
    with pytest.raises(ValueError, match="timezone"):
        invitations.revoke_invitation(issued.invitation_id, revoked_by="admin", at=naive)

    # An empty index value is not a digest: the id resolves to nothing, and an
    # id whose digest names an unreadable row resolves to nothing either.
    ledger.rows[invitations.INDEX_KEY_PREFIX + "deadbeefdeadbeef"] = ""
    with pytest.raises(invitations.InvitationUnavailable):
        invitations.resolve_invitation("deadbeefdeadbeef")
    ledger.rows[invitations.INDEX_KEY_PREFIX + "abcdefabcdefabcdef"] = "not-a-digest"
    with pytest.raises(invitations.InvitationUnavailable):
        invitations.resolve_invitation("abcdefabcdefabcdef")


def test_reissue_validates_before_it_revokes(store) -> None:
    """A typo in the successor's ttl must not kill the outstanding invitation."""
    asyncio.run(store.create(_paused_record("run-invitation")))
    issued = _issue(store)

    with pytest.raises(ValueError):
        asyncio.run(
            invitations.reissue_invitation(
                store, issued.invitation_id, issued_by="admin", ttl_seconds=1, at=_NOW
            )
        )
    still_live = asyncio.run(
        invitations.redeem_invitation(
            store, token=issued.token, recipient_bindings=[_RECIPIENT], at=_NOW
        )
    )
    assert still_live.replayed is False

    # And a reissue against an interaction that has moved on revokes the old
    # token rather than duplicating it.
    answered = _issue(store)
    asyncio.run(store.update(_resumed_record("run-invitation")))
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.reissue_invitation(
                store, answered.invitation_id, issued_by="admin", at=_NOW
            )
        )
    with pytest.raises(invitations.InvitationUnavailable):
        asyncio.run(
            invitations.redeem_invitation(
                store, token=answered.token, recipient_bindings=[_RECIPIENT], at=_NOW
            )
        )


# --- HTTP refusals: degraded spine, refused writes, forged markers ---------


def test_a_degraded_canonical_spine_refuses_rather_than_lies(
    seeded_run, ephemeral_users, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unwired spine is 503, never an empty invitation or a spent one.

    The preview answers its single collapsed status (it must not become an
    oracle), but a redemption cannot pretend to have spent anything, and an
    issuance must not mint a token that points at nothing.
    """
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    from services import dag_agents

    def _unavailable() -> Any:
        raise RuntimeError("canonical execution spine is not wired")

    monkeypatch.setattr(dag_agents, "get_canonical_run_store", _unavailable)

    # A read that cannot reach the spine says so rather than answering
    # "unavailable", which would be indistinguishable from a revoked token and
    # would leave an operator to conclude the invitation died when the store did.
    preview = invitee.get(
        "/v1/auth/interaction-access/preview", headers={_INVITATION_HEADER: token}
    )
    assert preview.status_code == 503
    assert (
        invitee.post(
            "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: token}
        ).status_code
        == 503
    )
    assert _issue_over_http(client, "run-http").status_code == 503


def test_a_refused_ledger_write_is_a_503_not_a_minted_token(seeded_run) -> None:
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    persisted = _LedgerPersisted()
    persisted.refuse = True
    invitations.reset(store=invitations.PersistedInvitationRecordStore(persisted))

    refused = _issue_over_http(client, "run-http")
    assert refused.status_code == 503
    assert "token" not in refused.json().get("detail", "")
    assert invitations.list_invitations(run_id="run-http", at=None) == []


def test_redeem_accepts_the_token_in_the_body_when_headers_are_not_available(
    seeded_run, ephemeral_users
) -> None:
    """The body field is the same header credential, not a weaker door.

    A form post or a client that cannot set custom headers still has to present
    the token, and the token still spends exactly once for the verified
    recipient.
    """
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    token = _issue_over_http(client, "run-http").json()["token"]
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    body_only = invitee.post("/v1/auth/interaction-access/redeem", json={"token": token})
    assert body_only.status_code == 200
    assert body_only.json()["replayed"] is False
    assert (
        invitee.post("/v1/auth/interaction-access/redeem", json={"token": token}).json()["replayed"]
        is True
    )
    assert invitee.post("/v1/auth/interaction-access/redeem", json={}).status_code == 404


def test_an_unauthorized_spend_marker_refuses_over_http(seeded_run, ephemeral_users) -> None:
    """A ledger that contradicts its own invitation yields 409, not a receipt."""
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    # The whole ledger for this case is plantable: the route writes through the
    # module seam, so issuing here produces a real invitation whose marker can
    # then be replaced by a contradictory one.
    invitations.reset(store=_RawLedger())
    issued = _issue_over_http(client, "run-http").json()
    invitee = ephemeral_users("invitee", provider=_RECIPIENT.provider, subject=_RECIPIENT.subject)

    ledger = invitations._store
    forged = invitations.InvitationRedemptionRecord(
        invitation_id=issued["invitation_id"],
        run_id="another-run",
        node_id="another-node",
        node_run_id="another-node-run",
        request_version="another-version",
        recipient=_OTHER,
        redeemed_at=_NOW,
        receipt_id="forged",
    )
    assert ledger.rows[invitations.INDEX_KEY_PREFIX + issued["invitation_id"]] == _digest(
        issued["token"]
    )
    ledger.rows[invitations.REDEMPTION_KEY_PREFIX + _digest(issued["token"])] = (
        forged.model_dump_json()
    )

    refused = invitee.post(
        "/v1/auth/interaction-access/redeem", headers={_INVITATION_HEADER: issued["token"]}
    )
    assert refused.status_code == 409
    assert "forged" not in refused.json()["detail"]


def test_issuer_routes_map_refusals_to_distinct_meanings(seeded_run) -> None:
    """Bad input is 422, an unknown id is 404, and a dead interaction is 409.

    These are different operator mistakes and must not collapse into one code;
    what *is* deliberately collapsed is every unresolvable invitation, so the
    door cannot be used to tell "never existed" from "revoked".
    """
    client, _run_store, seed = seeded_run
    asyncio.run(seed("run-http"))
    issued = _issue_over_http(client, "run-http").json()

    ttl_typo = _issue_over_http(client, "run-http", ttl_seconds=10)
    assert ttl_typo.status_code == 422, "a band-violating ttl is the caller's typo"
    # The typo refused to mint: the ledger still holds exactly the invitation
    # issued at the top of this case.
    assert len(invitations.list_invitations(run_id="run-http", at=_NOW)) == 1
    assert _issue_over_http(client, "run-http", unexpected_field="x").status_code == 422, (
        "the request model is closed, so an unknown field cannot be silently ignored"
    )
    assert client.post("/v1/hitl/invitations/deadbeefdeadbeef/revoke").status_code == 404
    assert client.post("/v1/hitl/invitations/deadbeefdeadbeef/reissue").status_code == 404
    # A node that is not waiting on a human cannot be invited to at all: an
    # invitation to nothing would be a token that only looks like access.
    non_pending = client.post(
        "/v1/hitl/run-http/not-a-pending-node/invitations",
        json={"provider": _RECIPIENT.provider, "subject": _RECIPIENT.subject},
    )
    assert non_pending.status_code == 409, "a node not waiting on a human cannot be invited to"

    # A reissue typo must not revoke the outstanding invitation (validated first).
    assert (
        client.post(
            f"/v1/hitl/invitations/{issued['invitation_id']}/reissue", params={"ttl_seconds": 5}
        ).status_code
        == 422
    )
    assert [
        row["status"]
        for row in client.get("/v1/hitl/invitations", params={"run_id": "run-http"}).json()
        if row["invitation_id"] == issued["invitation_id"]
    ] == ["pending"]

    # Once the interaction has moved on, the outstanding invitation is dead and
    # reissue says so rather than minting a duplicate.
    assert client.post("/v1/hitl/run-http/ask/answer", json={"answer": "yes"}).status_code == 200
    assert client.post(f"/v1/hitl/invitations/{issued['invitation_id']}/reissue").status_code == 409
    assert [
        row["status"]
        for row in client.get("/v1/hitl/invitations", params={"run_id": "run-http"}).json()
    ] == ["revoked"]


def test_an_invitation_to_an_ambiguous_pause_is_refused(seeded_run) -> None:
    """Two PAUSED NodeRuns for one node name no single interaction.

    `issue` binds one node run; if the choice were made by ordering, the
    invitation would silently point at whichever row the store happened to
    return, so an ambiguous pause is refused outright.
    """
    client, run_store, seed = seeded_run
    workspace_id, project_id = asyncio.run(seed("run-http"))
    record = asyncio.run(run_store.get("run-http"))
    first = record.node_runs[0]
    twin = first.model_copy(update={"ordinal": 2, "node_run_id": "node-run-twin"})
    ambiguous = record.model_copy(update={"node_runs": (first, twin), "version": 2})
    assert workspace_id and project_id
    asyncio.run(run_store.update(ambiguous))

    refused = _issue_over_http(client, "run-http")
    assert refused.status_code == 409
    assert invitations.list_invitations(run_id="run-http", at=_NOW) == []


def test_corrupt_identity_links_provide_no_verified_binding() -> None:
    """A link nobody can read is no identity, so invitations refuse (A2 shape).

    `identities_for_user` is the reverse of the canonical resolver and must not
    raise on damaged rows: the caller would otherwise get a verified identity
    from a record its own reader rejects.
    """
    import stores
    from services.oauth_login import HiveIdentityLinkStore, verified_identity_links

    saved = dict(stores.oauth_identity_links.items())
    try:
        stores.oauth_identity_links.clear()
        assert verified_identity_links("") == ()
        stores.oauth_identity_links["k1"] = "not-a-record"
        stores.oauth_identity_links["k2"] = {"provider": "google", "subject": "missing-user"}
        stores.oauth_identity_links["k3"] = {
            "provider": 7,
            "subject": "s",
            "local_user_id": "link-user",
        }
        stores.oauth_identity_links["k4"] = {
            "provider": "google",
            "subject": 9,
            "local_user_id": "link-user",
        }
        stores.oauth_identity_links["k5"] = {
            "provider": "Not A Valid Provider Name With Spaces",
            "subject": "s",
            "local_user_id": "link-user",
        }
        stores.oauth_identity_links["k6"] = {
            "provider": "entra",
            "subject": "oid-1",
            "local_user_id": "link-user",
        }
        expected = (("entra", "oid-1"),)
        assert HiveIdentityLinkStore().identities_for_user("link-user") == expected
        assert verified_identity_links("link-user") == expected
        assert verified_identity_links("somebody-else") == ()
    finally:
        stores.oauth_identity_links.clear()
        for key, record in saved.items():
            stores.oauth_identity_links[key] = record
