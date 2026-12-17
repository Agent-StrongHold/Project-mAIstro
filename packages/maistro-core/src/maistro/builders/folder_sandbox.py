"""File and command tools over one plain folder a Builder owns.

`LocalWorktreeSandbox` needs an existing repository with commits and works in
a worktree of it. A Builder that starts from an empty folder has neither, so
this is the same tool surface over a `WorkingCopy` and nothing else.

Every path is resolved and must stay inside the folder. The working copy's
own version-control folder is not reachable through the file tools: what git
does there is decided by `maistro.builders.vcs_git`, not by a file a model
wrote.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from maistro.builders.errors import SandboxEscapeError
from maistro.builders.sandbox import BuilderSandbox, SandboxedShell

if TYPE_CHECKING:
    from maistro.protocols.version_control import WorkingCopy

_VCS_FOLDER = ".git"
_LISTING_CAP = 500
_COMMAND_TIMEOUT_S = 120


@runtime_checkable
class BuilderFiles(BuilderSandbox, Protocol):
    """The sandbox tools plus a listing, which an empty folder needs first."""

    def list_files(self, glob: str = "**/*") -> list[str]: ...


class FolderSandbox:
    """`BuilderFiles` over the folder of one working copy."""

    def __init__(self, working_copy: WorkingCopy) -> None:
        self._copy = working_copy
        self._root = working_copy.root.resolve()
        self._shell = SandboxedShell(self._root)

    def _resolve(self, path: str) -> Path:
        resolved = (self._root / path).resolve()
        try:
            relative = resolved.relative_to(self._root)
        except ValueError:
            raise SandboxEscapeError(f"Path {path!r} escapes the Builder's folder") from None
        if relative.parts and relative.parts[0] == _VCS_FOLDER:
            raise SandboxEscapeError(f"Path {path!r} is inside the version-control folder")
        return resolved

    def _files(self, glob: str) -> list[Path]:
        pattern = Path(glob)
        if pattern.is_absolute() or glob.startswith(("/", "\\")) or ".." in pattern.parts:
            raise SandboxEscapeError(f"Glob {glob!r} escapes the Builder's folder")
        found = []
        for candidate in sorted(self._root.glob(glob)):
            resolved = candidate.resolve()
            if not resolved.is_file() or not resolved.is_relative_to(self._root):
                continue
            relative = resolved.relative_to(self._root)
            if relative.parts[0] != _VCS_FOLDER:
                found.append(relative)
        return found

    def read_file(self, path: str) -> str:
        return self._resolve(path).read_text(encoding="utf-8")

    def write_file(self, path: str, content: str) -> None:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def edit_file(self, path: str, old_string: str, new_string: str) -> str:
        target = self._resolve(path)
        text = target.read_text(encoding="utf-8")
        count = text.count(old_string)
        if count != 1:
            raise ValueError(
                f"old_string appears {count} times in {path!r}; it must match exactly one "
                "place, byte for byte. Re-read the file and include more surrounding text."
            )
        target.write_text(text.replace(old_string, new_string, 1), encoding="utf-8")
        return f"edited {path} (1 replacement)"

    def run_argv(self, argv: list[str], *, timeout: int = _COMMAND_TIMEOUT_S) -> str:
        return self._shell.run_argv(argv, timeout=timeout)

    def diff(self) -> str:
        return self._copy.diff()

    def list_files(self, glob: str = "**/*") -> list[str]:
        return [str(path) for path in self._files(glob)[:_LISTING_CAP]]

    def search(self, pattern: str, *, glob: str = "**/*") -> list[str]:
        matches = []
        for relative in self._files(glob):
            text = (self._root / relative).read_text(encoding="utf-8", errors="ignore")
            if pattern in text:
                matches.append(str(relative))
        return matches
