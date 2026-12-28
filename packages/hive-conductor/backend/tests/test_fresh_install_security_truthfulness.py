"""Fresh-install truthfulness of the security surface (#399).

``stores._seed_messages`` used to run on every boot regardless of mode, and
one of its rows was a fabricated CRITICAL security finding ("XSS in
/v1/auth/callback" from "RedTeam", priority critical, category security).
A security-focused product therefore looked compromised the moment it was
installed, and no reviewer could tell that fiction from a real finding.

The fix follows the #840 precedent for the fabricated agent roster:

- production (the default) seeds no messages at all -- an empty inbox
  renders as "no messages", the same honesty rule the audit log already
  follows;
The demo-mode messages fixture and its HTTP surface (``/v1/messages``)
were later deleted outright -- routes/messages.py retired with the other
dead-weight Conductor routers, the inbox absorbed by attention, and
``stores._seed_messages`` a documented no-op -- so the demo/stamp and
API halves of this file went with them. What remains is the half that
still ships: production boots seed nothing, and a fresh install reports
an empty, truthful security surface.
"""

from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import stores  # noqa: E402


def _clear_messages() -> None:
    for key in list(stores.messages.keys()):
        stores.messages.pop(key, None)


@pytest.fixture(autouse=True)
def _clean_inbox():
    """Keep the shared session store clean: no test inherits seeded rows."""
    _clear_messages()
    yield
    _clear_messages()


def _production_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("config.get_settings", lambda: SimpleNamespace(hive_mode="production"))


class TestFreshInstallSeedsNoSecurityEvents:
    """A normal first boot must contain no fabricated vulnerability."""

    def test_full_boot_in_production_leaves_the_inbox_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _production_settings(monkeypatch)

        stores.initialize_stores()

        assert len(stores.messages) == 0

    def test_no_fabricated_critical_xss_row_after_boot(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _production_settings(monkeypatch)

        stores.initialize_stores()

        # Named explicitly because this exact row is the regression: a
        # fabricated CRITICAL finding is absent, not merely reduced.
        fabricated = [
            msg
            for msg in stores.messages.values()
            if msg.get("category") == "security"
            and msg.get("priority") == "critical"
            and "XSS" in str(msg.get("body", ""))
        ]
        assert fabricated == []

    def test_demo_gating_survives_a_second_boot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The empty result is the seed's choice, not a one-boot accident."""
        _production_settings(monkeypatch)

        for _ in range(2):
            stores.initialize_stores()
        assert len(stores.messages) == 0
