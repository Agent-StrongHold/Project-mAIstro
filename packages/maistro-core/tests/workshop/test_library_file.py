"""Workshop file interchange contracts; deliberately independent of a running host."""

import pytest

from maistro.workshop.library_file import backup, parse_jsonl, parse_yaml

WIDGET = """schema_version: 1
kind: widget
key: team.review
title: Review queue
module: attention
representation: list
defaults: {limit: 5}
"""
LAYOUT = """schema_version: 1
kind: layout
key: team.engineering
title: Engineering
tabs:
  - key: build
    title: Build
    layout: {regions: []}
  - key: review
    title: Review
    layout:
      regions:
        - id: wi-first
          widget_id: team.review
          pinned: true
          size: '2'
          config: {limit: 3}
"""


def test_split_tabs_round_trip():
    widget, layout = parse_yaml(WIDGET), parse_yaml(LAYOUT)
    data = backup([widget, layout])
    restored = parse_jsonl(data)
    assert restored == [layout, widget]
    assert backup(restored + restored) == data
    assert backup(restored[::-1]) == data


def test_missing_and_conflicting_dependencies_refused():
    with pytest.raises(ValueError, match=r"review: missing widget team.review"):
        backup([parse_yaml(LAYOUT)])
    with pytest.raises(ValueError, match="conflicting definition"):
        backup([parse_yaml(WIDGET), parse_yaml(WIDGET.replace("limit: 5", "limit: 6"))])


@pytest.mark.parametrize("suffix", ["title: Duplicate", "oops: 3", "extra: &v [1, 2]\nx: *v"])
def test_malformed_yaml_refused(suffix):
    with pytest.raises(ValueError):
        parse_yaml(WIDGET + suffix)


def test_jsonl_names_bad_line():
    with pytest.raises(ValueError, match="line 2:"):
        parse_jsonl(backup([parse_yaml(WIDGET)]) + '{"key":"a","key":"b"}')
