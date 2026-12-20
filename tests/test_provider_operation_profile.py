"""Structural contract for the proposed read profile. No runtime claims."""

import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1] / "docs" / "architecture" / "provider-independence"


@pytest.mark.contract("boundary")
@pytest.mark.parametrize("name", ["jira-search.json", "records-list.yaml"])
def test_read_operation_boundary(name: str) -> None:
    schema = json.loads((ROOT / "read-operation.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    source = (ROOT / name).read_text(encoding="utf-8")
    operation = json.loads(source) if name.endswith(".json") else yaml.safe_load(source)
    validator.validate(operation)
    for invalid in (
        {"origin": "https://example.invalid"},
        {"headers": {"Authorization": "fixture"}},
        {"path": [".."]},
        {"path": ["https://example.invalid"]},
        {"query": {"q": {"input": "raw", "type": "expression"}}},
        {"method": "POST"},
        {"profile": "read.v2"},
        {"max_bytes": 0},
        {"max_bytes": 1048577},
    ):
        assert not validator.is_valid({**operation, **invalid}), invalid
