"""Evolution API routes -- population, fitness, tournament, cycle control."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from services.request_principal import optional_actor_id

router = APIRouter(tags=["evolution"])


def _actor_principal_id(request: Request) -> str | None:
    explicit = getattr(request.state, "user_id", None)
    if explicit:
        return str(explicit)
    actor = optional_actor_id(request)
    return actor or None


@router.get("/status")
def evolution_status() -> dict:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        return svc.status()
    except RuntimeError:
        return {
            "running": False,
            "execution_available": False,
            "availability": "unavailable",
            "availability_reason": "evolution service not started",
            "domain_state_only": True,
            "cadence_authorized": False,
            "cadence_authority": "no agent authority",
            "cadence_authority_reason": "evolution service not started",
            "cadence_principal": None,
            "cycle_count": 0,
            "population_size": 0,
            "last_error": None,
            "last_run_id": None,
            "last_run_status": None,
            "tournament": {},
        }


@router.get("/population")
def list_population() -> list[dict]:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.population is None:
            return []
        return [g.model_dump(mode="json") for g in svc.population.list_all()]
    except RuntimeError:
        return []


@router.get("/population/{genome_id}")
def get_genome(genome_id: str) -> dict:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.population is None:
            raise HTTPException(status_code=404, detail="population not initialized")
        genome = svc.population.get(genome_id)
        if genome is None:
            raise HTTPException(status_code=404, detail="genome not found")
        return genome.model_dump(mode="json")
    except RuntimeError:
        raise HTTPException(status_code=503, detail="evolution service not started") from None


@router.get("/champion")
def get_champion() -> dict:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.population is None:
            return {"genome": None, "fitness": None}
        champ = svc.population.get_champion()
        if champ is None:
            return {"genome": None, "fitness": None}
        return {"genome": champ.model_dump(mode="json"), "fitness": champ.fitness_score}
    except RuntimeError:
        return {"genome": None, "fitness": None}


@router.get("/lineage/{genome_id}")
def get_lineage(genome_id: str) -> list[dict]:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.population is None:
            return []
        lineage = svc.population.get_lineage(genome_id)
        return [g.model_dump(mode="json") for g in lineage]
    except RuntimeError:
        return []


@router.get("/tournament/leaderboard")
def tournament_leaderboard(benchmark: str | None = None) -> list[dict]:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.tournament is None:
            return []
        return svc.tournament.get_leaderboard(benchmark)
    except RuntimeError:
        return []


@router.get("/tournament/battles")
def tournament_battles(
    genome_id: str | None = None,
    benchmark: str | None = None,
    limit: int = 50,
) -> list[dict]:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.tournament is None:
            return []
        return svc.tournament.get_battle_history(genome_id, benchmark, limit)
    except RuntimeError:
        return []


@router.get("/tournament/stats")
def tournament_stats() -> dict:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        if svc.tournament is None:
            return {}
        return svc.tournament.get_stats()
    except RuntimeError:
        return {}


class SeedPopulationBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    count: int = 10
    base_name: str = "evolved"


@router.post("/seed")
async def seed_population(body: SeedPopulationBody) -> dict:
    try:
        from services.evolution import get_evolution_service

        svc = get_evolution_service()
        seeded, population_size = await svc.seed_population(body.count)
        return {"seeded": seeded, "population_size": population_size}
    except RuntimeError:
        raise HTTPException(status_code=503, detail="evolution service not started") from None


@router.post("/cycle")
async def trigger_cycle(request: Request) -> dict:
    from services.evolution import (
        CanonicalEvolutionRunError,
        EvolutionServiceNotStarted,
        EvolutionUnavailableError,
        get_evolution_service,
    )

    try:
        svc = get_evolution_service()
        run_id = await svc._run_one_cycle(actor_principal_id=_actor_principal_id(request))
        return {"status": "completed", "cycle_count": svc.cycle_count, "run_id": run_id}
    except EvolutionServiceNotStarted as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "evolution_unavailable",
                "availability": "unavailable",
                "message": str(exc),
            },
        ) from None
    except EvolutionUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "evolution_unavailable",
                "availability": exc.availability,
                "message": str(exc),
            },
        ) from None
    except CanonicalEvolutionRunError as exc:
        # The Run was admitted and durably terminalized; this is execution
        # failure, not service availability failure. Preserve its identity.
        raise HTTPException(status_code=500, detail=exc.as_detail()) from None
    except Exception as exc:
        # Unexpected failures: kind only — messages stay in the server log
        # (CodeQL py/stack-trace-exposure).
        raise HTTPException(
            status_code=500,
            detail=f"{type(exc).__name__}: evolution failed; see server logs",
        ) from exc


@router.get("/generations")
async def generation_stack() -> list[dict]:
    """The stacked dependent generations, oldest first, with decision state (#2870)."""
    from services.evolution import EvolutionServiceNotStarted, get_evolution_service

    try:
        svc = get_evolution_service()
    except EvolutionServiceNotStarted:
        return []
    return await svc.generation_stack_snapshot()


@router.post("/generations/approve-all")
async def approve_all_generations(request: Request) -> dict:
    """Approve every undecided generation whose ancestors are all approved (#2870)."""
    approver = _actor_principal_id(request)
    if not approver:
        raise HTTPException(
            status_code=403, detail="generation approval requires an authenticated actor"
        )
    from services.evolution import EvolutionServiceNotStarted, get_evolution_service

    try:
        svc = get_evolution_service()
        nodes = await svc.approve_all_generations(decider=approver)
    except EvolutionServiceNotStarted as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return {"approved_by": approver, "stack": nodes}


@router.post("/generations/{run_id}/approve")
async def approve_generation(run_id: str, request: Request) -> dict:
    """Approve one generation of the stack; every ancestor must be approved (#2870)."""
    return await _record_generation_decision(run_id, request, approved=True)


@router.post("/generations/{run_id}/reject")
async def reject_generation(run_id: str, request: Request) -> dict:
    """Deny one generation; undecided descendants auto-deny with the reason (#2870)."""
    return await _record_generation_decision(run_id, request, approved=False)


async def _record_generation_decision(run_id: str, request: Request, *, approved: bool) -> dict:
    from services.evolution import EvolutionServiceNotStarted, get_evolution_service

    approver = _actor_principal_id(request)
    if not approver:
        # A stacked generation's approval must name its human; an anonymous
        # click is refused rather than recorded as an unattributable decision.
        raise HTTPException(
            status_code=403, detail="generation approval requires an authenticated actor"
        )
    try:
        svc = get_evolution_service()
        stack = await svc.decide_generation(run_id, approved=approved, decider=approver)
    except EvolutionServiceNotStarted as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        # Already decided (first decision wins) or not approvable (an
        # ancestor is undecided/unapproved): the recorded state is final.
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {
        "run_id": run_id,
        "decision": "approved" if approved else "rejected",
        "decided_by": approver,
        "stack": stack,
    }


@router.post("/pack-promotions/{request_id}/approve")
async def approve_pack_promotion(request_id: str, request: Request) -> dict:
    """Record the human approval for one pending preferred promotion (#2829)."""
    return await _record_pack_promotion_decision(request_id, request, approved=True)


@router.post("/pack-promotions/{request_id}/reject")
async def reject_pack_promotion(request_id: str, request: Request) -> dict:
    """Record the human rejection for one pending preferred promotion (#2829)."""
    return await _record_pack_promotion_decision(request_id, request, approved=False)


async def _record_pack_promotion_decision(
    request_id: str, request: Request, *, approved: bool
) -> dict:
    from services.evolution import (
        EvolutionServiceNotStarted,
        EvolutionUnavailableError,
        get_evolution_service,
    )

    approver = _actor_principal_id(request)
    if not approver:
        # A preferred promotion's approval must name its human; an anonymous
        # click is refused rather than recorded as an unattributable decision.
        raise HTTPException(
            status_code=403, detail="pack promotion approval requires an authenticated actor"
        )
    try:
        svc = get_evolution_service()
        decided = await svc.record_pack_approval_decision(
            request_id=request_id,
            approved=approved,
            approver=approver,
        )
        return {
            "request_id": decided.request_id,
            "status": decided.status,
            "approver": decided.approver,
            "decided_at": decided.decided_at,
        }
    except EvolutionServiceNotStarted as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "evolution_unavailable",
                "availability": "unavailable",
                "message": str(exc),
            },
        ) from None
    except EvolutionUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "evolution_unavailable",
                "availability": exc.availability,
                "message": str(exc),
            },
        ) from None
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        # An already-decided request: the recorded decision is final.
        raise HTTPException(status_code=409, detail=str(exc)) from None
