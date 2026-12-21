from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from typing import Any

from maistro.capabilities.protocols import CapabilityProvider, HarnessRunner
from maistro.capabilities.types import ProviderHealth


class _FakeProvider:
    name = "fake"
    slot = "web_search"
    trust_tier = "t0"

    def requires(self) -> tuple[str, ...]:
        return ()

    async def healthcheck(self) -> ProviderHealth:
        return ProviderHealth(healthy=True)


class _FakeHarnessRunner(_FakeProvider):
    async def start_session(self, agent_spec: Any, *, workdir: str) -> str:
        return "sess-1"

    async def send(self, session_id: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
        return {}

    async def stream(self, session_id: str) -> AsyncIterator[dict[str, Any]]:
        if False:
            yield {}

    async def stop(self, session_id: str) -> None:
        return None


def test_fake_provider_satisfies_protocol():
    assert isinstance(_FakeProvider(), CapabilityProvider)


def test_capability_provider_metadata_are_properties():
    assert isinstance(CapabilityProvider.name, property)
    assert isinstance(CapabilityProvider.slot, property)
    assert isinstance(CapabilityProvider.trust_tier, property)


def test_harness_runner_runtime_checkable_and_kwonly_workdir():
    assert isinstance(_FakeHarnessRunner(), HarnessRunner)
    sig = inspect.signature(HarnessRunner.start_session)
    assert sig.parameters["workdir"].kind is inspect.Parameter.KEYWORD_ONLY
