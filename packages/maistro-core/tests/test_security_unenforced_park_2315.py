"""#2315 — the remaining unenforced control stays CONNECT-parked, not fake-wired.

Round 2 wired ``task_policy`` (task admission), ``trust_boundary`` (sandbox
grants) and the OIDC auth selector; ``flag_response`` remains parked because
its warn-and-show contract conflicts with the shipped fail-closed
tool_result blocking — wiring it would weaken containment, so the park is
pinned here until a Sentinel warn-class policy is accepted.
"""

from __future__ import annotations

import json
from pathlib import Path

_DISPOSITIONS = Path(__file__).resolve().parents[3] / "quality" / "reachability-dispositions.json"

_PARKED = {
    "maistro.security.warden.flag_response",
}

_CONNECTED = {
    "maistro.security.guardrail",
    "maistro.security.strike_recovery",
    "maistro.security.task_policy",
    "maistro.security.trust_boundary",
}

_QUARANTINED = {
    # Demo session backend: no production selector outcome (pinned by
    # maistro-server tests/api/test_auth_selector_2315.py too).
    "maistro.security.auth_demo_cookie",
}


def test_security_unenforced_controls_connect_and_park() -> None:
    payload = json.loads(_DISPOSITIONS.read_text(encoding="utf-8"))
    group = next(g for g in payload["groups"] if g["id"] == "security-unenforced-controls")
    assert group["disposition"] == "CONNECT"
    modules = set(group["modules"])
    assert modules == _PARKED
    assert modules.isdisjoint(_CONNECTED)
    rationale = str(group["rationale"])
    assert "flag_response" in rationale
    assert "fail-closed" in rationale
    assert "guardrail" in rationale.lower() or "ToolGuardrail" in rationale
    assert "strike" in rationale.lower()
    assert "task_policy" in rationale
    assert "trust_boundary" in rationale


def test_auth_backends_group_names_the_live_selector_and_quarantine() -> None:
    payload = json.loads(_DISPOSITIONS.read_text(encoding="utf-8"))
    group = next(g for g in payload["groups"] if g["id"] == "security-auth-backends")
    assert group["disposition"] == "CONNECT"
    modules = set(group["modules"])
    # The live selector moved auth_jwt and auth_cookie out of the parked set.
    assert "maistro.security.auth_jwt" not in modules
    assert "maistro.security.auth_cookie" not in modules
    assert _QUARANTINED.issubset(modules)
    rationale = str(group["rationale"])
    assert "auth_demo_cookie" in rationale
    assert "quarantin" in rationale.lower()
