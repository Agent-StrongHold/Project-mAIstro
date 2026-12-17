"""Version-control protocol: the seam between a working copy and the tool that tracks it.

A Builder edits files in a working copy and records its progress as
revisions. Which tool records them is a deployment choice, not something the
Builder knows: plain git is the first backend (`maistro.builders.vcs_git`),
and another (Jujutsu, for one) can be added behind the same two protocols
without touching a caller.

The surface is deliberately small. It covers what a Builder needs to start
from nothing, see what it changed, and record a step:

* `VersionControl.create` turns an empty folder into a tracked working copy;
* `VersionControl.open` attaches to one that already exists;
* `WorkingCopy` reports state (`head`, `status`, `diff`, `log`) and records
  a revision (`commit`).

Publishing (push, pull request) is not here. It is an effect on a system
other people can see and is governed separately.

The methods are synchronous because the backends shell out to a local tool.
Async callers run them on a worker thread.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pathlib import Path


class VersionControlError(RuntimeError):
    """The backend refused or failed an operation; the message says which and why."""


@dataclass(frozen=True)
class Revision:
    """One recorded step: the backend's identifier and the first line of its message."""

    revision_id: str
    summary: str


@runtime_checkable
class WorkingCopy(Protocol):
    """A folder of files whose history a version-control backend records."""

    @property
    def root(self) -> Path:
        """The folder the working copy lives in."""
        ...

    def head(self) -> str | None:
        """The identifier of the latest revision, or None before the first one."""
        ...

    def status(self) -> str:
        """Changed, added and removed paths not yet recorded; empty when clean."""
        ...

    def diff(self) -> str:
        """A unified diff of everything not yet recorded, new files included."""
        ...

    def commit(self, message: str) -> Revision | None:
        """Record every pending change as one revision; None when nothing is pending."""
        ...

    def log(self, *, limit: int = 20) -> tuple[Revision, ...]:
        """The latest revisions, newest first."""
        ...


@runtime_checkable
class VersionControl(Protocol):
    """Creates and opens working copies for one backend."""

    @property
    def backend(self) -> str:
        """The backend's short name, for example ``git``."""
        ...

    def create(self, root: Path) -> WorkingCopy:
        """Start tracking `root`, which must be missing or an empty folder."""
        ...

    def open(self, root: Path) -> WorkingCopy:
        """Attach to the working copy whose top folder is `root`."""
        ...
