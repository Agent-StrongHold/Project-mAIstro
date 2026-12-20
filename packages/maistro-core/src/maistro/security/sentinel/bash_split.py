"""Compound-bash splitting for Sentinel / Builders (SPEC-121526-2cb5)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

FragmentVerdict = Literal["deny", "ask", "allow"]

_PRECEDENCE: dict[FragmentVerdict, int] = {"allow": 1, "ask": 2, "deny": 3}


class UnclassifiableBashError(Exception):
    def __init__(self, command: str) -> None:
        super().__init__(f"unclassifiable bash command: {command[:80]!r}")
        self.command = command


def _consume_quoted(command: str, start: int, quote: str) -> tuple[str, int] | None:
    j = start + 1
    n = len(command)
    while j < n:
        if quote == '"' and command[j] == "\\":
            j += 2
            continue
        if command[j] == quote:
            return command[start : j + 1], j + 1
        j += 1
    return None


def _flush_segment(parts: list[str], current: list[str]) -> None:
    parts.append("".join(current))


class _CompoundSplitter:
    def __init__(self, command: str) -> None:
        self._command = command
        self._parts: list[str] = []
        self._current: list[str] = []
        self._paren_depth = 0
        self._i = 0
        self._n = len(command)

    def _step_quoted_or_grouped(self, ch: str) -> bool:
        if ch in {"'", '"'}:
            self._read_quote(ch)
            return True
        if ch == "\\" and self._i + 1 < self._n:
            self._current.append(self._command[self._i : self._i + 2])
            self._i += 2
            return True
        if ch == "(":
            self._open_paren()
            return True
        if ch == ")":
            self._close_paren()
            return True
        return False

    def _step_top_level(self, ch: str) -> None:
        if self._paren_depth > 0:
            self._current.append(ch)
            self._i += 1
        elif ch in {";", "\n"}:
            self._break_segment(advance=1)
        elif ch in {"&", "|"}:
            advance = 2 if self._i + 1 < self._n and self._command[self._i + 1] == ch else 1
            self._break_segment(advance=advance)
        else:
            self._current.append(ch)
            self._i += 1

    def finish(self) -> tuple[list[str], list[str]]:
        while self._i < self._n:
            ch = self._command[self._i]
            if not self._step_quoted_or_grouped(ch):
                self._step_top_level(ch)
        if self._paren_depth > 0:
            raise UnclassifiableBashError(self._command)
        return self._parts, self._current

    def _read_quote(self, quote: str) -> None:
        chunk = _consume_quoted(self._command, self._i, quote)
        if chunk is None:
            raise UnclassifiableBashError(self._command)
        self._current.append(chunk[0])
        self._i = chunk[1]

    def _open_paren(self) -> None:
        self._paren_depth += 1
        self._current.append("(")
        self._i += 1

    def _close_paren(self) -> None:
        if self._paren_depth == 0:
            raise UnclassifiableBashError(self._command)
        self._paren_depth -= 1
        self._current.append(")")
        self._i += 1

    def _break_segment(self, *, advance: int) -> None:
        _flush_segment(self._parts, self._current)
        self._current = []
        self._i += advance


def split_compound_bash(command: str) -> list[str]:
    """Split on top-level separators; respect quotes and paren nesting."""
    parts, current = _CompoundSplitter(command).finish()
    _flush_segment(parts, current)
    return [p for p in parts if p.strip() != ""]


def verdict_for_fragments(
    fragments: list[str],
    *,
    classify: Callable[[str], FragmentVerdict],
) -> FragmentVerdict:
    verdict: FragmentVerdict = "allow"
    for fragment in fragments:
        piece = classify(fragment.strip())
        if _PRECEDENCE[piece] > _PRECEDENCE[verdict]:
            verdict = piece
    return verdict


def headless_compound_verdict(
    command: str,
    *,
    classify: Callable[[str], FragmentVerdict],
) -> FragmentVerdict:
    try:
        fragments = split_compound_bash(command)
    except UnclassifiableBashError:
        return "deny"
    if not fragments:
        return "deny"
    return verdict_for_fragments(fragments, classify=classify)
