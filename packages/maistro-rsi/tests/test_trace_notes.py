"""Git-notes trace substrate: a promotion's verdict + reward vector are attached
to its commit on a dedicated notes ref, and a campaign is reconstructable from
git history alone. Real git repos (no mocks)."""

from __future__ import annotations

import inspect
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

import maistro_rsi.trace_notes as trace_notes_mod
from maistro_rsi.trace_notes import (
    NOTE_VERSION,
    RSI_NOTES_REF,
    RewardVector,
    TraceNote,
    read_campaign,
    read_trace_note,
    write_trace_note,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "f.txt").write_text("v0\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _commit(repo: Path, body: str, msg: str) -> str:
    (repo / "f.txt").write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _note(cycle: int, composite: float) -> TraceNote:
    return TraceNote(
        cycle=cycle,
        target="pkg/mod.py",
        accepted=True,
        kind="doc",
        model="qwen",
        files_touched=1,
        reward=RewardVector(delta_pass=1.0, composite=composite, mutation_score=0.8),
        gates={"tests_pass": True, "tests_pin_behavior": True},
        note=f"cycle {cycle}",
    )


def test_json_round_trip() -> None:
    note = _note(3, 0.42)
    back = TraceNote.from_json(note.to_json())
    assert back == note
    assert back.reward.mutation_score == 0.8


def test_inventory_evidence_round_trips_and_stays_optional() -> None:
    # #306: the promotion record carries the protected-inventory evidence
    # (counts, capped deleted list, override flag). Older notes without it
    # still parse, and the field stays None rather than fabricating a value.
    note = _note(5, 0.5)
    note.inventory = {
        "base": 2,
        "candidate": 1,
        "deleted": ["tests/test_value.py::test_two"],
        "deleted_count": 1,
        "added": [],
        "override": True,
    }
    back = TraceNote.from_json(note.to_json())
    assert back.inventory == note.inventory

    legacy = TraceNote.from_json(_note(1, 0.1).to_json())
    assert legacy.inventory is None


def test_from_json_tolerates_unknown_fields() -> None:
    # A note written by a newer schema must not crash an older reader.
    blob = '{"cycle": 1, "target": "x", "accepted": true, "kind": "doc", "model": "m",'
    blob += ' "files_touched": 0, "reward": {"composite": 0.1}, "gates": {},'
    blob += ' "note": "", "version": 1, "future_field": 99}'
    note = TraceNote.from_json(blob)
    assert note.cycle == 1
    assert note.reward.composite == 0.1


def test_write_then_read_note(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sha = _commit(repo, "v1\n", "promotion 1")
    assert write_trace_note(repo, sha, _note(1, 0.5)) is True
    got = read_trace_note(repo, sha)
    assert got is not None
    assert got.cycle == 1
    assert got.reward.composite == 0.5
    assert got.gates["tests_pin_behavior"] is True


def test_write_is_idempotent_replaces(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sha = _commit(repo, "v1\n", "promotion 1")
    write_trace_note(repo, sha, _note(1, 0.5))
    write_trace_note(repo, sha, _note(1, 0.9))  # -f replaces
    got = read_trace_note(repo, sha)
    assert got is not None
    assert got.reward.composite == 0.9


def test_read_note_absent_is_none(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sha = _commit(repo, "v1\n", "unannotated")
    assert read_trace_note(repo, sha) is None


def test_read_campaign_reconstructs_promotions_newest_first(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sha1 = _commit(repo, "v1\n", "promotion 1")
    write_trace_note(repo, sha1, _note(1, 0.3))
    # An un-annotated bookkeeping commit in between is skipped by the walk.
    _commit(repo, "v1b\n", "resume: reapply")
    sha2 = _commit(repo, "v2\n", "promotion 2")
    write_trace_note(repo, sha2, _note(2, 0.7))

    campaign = read_campaign(repo)
    assert [note.cycle for _, note in campaign] == [2, 1]
    assert [sha for sha, _ in campaign] == [sha2, sha1]


def test_notes_live_on_dedicated_ref(tmp_path: Path) -> None:
    # The RSI ref is isolated from refs/notes/commits so it never collides with
    # a user's own git notes.
    repo = _repo(tmp_path)
    sha = _commit(repo, "v1\n", "promotion 1")
    write_trace_note(repo, sha, _note(1, 0.5))
    assert RSI_NOTES_REF == "refs/notes/rsi"
    default = subprocess.run(
        ["git", "notes", "show", sha], cwd=str(repo), capture_output=True, text=True
    )
    assert default.returncode != 0  # nothing on the default ref


def test_trace_notes_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_git = trace_notes_mod._git
    # L42 NOTE_VERSION == 1, L66 RewardVector.composite == 0.0, L113 sort_keys=True
    assert NOTE_VERSION == 1
    assert RewardVector().composite == 0.0
    sample = _note(1, 0.5)
    assert sample.to_json() == json.dumps(asdict(sample), sort_keys=True)
    assert sample.to_json().index('"accepted"') < sample.to_json().index('"cycle"')

    # L175 read_campaign (*, limit=1000)
    assert (
        inspect.signature(read_campaign).parameters["limit"].kind is inspect.Parameter.KEYWORD_ONLY
    )
    assert inspect.signature(read_campaign).parameters["limit"].default == 1000

    # L124 (_git default check=True), L130 (timeout=60), L132 (returncode != 0 vs > 0 and < 0)
    seen_timeouts: list[object] = []

    def _make_proc(rc: int, out: str = "", err: str = "boom") -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["git"], returncode=rc, stdout=out, stderr=err)

    for bad_rc in (1, -1):
        seen_timeouts.clear()

        def _fake_run(
            *args: object, _rc: int = bad_rc, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            seen_timeouts.append(kwargs.get("timeout"))
            return _make_proc(_rc)

        monkeypatch.setattr(trace_notes_mod.subprocess, "run", _fake_run)
        with pytest.raises(RuntimeError):
            trace_notes_mod._git(tmp_path, "status")
        assert seen_timeouts == [60]

    # L157/L159 write_trace_note catches RuntimeError, OSError, SubprocessError and returns False
    for exc in (RuntimeError("r"), OSError("o"), subprocess.SubprocessError("s")):

        def _boom(*args: object, _e: Exception = exc, **kwargs: object) -> object:
            raise _e

        monkeypatch.setattr(trace_notes_mod, "_git", _boom)
        assert write_trace_note(tmp_path, "deadbeef", sample) is False

    # L165 read_trace_note returns None on rc=1/rc=-1 even with valid JSON stdout, AND on rc=0 with blank stdout
    valid_json = sample.to_json()
    for rc, out in ((1, valid_json), (-1, valid_json), (0, "   \n")):
        monkeypatch.setattr(
            trace_notes_mod, "_git", lambda *a, _rc=rc, _o=out, **kw: _make_proc(_rc, _o)
        )
        assert read_trace_note(tmp_path, "deadbeef") is None

    # L169 read_trace_note catches JSONDecodeError, TypeError, ValueError and returns None
    monkeypatch.setattr(trace_notes_mod, "_git", lambda *a, **kw: _make_proc(0, "{not-json"))
    assert read_trace_note(tmp_path, "deadbeef") is None
    monkeypatch.setattr(trace_notes_mod, "_git", lambda *a, **kw: _make_proc(0, "[1, 2, 3]"))
    assert read_trace_note(tmp_path, "deadbeef") is None

    monkeypatch.setattr(trace_notes_mod, "_git", lambda *a, **kw: _make_proc(0, valid_json))
    monkeypatch.setattr(
        TraceNote,
        "from_json",
        classmethod(lambda cls, blob: (_ for _ in ()).throw(ValueError("bad"))),
    )
    assert read_trace_note(tmp_path, "deadbeef") is None

    # L187/L189 read_campaign passes check=False and returns [] for both rc=1 and rc=-1
    # Stub read_trace_note to return a real note so bypassing L189 would return [("abc", sample)] != []
    monkeypatch.setattr(trace_notes_mod, "_git", real_git)
    monkeypatch.setattr(trace_notes_mod, "read_trace_note", lambda _cwd, _sha: sample)
    for bad_rc in (1, -1):
        monkeypatch.setattr(
            trace_notes_mod.subprocess,
            "run",
            lambda *a, _rc=bad_rc, **kw: _make_proc(_rc, "abc\n"),
        )
        assert read_campaign(tmp_path) == []
