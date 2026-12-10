"""Issue #2724 (A10): executable external-interaction vectors over the shipped composition.

A10's definition of done asks for "executable negative and positive tests" against
the *deployed* path, and every verification round on this lane (see
``docs/testing/issue-2724-current-attempt.md``) produced the same two artifacts: a
prose blocker, and an ad-hoc probe script left in a job directory outside the
repository. The probe was the most reproducible thing any round produced, and it
was still unrepeatable — it asserted whatever the tree did at that moment, printed
a dict, and lived nowhere the next round could run.

This module puts the vectors themselves *in* the tree. It drives the shipped
``maistro_server`` application object — the same ``app`` the deployment serves, with
its real router, middleware stack and OpenAPI surface — through the external
interaction door, and it names each test after the vector
``scripts/external_interaction_certification.py`` declares in ``REQUIRED_COVERAGE``.
That naming is not decoration: a closure claim in
``docs/testing/issue-2724-certification-evidence.json`` must cite a test node per
vector, and ``_covers_problems`` refuses a claim whose node does not exist, is marked
xfail/skip, or does not state the vector it is offered for. These nodes are what a
future claim cites, and
``TestDODCanonicalAuthority::test_covered_vector_nodes_survive_the_gate_citation_rule``
runs that rule against this file rather than against a stub.

What this deliberately does **not** do:

* It never asserts that a gap is correct. The impersonation gap the older rounds
  pinned — the door trusting a self-asserted ``X-External-Identity`` header — is
  CLOSED here: the shipped door now resolves invites against a verified external
  principal whose credential the composed verifier vouches
  (``maistro.interactions.principal``), so a forwarded link plus a copied contact
  string answers the uniform unverified refusal and a validly-verified different
  principal cannot resolve someone else's invite. The parallel-record gap the
  same rounds pinned — a settlement recorded while the waiting NodeRun stayed
  parked — is CLOSED at the composition seam: the shipped gateway composes the
  canonical settlement continuation
  (``maistro.interactions.canonical_settlement.ExternalCanonicalSettlement`` over
  the Container's ``graph_run_store``, pinned by
  ``packages/maistro-server/tests/api/test_interaction_invite_store_composition.py``),
  so a settled invite answers the parked NodeRun through the canonical
  ``settle_interaction`` → ``submit_hitl_answer`` door and the Run queues for the
  ordinary recovery contract (the forwarding contract itself is pinned by
  ``packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py``).
  What still owns the ``restart`` vector, the half of ``race`` that needs *two*
  processes sharing durable state, and ``cancellation`` E2E through this HTTP
  door is real-PostgreSQL certification evidence: the durable invite store landed
  (``PgInteractionInviteStore`` over the canonical spine pool, alembic 077) and
  its restart/cross-replica evidence lives at the ``InteractionInviteStore`` seam
  in ``packages/maistro-core/tests/interactions/test_pg_invite_store.py``, with
  the cross-replica settlement evidence at the canonical seam in
  ``packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`` —
  not in this pack, whose durable store is the in-memory reference
  implementation.
  The blocked vectors are listed in :data:`BLOCKED_VECTORS` with the owning slice,
  and no test here passes because of them. ``race`` is covered for what one shipped
  process can exhibit: the ``TestAC1RaceBoundary`` nodes deliver one credential
  concurrently and require exactly one winner, which is the interleaving this door
  owns. The cross-replica half of that vector stays unproven through this door
  until a durable store backs it, and is separately exercised on PostgreSQL at the
  canonical seam in
  ``packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py``;
  neither that file nor this one is a closure claim. The store the process ships
  with never suspends inside the door's check-then-act window, and that is a
  property of the reference store rather than of the routes —
  ``TestAC1DurableStoreRaceRequirement`` guards conditional consumption when
  a store does suspend before writing the same credential. That regression
  exercises the ``InteractionInviteStore`` seam through a double, so it is neither
  shipped composition nor citable coverage. A strict expected-failure
  reconstruction probe also reproduces invite loss; it is not a real process
  restart. Remaining blocked vectors have no node.
* It adds no authority. Every request goes through the routes and the canonical
  ``ExternalInteractionGateway``; nothing here mints a session, a ticket, an
  approval or a second store. ``maistro.interactions`` owns non-member access and
  the canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine is untouched.
* It claims no certification. The store behind these runs is the in-memory
  reference implementation, which
  ``scripts/external_interaction_certification.py`` lists in
  ``FORBIDDEN_EVIDENCE_CLASSES`` — correct, and the reason ``exit_ready`` stays
  false in the ledger. Passing here proves the *refusal* semantics of the shipped
  door; it does not prove a production lifecycle.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import ClassVar

import httpx
import pytest

from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.interactions import (
    ExternalInteractionGateway,
    ExternalPrincipalUnverified,
    InMemoryInteractionInviteStore,
    InteractionGatewayError,
    InteractionInvite,
    InteractionInviteStatus,
    InteractionSettlement,
    VerifiedExternalPrincipal,
    canonical_binding,
)
from maistro_server.api.interactions import (
    EXTERNAL_PROOF_HEADER,
    configure_assurance_floor,
    configure_gateway,
    configure_principal_verifier,
)
from maistro_server.main import app

ROOT = Path(__file__).resolve().parents[1]
RELATIVE_PATH = "tests/test_external_interaction_production_vectors_2724.py"

VIEW_PATH = "/v1/interactions/external/view"
SETTLE_PATH = "/v1/interactions/external/settle"

IDENTITY = "recipient@example.test"
FORWARD_IDENTITY = "someone-else@example.test"
WORKSPACE = "ws-certification"
INTERACTION = "int-certification"

#: The identity keys invites are minted for. A binding is the canonical
#: (provider, subject) key a verified principal resolves by — never the contact
#: string, which is delivery metadata an attacker can copy out of a forwarded
#: thread. The two contacts below name *which* principal a helper headers for;
#: the authorization decision reads only the bindings.
RECIPIENT_BINDING = canonical_binding("certification-provider", "certification-recipient")
FORWARD_BINDING = canonical_binding("certification-provider", "certification-forwarded")

#: The proof credentials the fixture verifier vouches. Production composes an
#: OIDC-backed verifier at the same seam (``configure_principal_verifier``); the
#: mapping here is deterministic so the vectors exercise the shipped door, not a
#: fake door. The weak-factor vector composes a policy floor and proves a
#: single-factor credential is refused where stronger evidence is required.
RECIPIENT_PROOF = "proof-recipient"
FORWARD_PROOF = "proof-forwarded"
WEAK_PROOF = "proof-weak-factor"
STEPUP_PROOF = "proof-step-up"

#: Uniform refusal text: every gateway refusal answers with this and nothing else,
#: so a refusal body is only evidence that a request was refused, never why.
NOT_FOUND_DETAIL = "Interaction invite not found or not accessible"

CSRF_HEADER = "X-External-Request"
PROOF_HEADER = EXTERNAL_PROOF_HEADER


def _load_harness() -> ModuleType:
    """Import the certification evidence model the same way the gate runner does."""
    path = ROOT / "scripts" / "external_interaction_certification.py"
    spec = importlib.util.spec_from_file_location("eic_vectors_2724", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()

#: Vectors this module puts an executable node behind. Convention is mechanical:
#: the node's function name contains the vector slug, and
#: :func:`test_vector_table_matches_the_harness_vocabulary` enforces both halves
#: against ``REQUIRED_COVERAGE`` so the table cannot drift from the harness or
#: from its own tests.
COVERED_VECTORS: dict[str, tuple[str, ...]] = {
    "AC1": (
        "no_account_required",
        "replay",
        "race",
        "revoked_link",
        "forwarded_link",
    ),
    "AC2": (
        "cross_tenant",
        "weak_factor",
        "payload_change",
        "wrong_identity",
        "scanner_get",
        "malicious_input",
    ),
    "AC3": ("internal_hitl_regression",),
    "DOD": ("canonical_authority",),
}

#: Vectors without certification evidence, and the reason. Every entry is an
#: *unmet prerequisite owned by another slice*, never a pass. Strict expected
#: failures can reproduce a blocker without covering its production vector.
BLOCKED_VECTORS: dict[str, str] = {
    "independent_branch_progress": (
        "the canonical-seam requirement itself now passes on real PostgreSQL: "
        "since the progressing-park repair (2026-12-10) a ready three-hop "
        "independent branch completes while the external human pause is "
        "unanswered, peer-replica readable, without replaying the sibling "
        "(test_pg_external_human_branch_requirements_2724.py, both parameters, "
        "no xfail). Since 6ecaf21140 the shipped door also forwards every "
        "settlement to the canonical durable store before recording it "
        "(ExternalCanonicalSettlement over the Container's graph_run_store, "
        "pinned by test_external_canonical_settlement_2724.py and "
        "test_interaction_invite_store_composition.py), so no "
        "canonical-settlement composition gap remains. What is still missing "
        "is an E2E node in this HTTP pack on real PostgreSQL: its fixtures "
        "build the in-memory reference invite store with no durable NodeRun, "
        "so no node here can exercise independent branch progress end to end "
        "through the shipped door — the remaining A8 (#2721) certification "
        "evidence recorded under DOD. The separate server-package probe "
        "test_pg_external_continuation_2724.py now executes that HTTP/PG "
        "boundary with a deterministic verifier, including three-hop progress "
        "before answering and canonical recovery; it is not provider UAT"
    ),
    "restart": (
        "the durable PgInteractionInviteStore is composed at startup whenever "
        "the spine has a pool (2b58edd67e, alembic 077) and its restart and "
        "cross-replica evidence lives at the InteractionInviteStore seam "
        "(packages/maistro-core/tests/interactions/test_pg_invite_store.py on "
        "real PG); the reconstruction probe in this file still builds the "
        "in-memory reference store by construction, so an E2E restart node "
        "through the shipped door against a durable composition is not "
        "exercised here; the settlement's canonical continuation itself is "
        "composed and proven (6ecaf21140), so the remaining A8 (#2721) work "
        "for restart is certification evidence only. The separate "
        "test_pg_external_continuation_2724.py reconstructs all pools, stores "
        "and the shipped gateway before HTTP settlement, then recovers on a "
        "third pool; this is not a full process restart or provider UAT"
    ),
    "cancellation": (
        "A1/A8 (#2705/#2721) typed-contract refusal after cancellation/timeout is "
        "tested on real PG in test_pg_external_settlement_replicas.py; the "
        "composed door forwards settlements to the canonical durable store "
        "since 6ecaf21140, but no node in this pack exercises a cancellation "
        "through the shipped HTTP door against a durable composition, so E2E "
        "proof is missing here. The separate server-package probe "
        "test_pg_external_continuation_2724.py[cancel] now exercises this "
        "HTTP/PG refusal with a deterministic verifier: canonical state stays "
        "cancelled, no answer/audit is written, recovery finds nothing. "
        "Provider UAT remains missing"
    ),
    "ci_evidence": "requires hosted CI/UAT execution, which this lane cannot perform",
    "uat_evidence": "requires a deployed environment and a live provider test bed",
    "merged_production_path": (
        "A2's (#2706) OIDC producer is composed only as the refusing default at "
        "startup — OAuthLoginService.authenticate_external_principal still has "
        "no shipped production consumer, so a real OIDC-verified non-member "
        "credential cannot yet be produced in production; landed library "
        "seams, the composed canonical settlement continuation (6ecaf21140) "
        "and A9 (#2722) management do not constitute an end-to-end production "
        "path"
    ),
}


@pytest.fixture()
def shipped_gateway() -> Iterator[ExternalInteractionGateway]:
    """Install a gateway and verifier the way a composing startup does, and remove them.

    ``configure_gateway``/``configure_principal_verifier`` are process-global
    module state. Leaking either would make a later test in the same worker see a
    configured door where the suite expects the shipped 503, so teardown is
    unconditional.
    """
    gateway = ExternalInteractionGateway(InMemoryInteractionInviteStore())
    configure_gateway(gateway)
    configure_principal_verifier(_TestVerifier())
    try:
        yield gateway
    finally:
        configure_gateway(None)
        configure_principal_verifier(None)
        configure_assurance_floor(None)


class _TestVerifier:
    """Deterministic credential → verified principal mapping, refusing the rest.

    The composition seam the deployment owns (an OIDC code exchange against
    Entra or Google); the routes under test are the shipped ones.
    """

    _MAPPINGS: ClassVar[dict[str, tuple[str, str, bool, InteractionAssuranceFloor]]] = {
        RECIPIENT_PROOF: (
            "certification-provider",
            "certification-recipient",
            True,
            InteractionAssuranceFloor.AUTHENTICATED,
        ),
        FORWARD_PROOF: (
            "certification-provider",
            "certification-forwarded",
            True,
            InteractionAssuranceFloor.AUTHENTICATED,
        ),
        WEAK_PROOF: (
            "certification-provider",
            "certification-weak",
            True,
            InteractionAssuranceFloor.AUTHENTICATED,
        ),
        STEPUP_PROOF: (
            "certification-provider",
            "certification-recipient",
            True,
            InteractionAssuranceFloor.STEP_UP,
        ),
    }

    async def verify_external_principal(self, credential: str | None) -> VerifiedExternalPrincipal:
        entry = self._MAPPINGS.get(credential or "")
        if entry is None:
            raise ExternalPrincipalUnverified("no vouched principal for that credential")
        provider, subject, email_verified, floor = entry
        return VerifiedExternalPrincipal(
            provider=provider,
            subject=subject,
            email=IDENTITY if email_verified else None,
            email_verified=email_verified,
            assurance_floor=floor,
        )


@pytest.fixture()
def principal_verifier() -> Iterator[_TestVerifier]:
    """Compose the verified-principal seam for tests that drive the door directly.

    Some vectors manage the gateway themselves (the race and canonical-authority
    nodes); this fixture is what their ``client`` depends on, so every request
    they send is a verified one and teardown removes the seam unconditionally.
    """
    verifier = _TestVerifier()
    configure_principal_verifier(verifier)
    try:
        yield verifier
    finally:
        configure_principal_verifier(None)


@pytest.fixture()
async def client(principal_verifier: _TestVerifier) -> AsyncIterator[httpx.AsyncClient]:
    """An ASGI client bound to the shipped application object."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://external-certification.test"
    ) as http_client:
        yield http_client


