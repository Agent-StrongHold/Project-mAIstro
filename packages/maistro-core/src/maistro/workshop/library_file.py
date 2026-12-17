"""Offline Workshop Library interchange. Definitions are data, never registrations.

Use ``python -m maistro.workshop.library_file widget.yaml layout.yaml > backup.jsonl``.
Supplying JSONL instead previews/validates and emits the same canonical backup.
This codec neither authorizes a renderer nor writes a Workspace.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

from maistro.workshop.model import CompositionLayout

Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")]
Title = Annotated[str, Field(min_length=1, max_length=80)]
MAX_BYTES = 2**20


class _Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    key: Key
    title: Title


class WidgetDefinition(_Definition):
    """A named preset for an existing host-governed module representation."""

    kind: Literal["widget"]
    module: Key
    representation: Key
    defaults: dict[str, JsonValue] = Field(default_factory=dict)


class Tab(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: Key
    title: Title
    hidden: bool = False
    layout: CompositionLayout


class LayoutDefinition(_Definition):
    kind: Literal["layout"]
    tabs: list[Tab] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def unique_tabs(self) -> LayoutDefinition:
        if len({tab.key for tab in self.tabs}) != len(self.tabs):
            raise ValueError("duplicate tab key")
        return self


Record = Annotated[WidgetDefinition | LayoutDefinition, Field(discriminator="kind")]
_adapter = TypeAdapter(Record)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError(f"invalid or duplicate key: {key!r}")
        result[key] = value
    return result


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return _unique(self.construct_pairs(node, deep=deep))


def parse_yaml(data: str) -> WidgetDefinition | LayoutDefinition:
    if len(data.encode()) > MAX_BYTES:
        raise ValueError("definition too large")
    # Aliases are unnecessary for portable definitions and can expand during serialization.
    for event in yaml.parse(data, Loader=_Loader):
        if isinstance(event, yaml.AliasEvent) or getattr(event, "tag", None) is not None:
            raise ValueError("YAML aliases and explicit tags are not supported")
    return _validate(yaml.load(data, Loader=_Loader))


def _validate(raw):
    if not isinstance(raw, dict) or type(raw.get("schema_version")) is not int:
        raise ValueError("expected integer schema_version")
    # Refuse non-JSON values rather than silently changing them in the backup.
    json.dumps(raw, allow_nan=False)
    return _adapter.validate_python(raw)


def parse_jsonl(data: str) -> list[WidgetDefinition | LayoutDefinition]:
    if len(data.encode()) > MAX_BYTES:
        raise ValueError("backup too large")
    records = []
    for i, line in enumerate(data.split("\n"), 1):
        if line.strip():
            try:
                records.append(_validate(json.loads(line, object_pairs_hook=_unique)))
            except ValueError as exc:
                raise ValueError(f"line {i}: {exc}") from exc
    return records


def backup(records: list[WidgetDefinition | LayoutDefinition]) -> str:
    """Emit a self-contained bundle, refusing conflicts and dangling widget references."""
    indexed = {}
    for record in records:
        identity = record.kind, record.key
        if identity in indexed and indexed[identity] != record:
            raise ValueError(f"conflicting definition: {record.kind}/{record.key}")
        indexed[identity] = record
    if not indexed:
        raise ValueError("empty backup")
    for record in indexed.values():
        if isinstance(record, LayoutDefinition):
            for tab in record.tabs:
                for region in tab.layout.regions:
                    if ("widget", region.widget_id) not in indexed:
                        raise ValueError(
                            f"{record.key}/{tab.key}: missing widget {region.widget_id}"
                        )
    result = "".join(
        json.dumps(
            indexed[k].model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
        for k in sorted(indexed)
    )
    if len(result.encode()) > MAX_BYTES:
        raise ValueError("backup too large")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    records = []
    try:
        remaining = MAX_BYTES
        for path in args.files:
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("input too large")
            if path.suffix == ".jsonl":
                records.extend(parse_jsonl(data.decode()))
            else:
                records.append(parse_yaml(data.decode()))
        sys.stdout.write(backup(records))
    except (OSError, ValueError, TypeError, yaml.YAMLError, RecursionError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
