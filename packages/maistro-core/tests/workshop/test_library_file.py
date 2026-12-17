"""Workshop file interchange contracts; deliberately independent of a running host."""

import re
import runpy
import sys

import pytest

from maistro.workshop.library_file import MAX_BYTES, backup, main, parse_jsonl, parse_yaml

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


def test_duplicate_tab_keys_refused():
    with pytest.raises(ValueError, match="duplicate tab key"):
        parse_yaml(LAYOUT.replace("- key: review", "- key: build"))


@pytest.mark.parametrize(
    ("suffix", "key"),
    [
        ("1: one\n", r"ScalarNode\(tag='tag:yaml.org,2002:int', value='1'\)"),
        ("true: yes\n", r"ScalarNode\(tag='tag:yaml.org,2002:bool', value='true'\)"),
        ("? [a, b]\n: pair\n", r"SequenceNode\(tag='tag:yaml.org,2002:seq'"),
        ("nested: {deeper: [{2: two}]}\n", r"ScalarNode\(tag='tag:yaml.org,2002:int', value='2'\)"),
    ],
)
def test_non_string_yaml_keys_refused(suffix, key):
    # JSON has only string keys, so a key YAML reads as anything else cannot survive the backup.
    with pytest.raises(ValueError, match=f"invalid or duplicate key: {key}"):
        parse_yaml(WIDGET + suffix)


@pytest.mark.parametrize(
    "document",
    [
        "- schema_version: 1\n",
        "just a scalar\n",
        WIDGET.replace("schema_version: 1\n", ""),
        WIDGET.replace("schema_version: 1", "schema_version: true"),
        WIDGET.replace("schema_version: 1", "schema_version: '1'"),
        WIDGET.replace("schema_version: 1", "schema_version: 1.0"),
    ],
)
def test_schema_version_must_be_an_integer(document):
    with pytest.raises(ValueError, match=r"^expected integer schema_version$"):
        parse_yaml(document)


def test_jsonl_names_the_line_without_an_integer_schema_version():
    with pytest.raises(ValueError, match=r"^line 3: expected integer schema_version$"):
        parse_jsonl(backup([parse_yaml(WIDGET)]) + '\n[1]\n{"schema_version":true}')


def test_size_limits_count_encoded_bytes():
    # Fewer characters than the limit, more bytes: the cap is on what is stored, not on len().
    padding = "é" * (MAX_BYTES // 2)
    with pytest.raises(ValueError, match=r"^definition too large$"):
        parse_yaml(WIDGET + "# " + padding)
    line = backup([parse_yaml(WIDGET)])
    assert parse_jsonl(line + " " * (MAX_BYTES - len(line))) == [parse_yaml(WIDGET)]
    with pytest.raises(ValueError, match=r"^backup too large$"):
        parse_jsonl(line + " " * (MAX_BYTES - len(line) + 1))
    with pytest.raises(ValueError, match=r"^backup too large$"):
        parse_jsonl(line + padding)


def _bulky_widgets():
    """Two widgets that each fit the limit but together overflow it."""
    line = backup([parse_yaml(WIDGET)])
    blob = "x" * (MAX_BYTES * 3 // 5)
    return [
        parse_jsonl(line.replace("team.review", key).replace('"limit":5', f'"blob":"{blob}"'))[0]
        for key in ("team.first", "team.second")
    ]


def test_backup_refuses_empty_and_oversized_bundles():
    with pytest.raises(ValueError, match=r"^empty backup$"):
        backup([])
    with pytest.raises(ValueError, match=r"^empty backup$"):
        backup(parse_jsonl("\n  \n"))
    first, second = _bulky_widgets()
    assert len(backup([first]).encode()) < MAX_BYTES
    with pytest.raises(ValueError, match=r"^backup too large$"):
        backup([first, second])


def _cli(monkeypatch, capsys, *paths):
    monkeypatch.setattr(sys, "argv", ["library_file", *map(str, paths)])
    main()
    return capsys.readouterr().out


def test_cli_emits_the_same_canonical_backup_for_yaml_and_jsonl(tmp_path, monkeypatch, capsys):
    widget, layout, bundle = (tmp_path / n for n in ("widget.yaml", "layout.yml", "backup.jsonl"))
    widget.write_text(WIDGET)
    layout.write_text(LAYOUT)
    expected = backup([parse_yaml(WIDGET), parse_yaml(LAYOUT)])

    assert _cli(monkeypatch, capsys, widget, layout) == expected
    bundle.write_text(expected)
    assert _cli(monkeypatch, capsys, bundle) == expected
    # A definition repeated across a backup and its source file is one record, not a conflict.
    assert _cli(monkeypatch, capsys, bundle, widget) == expected


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({}, r"No such file or directory: '.*widget\.yaml'\n"),
        (
            {"layout.yaml": LAYOUT.encode()},
            r"team\.engineering/review: missing widget team\.review\n",
        ),
        ({"widget.yaml": WIDGET.encode() + b"oops: 3\n"}, r"Extra inputs are not permitted"),
        ({"widget.yaml": b"key: [unclosed\n"}, r"expected ',' or '\]'"),
        ({"widget.yaml": WIDGET.encode() + b"# \xff\n"}, r"'utf-8' codec can't decode byte 0xff"),
        ({"backup.jsonl": b'{"schema_version":1,"kind":"widget"'}, r"^line 1: "),
        ({"widget.yaml": WIDGET.encode() + b"#" * MAX_BYTES}, r"^input too large\n$"),
    ],
)
def test_cli_refusals_exit_1_with_the_reason_and_no_output(
    files, message, tmp_path, monkeypatch, capsys
):
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    with pytest.raises(SystemExit) as refused:
        _cli(monkeypatch, capsys, *(tmp_path / name for name in files or ["widget.yaml"]))
    assert refused.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert re.search(message, captured.err), captured.err


def test_cli_input_budget_is_shared_across_files(tmp_path, monkeypatch, capsys):
    first, second = tmp_path / "first.jsonl", tmp_path / "second.jsonl"
    for path, record in zip((first, second), _bulky_widgets(), strict=True):
        path.write_text(backup([record]))
    # Either file alone is a valid backup; together they exceed the one-megabyte input budget.
    assert _cli(monkeypatch, capsys, first) == first.read_text()
    with pytest.raises(SystemExit) as refused:
        _cli(monkeypatch, capsys, first, second)
    assert refused.value.code == 1
    assert capsys.readouterr() == ("", "input too large\n")


def test_python_dash_m_runs_the_cli(tmp_path, monkeypatch, capsys):
    widget = tmp_path / "widget.yaml"
    widget.write_text(WIDGET)
    monkeypatch.setattr(sys, "argv", ["library_file", str(widget)])
    # Drop the imported copy so runpy executes the module afresh as `__main__`, as `python -m` does.
    monkeypatch.delitem(sys.modules, "maistro.workshop.library_file")
    runpy.run_module("maistro.workshop.library_file", run_name="__main__", alter_sys=True)
    assert capsys.readouterr().out == backup([parse_yaml(WIDGET)])