async def _mint(
    gateway: ExternalInteractionGateway,
    *,
    workspace_id: str = WORKSPACE,
    interaction_id: str = INTERACTION,
    external_identity: str = RECIPIENT_BINDING,
    max_uses: int = 1,
    expires_in: timedelta | None = None,
    metadata: dict[str, object] | None = None,
) -> InteractionInvite:
    """Issue an invite through the canonical gateway.

    The member door that normally mints these is covered by the A6 suite
    (``packages/maistro-server/tests/api/test_interactions_gateway_2719.py``)
    against workspace stores this certification run does not stand up. Minting here
    goes through ``gateway.issue_invite`` — the same authority the member route
    calls — so nothing is seeded around it.
    """
    invite = await gateway.issue_invite(
        InteractionInvite(
            workspace_id=workspace_id,
            interaction_id=interaction_id,
            external_identity=external_identity,
            max_uses=max_uses,
            expires_at=datetime.now(UTC) + (expires_in or timedelta(hours=1)),
            metadata=metadata or {"question": "approve the external interaction?"},
        )
    )
    assert invite.token, "the gateway must mint the only non-member credential"
    return invite


def _proof_for(contact: str) -> str:
    """The verified credential the fixture verifier vouches for ``contact``.

    The contacts are selector names, not authorization material: the door
    never sees them. An unknown contact maps to a credential the verifier
    refuses, which is the forwarded-link attacker's position.
    """
    return {
        IDENTITY: RECIPIENT_PROOF,
        FORWARD_IDENTITY: FORWARD_PROOF,
    }.get(contact, "proof-unrecognized")


