"""Contract tests for maistro.skills.importers.base."""

from __future__ import annotations

from typing import Any

from maistro.skills.importers.base import SkillImporter


class _DummyImporter:
    @property
    def format(self) -> str:
        return "dummy"

    def detect(self, source: dict[str, Any] | str) -> bool:
        return isinstance(source, str)

    def to_skill_definitions(self, source: dict[str, Any] | str) -> list[Any]:
        return []


def test_skill_importer_protocol_contract() -> None:
    assert isinstance(SkillImporter.format, property)
    assert isinstance(_DummyImporter(), SkillImporter)
    assert not isinstance(object(), SkillImporter)
