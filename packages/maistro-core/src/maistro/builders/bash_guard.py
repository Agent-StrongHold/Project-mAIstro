"""Compound-bash policy for Builders sandbox argv (SPEC-121526-2cb5)."""

from __future__ import annotations

from pathlib import Path

from maistro.builders.errors import BlockedCommandError
from maistro.builders.sandbox import sandbox_fragment_policy_verdict
from maistro.security.sentinel.bash_split import FragmentVerdict, headless_compound_verdict

_SHELL_NAMES = frozenset({"sh", "bash", "dash", "zsh", "ksh"})


def _shell_basename(argv0: str) -> str:
    return Path(argv0).name.lower()


def shell_script_from_argv(argv: list[str]) -> str | None:
    """Return the shell script when ``argv`` is a ``shell -c script`` invocation."""
    if len(argv) < 3:
        return None
    if argv[-2] != "-c":
        return None
    if _shell_basename(argv[0]) not in _SHELL_NAMES:
        return None
    script = argv[-1]
    return script if isinstance(script, str) and script.strip() else None


def compound_shell_verdict(script: str) -> FragmentVerdict:
    """Most-restrictive fragment verdict for one shell script string."""
    return headless_compound_verdict(script, classify=sandbox_fragment_policy_verdict)


def guard_compound_shell_argv(argv: list[str]) -> None:
    """Refuse ``shell -c`` argv when compound analysis yields deny (fail closed)."""
    script = shell_script_from_argv(argv)
    if script is None:
        return
    verdict = compound_shell_verdict(script)
    if verdict == "deny":
        raise BlockedCommandError(f"Blocked compound shell command: {script!r}")


def guard_compound_shell_argv_error(argv: list[str]) -> str | None:
    """Tool-friendly error string for dispatch; mirrors :func:`guard_compound_shell_argv`."""
    try:
        guard_compound_shell_argv(argv)
    except BlockedCommandError as exc:
        return f"[tool error] {exc}"
    return None