def _identity_headers(identity: str = IDENTITY) -> dict[str, str]:
    """Headers carrying the verified principal credential for ``identity``.

    The name is kept from the header-claim rounds so the vector call sites read
    the same, but the header it names changed: ``X-External-Proof`` carries a
    credential the composed verifier vouches, and the door resolves the invite
    against the principal's canonical binding — never against the contact
    string.
    """
    return {PROOF_HEADER: _proof_for(identity)}


def _csrf_headers(identity: str = IDENTITY) -> dict[str, str]:
    return {**_identity_headers(identity), CSRF_HEADER: "1"}


def _leaks(body: str, *credentials: str) -> bool:
    return any(credential in body for credential in credentials if credential)


def _refusal_message(response: httpx.Response) -> str:
    """The refusal text the shipped composition returns to a non-member.

    The server's error handler normalizes an ``HTTPException`` into the uniform
    ``{"error": {"type": "http_error", "message": ..., "request_id": ...}}`` envelope
    (``packages/maistro-server/src/maistro_server/main.py``), not FastAPI's raw
    ``{"detail": ...}``. Reading the envelope rather than the framework default is
    the point: the same text is what a forgery, a revoked token and an expired token
    get, which is what makes the refusal a non-oracle.
    """
    payload = response.json()
    assert isinstance(payload, dict), payload
    error = payload.get("error")
    if isinstance(error, dict):
        assert error.get("type") == "http_error", payload
        return str(error.get("message", ""))
    detail = payload.get("detail")
    assert isinstance(detail, str), payload
    return detail


def _audit_store(gateway: ExternalInteractionGateway) -> InMemoryInteractionInviteStore:
    """The store the shipped gateway owns, for reading recorded settlements.

    Inspection only. Nothing here is written through it, so the suite cannot become
    a second authority beside the gateway.
    """
    store = gateway._store
    assert isinstance(store, InMemoryInteractionInviteStore)
    return store


def _nodes_naming(slug: str) -> list[str]:
    """Every node id in this file whose test name carries ``slug``."""
    module = sys.modules[__name__]
    found: list[str] = []
    for value in vars(module).values():
        if isinstance(value, type):
            found.extend(
                f"{RELATIVE_PATH}::{value.__name__}::{name}"
                for name in vars(value)
                if name.startswith("test_") and slug in name
            )
    found.extend(
        f"{RELATIVE_PATH}::{name}"
        for name in vars(module)
        if name.startswith("test_") and slug in name
    )
    return found


def _test_function_names() -> str:
    """Every test name defined in this module, classes included, as one haystack."""
    module = sys.modules[__name__]
    names: list[str] = [
        name for name in dir(module) if name.startswith("test_") or name.startswith("Test")
    ]
    for value in vars(module).values():
        if isinstance(value, type):
            names.extend(name for name in vars(value) if name.startswith("test_"))
    return " ".join(names)


class TestShippedCompositionIsTheTarget:
    """The vectors must run against what ships, not against a test-built app."""

    async def test_production_app_registers_the_external_door(self) -> None:
        paths = app.openapi()["paths"]
        assert VIEW_PATH in paths
        assert SETTLE_PATH in paths

    async def test_external_surface_is_the_only_new_non_member_namespace(self) -> None:
        """External interaction routes are additive; the member door is unchanged."""
        paths = sorted(app.openapi()["paths"])
        interaction_paths = [p for p in paths if "/interactions/" in p]
        assert interaction_paths == [
            "/v1/interactions/external/settle",
            "/v1/interactions/external/view",
        ]

    async def test_routes_resolve_through_the_gateway_configured_at_startup(
        self, shipped_gateway: ExternalInteractionGateway
    ) -> None:
        from maistro_server.api.interactions import get_gateway

        assert get_gateway() is shipped_gateway


