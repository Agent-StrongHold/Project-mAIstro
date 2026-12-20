"""services/persona_feedback.py — Persona/Workspace system, Phase I."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta

import pytest
from models.persona_feedback import PersonaFeedback
from pydantic import ValidationError
from services.persona_feedback import summarize


def _feedback(**overrides: object) -> PersonaFeedback:
    defaults: dict[str, object] = {
        "id": "fb-1",
        "persona_template_id": "pm_fleet",
        "workspace_id": "ws-1",
        "user_id": "u1",
        "thumb": "up",
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    return PersonaFeedback(**defaults)


def test_counts_thumbs_up_and_down() -> None:
    entries = [
        _feedback(id="1", thumb="up"),
        _feedback(id="2", thumb="up"),
        _feedback(id="3", thumb="down"),
    ]
    summary = summarize("pm_fleet", entries)
    assert summary.thumbs_up == 2
    assert summary.thumbs_down == 1


def test_ignores_feedback_for_other_personas() -> None:
    entries = [
        _feedback(id="1", persona_template_id="pm_fleet", thumb="up"),
        _feedback(id="2", persona_template_id="other_persona", thumb="down"),
    ]
    summary = summarize("pm_fleet", entries)
    assert summary.thumbs_up == 1
    assert summary.thumbs_down == 0
    assert [e.id for e in summary.recent] == ["1"]


def test_aggregates_across_different_workspaces_of_the_same_persona() -> None:
    """Phase I's acceptance bar: two workspaces of one persona both land in
    that persona's one aggregate."""
    entries = [
        _feedback(id="1", workspace_id="ws-a", thumb="up"),
        _feedback(id="2", workspace_id="ws-b", thumb="up"),
    ]
    summary = summarize("pm_fleet", entries)
    assert summary.thumbs_up == 2


def test_recent_is_most_recent_first_and_capped() -> None:
    now = datetime.now(UTC)
    entries = [_feedback(id=str(i), created_at=now + timedelta(minutes=i)) for i in range(3)]
    summary = summarize("pm_fleet", entries, recent_limit=2)
    assert [e.id for e in summary.recent] == ["2", "1"]


def test_empty_entries_yields_zero_counts() -> None:
    summary = summarize("pm_fleet", [])
    assert summary.thumbs_up == 0
    assert summary.thumbs_down == 0
    assert summary.recent == []


def test_persona_feedback_mutation_contracts() -> None:
    # models/persona_feedback.py L35: comment max_length=2000 exact boundary.
    assert len(_feedback(comment="x" * 2000).comment) == 2000
    with pytest.raises(ValidationError):
        _feedback(comment="x" * 2001)

    # services/persona_feedback.py L29-L33: kw-only recent_limit, default 20, exact == (not >= or is).
    assert (
        inspect.signature(summarize).parameters["recent_limit"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    entries = [_feedback(id=f"e-{i}", persona_template_id="pm_fleet") for i in range(25)]
    entries.append(_feedback(id="z-1", persona_template_id="zzz_other"))
    summary = summarize("".join(list("pm_fleet")), entries)
    assert summary.thumbs_up == 25
    assert len(summary.recent) == 20