class TestAC1NoAccountRequired:
    """AC1: no account required; independent branches progress; restart/replay/race."""

    async def test_no_account_required_views_and_settles_without_any_session(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """A non-member reaches exactly one interaction with only its token.

        Positive half of the vector: the invite token plus one verified-principal
        credential is all that is sent — no mAIstro account exists, nothing is
        remembered in a cookie, and no response mints a session or membership.
        """
        invite = await _mint(shipped_gateway)

        view = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert view.status_code == 200
        payload = view.json()
        assert payload["interaction_id"] == INTERACTION
        assert payload["workspace_id"] == WORKSPACE
        assert "token" not in payload

        settle = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}},
        )
        assert settle.status_code == 201
        assert settle.json()["interaction_id"] == INTERACTION

        assert not client.cookies, "the external door must not establish ambient state"
        for response in (view, settle):
            assert "set-cookie" not in {k.lower() for k in response.headers}
            assert not _leaks(response.text, invite.token)

    async def test_replay_of_a_spent_token_fails_closed(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """A second settle against the same one-use token is refused like a forgery."""
        invite = await _mint(shipped_gateway)

        first = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}},
        )
        assert first.status_code == 201

        replay = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": False}},
        )
        assert replay.status_code == 404
        assert _refusal_message(replay) == NOT_FOUND_DETAIL

        after = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert after.status_code == 404

        assert len(_audit_store(shipped_gateway).settlements) == 1, (
            "a replay must not write a second settlement"
        )

    async def test_revoked_link_fails_closed(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Revocation closes both halves of the door, in the same words a forgery gets."""
        invite = await _mint(shipped_gateway)
        await shipped_gateway.revoke_invite(invite.invite_id, WORKSPACE)

        view = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        settle = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}},
        )
        assert view.status_code == 404
        assert settle.status_code == 404
        assert _refusal_message(view) == NOT_FOUND_DETAIL
        assert _refusal_message(settle) == NOT_FOUND_DETAIL

    async def test_expired_link_fails_closed(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        invite = await _mint(shipped_gateway, expires_in=-timedelta(minutes=1))

        view = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert view.status_code == 404
        assert _refusal_message(view) == NOT_FOUND_DETAIL

    async def test_forwarded_link_is_answered_as_unknown(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """A link forwarded to somebody else reveals nothing.

        The token still names the interaction, so the only thing that changes is the
        identity claim — and the answer must be indistinguishable from a forged
        token, or forwarding becomes an existence oracle.
        """
        invite = await _mint(shipped_gateway)

        forwarded = await client.get(
            VIEW_PATH,
            params={"token": invite.token},
            headers=_identity_headers(FORWARD_IDENTITY),
        )
        forged = await client.get(
            VIEW_PATH,
            params={"token": "0" * 16},
            headers=_identity_headers(FORWARD_IDENTITY),
        )
        assert forwarded.status_code == 404
        assert _refusal_message(forwarded) == _refusal_message(forged) == NOT_FOUND_DETAIL
        assert not _leaks(forwarded.text, INTERACTION, WORKSPACE, invite.token)

        settle_forwarded = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(FORWARD_IDENTITY),
            json={"data": {"approved": True}},
        )
        assert settle_forwarded.status_code == 404


class TestAC1RaceBoundary:
    """AC1: concurrent delivery of one credential settles it exactly once.

    These nodes drive the shipped door with simultaneous requests against the same
    invite, which is the interleaving one shipped process can actually exhibit.
    They deliberately do not stand in for two replicas sharing durable state: that
    half of the vector is exercised on PostgreSQL at the canonical settlement seam
    (``packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py``)
    and at the durable invite-store seam (``test_pg_invite_store.py``); this
    file's door remains a single process. What they do prove is the door's own
    promise — one use
    granted, every other offer answered as a forgery.
    """

    @staticmethod
    async def _offers(
        client: httpx.AsyncClient,
        token: str,
        count: int,
    ) -> list[httpx.Response]:
        """Fire ``count`` simultaneous settle offers, each carrying its own payload.

        Distinct payloads are the point: identical bodies would let a torn write or
        a duplicated record pass unnoticed, because there would be nothing to tell
        one settlement from another.
        """

        async def deliver(offer: int) -> httpx.Response:
            return await client.post(
                SETTLE_PATH,
                params={"token": token},
                headers=_csrf_headers(),
                json={"data": {"approved": offer}},
            )

        return list(await asyncio.gather(*(deliver(offer) for offer in range(count))))

    async def test_concurrent_settles_race_a_one_use_token_to_a_single_winner(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Eight simultaneous offers against a one-use token buy one settlement.

        The losers get the forgery answer. A refusal that distinguished "you were
        too late" from "that token is unknown" would turn concurrent delivery into
        a live oracle for whether somebody else just spent the invite.
        """
        invite = await _mint(shipped_gateway)
        responses = await self._offers(client, invite.token, 8)

        winners = [response for response in responses if response.status_code == 201]
        assert len(winners) == 1, [response.status_code for response in responses]

        for loser in (response for response in responses if response is not winners[0]):
            assert loser.status_code == 404, loser.status_code
            assert _refusal_message(loser) == NOT_FOUND_DETAIL
            assert not _leaks(loser.text, invite.token, INTERACTION, WORKSPACE)

        store = _audit_store(shipped_gateway)
        settlements = store.settlements
        assert len(settlements) == 1, [settlement.payload for settlement in settlements]
        recorded = settlements[0]
        assert recorded.payload in [{"approved": offer} for offer in range(8)], (
            "exactly one whole offer may survive the race, never a mixture of two"
        )
        assert recorded.settlement_id == winners[0].json()["settlement_id"]
        assert recorded.invite_id == invite.invite_id
        assert recorded.interaction_id == INTERACTION

        settled = await store.get_by_id(invite.invite_id)
        assert settled.status is InteractionInviteStatus.SETTLED
        assert settled.uses == 1

        after = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert after.status_code == 404
        assert _refusal_message(after) == NOT_FOUND_DETAIL

    async def test_concurrent_settles_race_never_extends_an_invite_past_its_max_uses(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Ten simultaneous offers against a three-use invite grant three settlements.

        The use budget is what keeps a scoped invitation from becoming a shared
        credential, so it has to hold under concurrency and not only in the
        sequential replay case.
        """
        invite = await _mint(shipped_gateway, max_uses=3)
        responses = await self._offers(client, invite.token, 10)

        winners = [response for response in responses if response.status_code == 201]
        assert len(winners) == 3, [response.status_code for response in responses]
        granted = {response.json()["settlement_id"] for response in winners}
        assert len(granted) == 3, "each accepted offer must be its own settlement"
        assert all(response.json()["interaction_id"] == INTERACTION for response in winners)

        for loser in (response for response in responses if response.status_code != 201):
            assert loser.status_code == 404, loser.status_code
            assert _refusal_message(loser) == NOT_FOUND_DETAIL

        store = _audit_store(shipped_gateway)
        settlements = store.settlements
        assert len(settlements) == 3, [settlement.payload for settlement in settlements]
        assert {settlement.settlement_id for settlement in settlements} == granted
        assert len({settlement.payload["approved"] for settlement in settlements}) == 3, (
            "three distinct offers survived, not one offer recorded three times"
        )

        settled = await store.get_by_id(invite.invite_id)
        assert settled.status is InteractionInviteStatus.SETTLED
        assert settled.uses == 3

        extra = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": "late"}},
        )
        assert extra.status_code == 404
        assert len(_audit_store(shipped_gateway).settlements) == 3


class _SuspendingInviteStore:
    """Wrap the reference store so every call yields to the event loop first.

    This is a probe of the ``InteractionInviteStore`` seam, not a fourth store and
    not shipped composition: it changes exactly one property of the reference
    implementation — that a call performs work across an ``await`` — which is what
    distinguishes it from anything that talks to a database, a disk or another
    process. ``external_settle`` resolves the token before consuming a use;
    yielding here forces competing offers through that check-then-act window.
    The store must recheck its live use budget when it writes, even if every
    resolve saw an available use. This is not a database transaction test.
    """

    def __init__(self, inner: InMemoryInteractionInviteStore) -> None:
        self._inner = inner

    async def create(self, invite: InteractionInvite) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.create(invite)

    async def get_by_token(self, token: str) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.get_by_token(token)

    async def get_by_id(self, invite_id: str) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.get_by_id(invite_id)

    async def revoke(self, invite_id: str) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.revoke(invite_id)

    async def record_use(self, invite_id: str) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.record_use(invite_id)

    async def mark_settled(self, invite_id: str) -> InteractionInvite:
        await asyncio.sleep(0)
        return await self._inner.mark_settled(invite_id)

    async def record_settlement(self, settlement: InteractionSettlement) -> None:
        await asyncio.sleep(0)
        await self._inner.record_settlement(settlement)

    async def list_invites_for_workspace(self, workspace_id: str) -> Sequence[InteractionInvite]:
        await asyncio.sleep(0)
        return await self._inner.list_invites_for_workspace(workspace_id)


class TestAC1DurableStoreRaceRequirement:
    """Regression for the use-budget race, not durable certification evidence.

    The suspending wrapper forces the formerly failing interleaving. This proves
    the conditional consumption contract at the reference-store seam only; real
    two-replica PostgreSQL invitation/settlement proof is still required.
    """

    @pytest.mark.parametrize("max_uses", [1, 3])
    async def test_concurrent_settles_race_stays_single_winner_on_a_suspending_store(
        self,
        client: httpx.AsyncClient,
        max_uses: int,
    ) -> None:
        """Eight concurrent offers must never exceed the persisted use budget."""
        inner = InMemoryInteractionInviteStore()
        gateway = ExternalInteractionGateway(_SuspendingInviteStore(inner))
        configure_gateway(gateway)
        try:
            invite = await _mint(gateway, max_uses=max_uses)
            spent = await _mint(gateway, interaction_id="int-already-spent")

            # Controls first: the door does close a sequential replay, and it does
            # close this token once a settlement has landed. So any extra winner
            # below is an interleaving artifact, not the door forgetting its rules.
            sequential = await client.post(
                SETTLE_PATH,
                params={"token": spent.token},
                headers=_csrf_headers(),
                json={"data": {"approved": True}},
            )
            assert sequential.status_code == 201
            replay = await client.post(
                SETTLE_PATH,
                params={"token": spent.token},
                headers=_csrf_headers(),
                json={"data": {"approved": False}},
            )
            assert replay.status_code == 404
            assert len(inner.settlements) == 1

            async def deliver(offer: int) -> httpx.Response:
                return await client.post(
                    SETTLE_PATH,
                    params={"token": invite.token},
                    headers=_csrf_headers(),
                    json={"data": {"approved": offer}},
                )

            responses = list(await asyncio.gather(*(deliver(offer) for offer in range(8))))
            winners = [response for response in responses if response.status_code == 201]
            recorded = [s for s in inner.settlements if s.invite_id == invite.invite_id]

            assert len(winners) == len(recorded) == max_uses
            losers = [response for response in responses if response.status_code != 201]
            assert len(losers) == 8 - max_uses
            for response in losers:
                assert response.status_code == 404
                assert _refusal_message(response) == NOT_FOUND_DETAIL
            after = await inner.get_by_id(invite.invite_id)
            assert after.uses == max_uses
            assert after.status is InteractionInviteStatus.SETTLED
            assert len({s.payload["approved"] for s in recorded}) == max_uses
        finally:
            configure_gateway(None)


class _OutstandingInviteLost(AssertionError):
    """The observed store-reconstruction loss, not an unrelated HTTP failure."""


class TestInviteReconstructionBoundary:
    """The in-memory reference store's reconstruction loss, kept as boundary evidence.

    Shipped startup composes the durable ``PgInteractionInviteStore`` whenever the
    spine has a pool, so this probe no longer describes the composition: it builds
    the in-memory reference store by construction and documents that reference's
    limitation. The shipped-path restart evidence is
    ``packages/maistro-core/tests/interactions/test_pg_invite_store.py`` (fresh-pool
    reconstruction on real PostgreSQL). It stays a strict expected failure here
    until it is rewritten against a durable composition.
    """

    @pytest.mark.xfail(
        strict=True,
        raises=_OutstandingInviteLost,
        reason="the in-memory reference store loses outstanding tokens on "
        "reconstruction; startup composes the durable store "
        "(packages/maistro-core/tests/interactions/test_pg_invite_store.py)",
    )
    async def test_restart_store_reconstruction_preserves_outstanding_invite(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Reconstruct the configured store, without copying its old state.

        This isolates the loss caused by the current reference composition. It
        deliberately does not claim to launch a second server or resume a Run.
        A future durable composition must replace this fixture and exercise an
        actual restart against PostgreSQL before claiming the restart vector.
        """
        invite = await _mint(shipped_gateway)
        before = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert before.status_code == 200
        assert before.json()["interaction_id"] == INTERACTION

        # Same construction as main.py startup; keeping the retired gateway
        # alive must not make the new gateway accidentally reuse its store.
        replacement = ExternalInteractionGateway(InMemoryInteractionInviteStore())
        configure_gateway(replacement)

        # Anti-vacuity: a freshly issued invite still works after replacement.
        fresh = await _mint(replacement, interaction_id="int-after-reconstruction")
        control = await client.get(
            VIEW_PATH, params={"token": fresh.token}, headers=_identity_headers()
        )
        assert control.status_code == 200
        assert control.json()["interaction_id"] == "int-after-reconstruction"

        after = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert _audit_store(shipped_gateway).settlements == []
        assert _audit_store(replacement).settlements == []
        if after.status_code == 404:
            assert _refusal_message(after) == NOT_FOUND_DETAIL
            assert not _leaks(after.text, INTERACTION, WORKSPACE, invite.token)
            raise _OutstandingInviteLost(
                "a previously usable invite returned 404 after gateway/store "
                "reconstruction, while a fresh invite returned 200"
            )
        assert after.status_code == 200
        assert after.json()["interaction_id"] == INTERACTION


class TestUnverifiedContactBoundary:
    """The forwarded-link impersonation vectors, now real refusals (#2724).

    These were strict expected failures while the shipped door trusted the
    self-asserted ``X-External-Identity`` header. The door now resolves invites
    against a verified external principal (``maistro.interactions.principal``),
    so both halves are executable regression nodes and citable coverage for the
    ``forwarded_link`` vector: a forwarded link with only a copied contact is
    answered with the uniform unverified refusal, and a validly-verified
    different principal cannot resolve — or settle — somebody else's invite.
    """

    @pytest.mark.parametrize(
        ("method", "path"),
        [("GET", VIEW_PATH), ("POST", SETTLE_PATH)],
        ids=["reveal", "settlement"],
    )
    async def test_forwarded_link_cannot_impersonate_recipient_by_header(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
        method: str,
        path: str,
    ) -> None:
        """Knowing the intended contact is not OIDC authentication or signing proof.

        The older forwarded-link case changes the contact header to the attacker's
        own address; this attacker instead copies the intended address. No member
        session, federated exchange or approval assertion is supplied, so the door
        must answer the uniform unverified refusal — and even the attacker's own
        *validly verified* principal must not resolve an invite minted for the
        recipient. Broken setup, an unrelated HTTP error or a write on refusal
        still fail normally.
        """
        invite = await _mint(shipped_gateway)
        # The attacker controls their own browser: the CSRF header is theirs to
        # send, so the copied-contact attack isolates the identity refusal from
        # the CSRF refusal rather than hiding behind it.
        copied_contact_headers = {"X-External-Identity": IDENTITY}
        if method == "POST":
            copied_contact_headers[CSRF_HEADER] = "1"
        body = {"json": {"data": {"approved": True}}} if method == "POST" else {}

        # Anti-vacuity control: the route and gateway must refuse a forged token
        # before the copied-recipient attack can be interpreted as evidence.
        forged = await client.request(
            method,
            path,
            params={"token": "0" * 16},
            headers={**copied_contact_headers, **_csrf_headers()},
            **body,
        )
        assert forged.status_code == 404
        assert _audit_store(shipped_gateway).settlements == []

        # The attack itself: the whole forwarded thread, none of the recipient's
        # verified identity. The contact string the attacker copied must be
        # irrelevant — the door never reads it.
        response = await client.request(
            method, path, params={"token": invite.token}, headers=copied_contact_headers, **body
        )
        assert not client.cookies
        assert "set-cookie" not in response.headers
        assert response.status_code == 401, (
            f"{method} {path} answered {response.status_code} to a forwarded-token "
            "holder with only a copied contact header"
        )
        assert _refusal_message(response) == NOT_FOUND_DETAIL
        assert _audit_store(shipped_gateway).settlements == [], "a refused claim must not settle"

        # The stronger half: the attacker holds a *valid* verified principal (their
        # own). It must not resolve an invite minted for the recipient either, and
        # the refusal must be indistinguishable from a forged token.
        attacker_headers = (
            _csrf_headers(FORWARD_IDENTITY)
            if method == "POST"
            else _identity_headers(FORWARD_IDENTITY)
        )
        verified_attacker = await client.request(
            method, path, params={"token": invite.token}, headers=attacker_headers, **body
        )
        assert verified_attacker.status_code == 404
        assert _refusal_message(verified_attacker) == NOT_FOUND_DETAIL
        assert not _leaks(verified_attacker.text, INTERACTION, WORKSPACE, invite.token)
        assert _audit_store(shipped_gateway).settlements == []


class TestAC2WeakFactorBoundary:
    """A factor below the composed policy cannot ride a valid invite through the door.

    The verifier vouches the evidence level it actually checked; the deployment
    composes the floor it requires. This is the door-level weak-factor refusal
    A3's policy names: the credential is genuine (the verifier vouches it) but
    its assurance is beneath the policy, so reveal and settlement both answer
    the uniform unverified refusal and nothing is recorded.
    """

    async def test_weak_factor_below_the_composed_policy_is_refused_and_inert(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        invite = await _mint(shipped_gateway)
        configure_assurance_floor(InteractionAssuranceFloor.STEP_UP)
        try:
            # The weak factor is a real, vouched principal — just not strong
            # enough for the composed policy. The refusal must not leak whether
            # the token under it was valid.
            weak_view = await client.get(
                VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
            )
            assert weak_view.status_code == 401
            assert _refusal_message(weak_view) == NOT_FOUND_DETAIL

            weak_settle = await client.post(
                SETTLE_PATH,
                params={"token": invite.token},
                headers={PROOF_HEADER: WEAK_PROOF, CSRF_HEADER: "1"},
                json={"data": {"approved": True}},
            )
            assert weak_settle.status_code == 401
            assert _audit_store(shipped_gateway).settlements == [], (
                "a below-floor claim must not settle"
            )
            assert (await _audit_store(shipped_gateway).get_by_id(invite.invite_id)).uses == 0

            # Anti-vacuity: the same invite accepts a principal whose vouched
            # evidence meets the policy, so the refusal is the floor's, not a
            # closed door.
            strong_view = await client.get(
                VIEW_PATH, params={"token": invite.token}, headers={PROOF_HEADER: STEPUP_PROOF}
            )
            assert strong_view.status_code == 200
            assert strong_view.json()["interaction_id"] == INTERACTION
        finally:
            configure_assurance_floor(None)


class TestAC2AdversarialMatrix:
    """AC2: cross-tenant, payload change, wrong identity, scanner GET, malicious input."""

    async def test_wrong_identity_never_distinguishes_itself_from_a_forgery(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """A verified principal other than the recipient is a forgery, in the same words."""
        invite = await _mint(shipped_gateway)

        for headers in ({}, _identity_headers(FORWARD_IDENTITY)):
            response = await client.get(VIEW_PATH, params={"token": invite.token}, headers=headers)
            expected = 401 if not headers else 404
            assert response.status_code == expected, headers
            if expected == 404:
                assert _refusal_message(response) == NOT_FOUND_DETAIL
            assert not _leaks(response.text, INTERACTION, invite.token)

    async def test_scanner_get_without_a_verified_credential_is_refused_and_inert(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """A crawler that finds the URL in a link envelope learns nothing and changes nothing."""
        invite = await _mint(shipped_gateway)

        no_credential = await client.get(VIEW_PATH, params={"token": invite.token})
        assert no_credential.status_code == 401
        assert not _leaks(no_credential.text, INTERACTION, WORKSPACE)

        no_token = await client.get(VIEW_PATH)
        assert no_token.status_code == 422

        crawl_settle = await client.post(
            SETTLE_PATH, params={"token": invite.token}, json={"data": {"approved": True}}
        )
        assert crawl_settle.status_code in (400, 403)

        assert _audit_store(shipped_gateway).settlements == [], "a scanner GET must never settle"

        still_open = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert still_open.status_code == 200

    @pytest.mark.parametrize(
        ("path", "expected_status"),
        [(VIEW_PATH, 200), (SETTLE_PATH, 405)],
        ids=["view", "settle-method-refusal"],
    )
    async def test_scanner_get_with_matching_header_never_consumes_the_invite(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
        path: str,
        expected_status: int,
    ) -> None:
        """Even a successful reveal is read-only; only an explicit POST may settle.

        The anonymous scanner case exits before gateway resolution. Supply the
        matching contact and CSRF headers here so missing headers cannot hide an
        accidental write, and repeat the GET to catch one-use consumption. This
        pins HTTP method safety, not verified identity or provider-backed scanning.
        """
        invite = await _mint(shipped_gateway)
        store = _audit_store(shipped_gateway)
        before = (await store.get_by_id(invite.invite_id)).model_dump()

        for _ in range(3):
            scanned = await client.get(
                path,
                params={"token": invite.token},
                headers={**_csrf_headers(), "User-Agent": "LinkScanner/1.0"},
            )
            assert scanned.status_code == expected_status
            assert "set-cookie" not in scanned.headers
            assert not _leaks(scanned.text, invite.token)
            assert (await store.get_by_id(invite.invite_id)).model_dump() == before
            assert store.settlements == [], "GET must not record an answer"

        # Anti-vacuity: the same one-use credential still accepts exactly one
        # explicit response after scanning. A permanently closed door cannot pass.
        answered = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}},
        )
        assert answered.status_code == 201
        assert len(store.settlements) == 1
        assert store.settlements[0].settlement_id == answered.json()["settlement_id"]
        assert store.settlements[0].payload == {"approved": True}
        consumed = await store.get_by_id(invite.invite_id)
        assert consumed.uses == 1
        assert consumed.status is InteractionInviteStatus.SETTLED
        assert not client.cookies

    @pytest.mark.parametrize(
        ("headers", "body", "expected_status"),
        [
            (_identity_headers(), {"data": {"approved": True}}, 403),
            ({CSRF_HEADER: "1"}, {"data": {"approved": True}}, 401),
            (_csrf_headers(FORWARD_IDENTITY), {"data": {"approved": True}}, 404),
            (_csrf_headers(), {"data": ["not", "a", "mapping"]}, 422),
            (
                _csrf_headers(),
                {"data": {"approved": True}, "interaction_id": "int-victim"},
                422,
            ),
        ],
        ids=["missing-csrf", "missing-proof", "wrong-identity", "malformed-data", "retarget"],
    )
    async def test_refused_submission_never_consumes_the_invite(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict[str, object],
        expected_status: int,
    ) -> None:
        """A refusal cannot burn the recipient's credential or record an answer.

        Exercise the real HTTP guards and request validation, not a gateway
        double. Repeating each refusal catches partial writes even when HTTP
        status remains correct. The positive control prevents a permanently
        closed door from satisfying the negative assertions.
        """
        invite = await _mint(shipped_gateway)
        store = _audit_store(shipped_gateway)
        before = (await store.get_by_id(invite.invite_id)).model_dump()

        for _ in range(2):
            refused = await client.post(
                SETTLE_PATH,
                params={"token": invite.token},
                headers=headers,
                json=body,
            )
            assert refused.status_code == expected_status
            assert not _leaks(refused.text, invite.token)
            assert "set-cookie" not in refused.headers
            assert (await store.get_by_id(invite.invite_id)).model_dump() == before
            assert store.settlements == [], "a rejected request must not record an answer"

        resolution = {"approved": True, "comment": "recipient's actual answer"}
        answered = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": resolution},
        )
        assert answered.status_code == 201
        assert len(store.settlements) == 1
        settlement = store.settlements[0]
        assert settlement.settlement_id == answered.json()["settlement_id"]
        assert settlement.invite_id == invite.invite_id
        assert settlement.interaction_id == INTERACTION
        assert settlement.payload == resolution
        consumed = await store.get_by_id(invite.invite_id)
        assert consumed.uses == 1
        assert consumed.status is InteractionInviteStatus.SETTLED

        replay = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": False}},
        )
        assert replay.status_code == 404
        assert (await store.get_by_id(invite.invite_id)).model_dump() == consumed.model_dump()
        assert store.settlements == [settlement]
        assert not client.cookies

    async def test_refusals_are_conditional_and_not_a_blanket_failure(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Anti-vacuity control for every 404 asserted above.

        A door that answered 404 to everything would pass each negative vector by
        accident. The same token, the same client and the same route must answer 200
        when only the secret is right, so each refusal above is conditional on the
        thing it names.
        """
        invite = await _mint(shipped_gateway, max_uses=2)

        wrong_identity = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers(FORWARD_IDENTITY)
        )
        unknown_token = await client.get(
            VIEW_PATH, params={"token": "f" * 16}, headers=_identity_headers()
        )
        correct = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )

        assert wrong_identity.status_code == 404
        assert unknown_token.status_code == 404
        assert correct.status_code == 200

        first = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"answer": "one"}},
        )
        second = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"answer": "two"}},
        )
        assert first.status_code == 201
        assert second.status_code == 201, "a max_uses=2 invite has two uses, and both are granted"
        assert len(_audit_store(shipped_gateway).settlements) == 2

        third = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"answer": "three"}},
        )
        assert third.status_code == 404, "the exhaustion gate closes the token, not the whole route"

    async def test_payload_change_cannot_redirect_the_interaction(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """The interaction id is derived from the invite, so a body cannot retarget it."""
        invite = await _mint(shipped_gateway)

        spoofed = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}, "interaction_id": "int-victim"},
        )
        assert spoofed.status_code == 422, "the request model must forbid an interaction_id"

        settled = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={"data": {"approved": True}},
        )
        assert settled.status_code == 201
        assert settled.json()["interaction_id"] == INTERACTION

    async def test_malicious_input_is_refused_or_kept_inert(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Hostile payload shapes are rejected as data, never interpreted."""
        invite = await _mint(shipped_gateway)

        for hostile in (
            {"data": ["not", "a", "mapping"]},
            {"data": "string"},
            {"data": None},
            {"unexpected": {}},
        ):
            response = await client.post(
                SETTLE_PATH,
                params={"token": invite.token},
                headers=_csrf_headers(),
                json=hostile,
            )
            assert response.status_code == 422, hostile

        inert = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_csrf_headers(),
            json={
                "data": {
                    "approved": "{{constructor.prototype.polluted}}",
                    "../../etc/passwd": "$(id)",
                    "token": "credential-shape-string",
                }
            },
        )
        assert inert.status_code == 201
        body = inert.json()
        assert set(body) == {"settlement_id", "interaction_id", "settled_at"}
        assert not _leaks(inert.text, invite.token)

    async def test_cross_tenant_tokens_and_ids_stay_in_their_own_workspace(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        """Two tenants on one process: a token only ever names its own workspace."""
        mine = await _mint(shipped_gateway, workspace_id="ws-alpha", interaction_id="int-alpha")
        theirs = await _mint(shipped_gateway, workspace_id="ws-beta", interaction_id="int-beta")

        alpha = await client.get(
            VIEW_PATH, params={"token": mine.token}, headers=_identity_headers()
        )
        beta = await client.get(
            VIEW_PATH, params={"token": theirs.token}, headers=_identity_headers()
        )
        assert alpha.status_code == 200
        assert beta.status_code == 200
        assert alpha.json()["workspace_id"] == "ws-alpha"
        assert beta.json()["workspace_id"] == "ws-beta"
        assert alpha.json()["interaction_id"] != beta.json()["interaction_id"]

        # An id belonging to another tenant is refused exactly like an unknown id:
        # the workspace binding lives in the gateway, not in the route.
        with pytest.raises(InteractionGatewayError) as refusal:
            await shipped_gateway.revoke_invite(theirs.invite_id, "ws-alpha")
        assert refusal.value.reason == "not_found"
        beta_invites = await shipped_gateway.list_workspace_invites("ws-beta")
        assert [invite.workspace_id for invite in beta_invites] == ["ws-beta"]
        assert theirs.token in [invite.token for invite in beta_invites]
        assert mine.token not in [invite.token for invite in beta_invites]

    async def test_state_changing_request_without_the_csrf_header_is_refused(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        invite = await _mint(shipped_gateway)

        preflightless = await client.post(
            SETTLE_PATH,
            params={"token": invite.token},
            headers=_identity_headers(),
            json={"data": {"approved": True}},
        )
        assert preflightless.status_code == 403
        assert CSRF_HEADER in preflightless.text
        assert _audit_store(shipped_gateway).settlements == []


class TestAC3InternalHitlBoundary:
    """AC3: the internal HITL regression is preserved, and the external door cannot reach it.

    The behavioral half of this criterion is the existing suites, re-run at the
    candidate SHA and recorded in ``docs/testing/issue-2724-current-attempt.md``
    (durable-run, member-HITL and durable-admission/fail-closed). What a test node
    can add here is the boundary claim itself: the non-member surface addresses
    only an invite token, so it cannot name — let alone answer — an internal ticket.
    """

    async def test_internal_hitl_regression_stays_out_of_reach_of_the_external_door(
        self,
        shipped_gateway: ExternalInteractionGateway,
        client: httpx.AsyncClient,
    ) -> None:
        schema = app.openapi()
        for path in (VIEW_PATH, SETTLE_PATH):
            parameters: set[str] = set()
            for operation in schema["paths"][path].values():
                parameters |= {p["name"] for p in operation.get("parameters", [])}
            assert parameters <= {"token", PROOF_HEADER.lower(), CSRF_HEADER.lower()}, path
            assert not {"run_id", "node_id", "ticket_id", "invite_id"} & parameters

        invite = await _mint(shipped_gateway)
        # An internal ticket id in the place of a token is a not-found, not a reveal.
        response = await client.get(
            VIEW_PATH, params={"token": "run-1/node-2"}, headers=_identity_headers()
        )
        assert response.status_code == 404
        assert _refusal_message(response) == NOT_FOUND_DETAIL
        assert invite.invite_id not in response.text


class TestDODCanonicalAuthority:
    """Definition of done: one authority, no parallel path."""

    async def test_canonical_authority_is_the_only_seam_the_door_reads(
        self, client: httpx.AsyncClient
    ) -> None:
        """Unconfigured fails closed, and a replacement gateway owns the answer.

        Both halves rule out a parallel authority: if a route cached invites, kept a
        second store, or fell back to any other path, a previously valid token would
        still resolve after the seam was removed or replaced. It does not, and with
        no gateway configured the door refuses service rather than revealing data.
        """
        configure_gateway(None)
        unconfigured = await client.get(
            VIEW_PATH, params={"token": "anything"}, headers=_identity_headers()
        )
        assert unconfigured.status_code == 503

        gateway = ExternalInteractionGateway(InMemoryInteractionInviteStore())
        configure_gateway(gateway)
        try:
            invite = await _mint(gateway)
            before = await client.get(
                VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
            )
            assert before.status_code == 200
        finally:
            configure_gateway(None)
        after = await client.get(
            VIEW_PATH, params={"token": invite.token}, headers=_identity_headers()
        )
        assert after.status_code == 503

    async def test_vector_table_matches_the_harness_vocabulary(self) -> None:
        """Every vector the issue names is either exercised here or blocked, once."""
        required = {
            criterion: set(vectors) for criterion, vectors in HARNESS.REQUIRED_COVERAGE.items()
        }
        declared_here = {key: set(value) for key, value in COVERED_VECTORS.items()}
        blocked = set(BLOCKED_VECTORS)

        assert set(required) == {"AC1", "AC2", "AC3", "AC4", "DOD"}
        for criterion, vectors in required.items():
            covered = declared_here.get(criterion, set())
            assert covered <= vectors, criterion
            unaccounted = vectors - covered - blocked
            assert not unaccounted, (
                f"{criterion} vectors with neither a node nor a blocker: {sorted(unaccounted)}"
            )
        assert not blocked & {v for vals in declared_here.values() for v in vals}

        for vectors in declared_here.values():
            for vector in vectors:
                assert vector in _test_function_names(), f"{vector} is declared but names no test"
        for vector in blocked:
            assert vector in {v for vals in required.values() for v in vals}, vector

    async def test_covered_vector_nodes_survive_the_gate_citation_rule(self) -> None:
        """A future claim can actually cite these nodes; the gate accepts them.

        ``_covers_problems`` refuses a citation whose node is missing, is an expected
        failure, or does not state the vector it is offered for. Running the real
        function against this real file proves the table below cannot drift into a
        shape the gate would reject - a renamed test, an added ``xfail``, or a name
        that stopped naming its vector.
        """
        for criterion, vectors in COVERED_VECTORS.items():
            for vector in vectors:
                candidates = _nodes_naming(vector)
                assert candidates, f"{criterion}/{vector} has no node naming it"
                accepted: list[str] = []
                for node in candidates:
                    problems = HARNESS._covers_problems(
                        criterion,
                        {"covers": {vector: node}},
                        exists=lambda name: (ROOT / name).is_file(),
                        read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
                    )
                    # The criterion's other vectors are intentionally uncited in this
                    # probe; only a refusal about this node says the citation is bad.
                    if not [problem for problem in problems if node in problem]:
                        accepted.append(node)
                assert accepted, f"{criterion}/{vector}: no citation the gate accepts"

        # The mirror image: a vector listed as blocked has no citable node here. If an
        # upstream fix turns one of the strict xfails green without the table moving,
        # this is the assertion that notices.
        for vector in BLOCKED_VECTORS:
            blocked_criterion = next(
                (key for key, vals in HARNESS.REQUIRED_COVERAGE.items() if vector in vals),
                None,
            )
            assert blocked_criterion, vector
            for node in _nodes_naming(vector):
                problems = HARNESS._covers_problems(
                    blocked_criterion,
                    {"covers": {vector: node}},
                    exists=lambda name: (ROOT / name).is_file(),
                    read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
                )
                assert [problem for problem in problems if node in problem], (
                    f"{vector} is blocked but {node} is citable"
                )

    async def test_blocked_vectors_name_an_owning_slice_or_environment(self) -> None:
        """A blocker without an owner is prose; every one here cites what must land."""
        for vector, reason in BLOCKED_VECTORS.items():
            assert reason.strip(), vector
            assert "#27" in reason or "CI" in reason or "deployed" in reason, vector
