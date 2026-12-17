"""Plain-git backend for the version-control protocol.

The first, and simplest, way a Builder gets a working copy: an empty folder
under `git init`. Linked repositories and uploaded files are later sources
for the same working copy; this backend does not know about them.

Every git process runs with an environment this module builds itself. The
caller's environment and git configuration are not inherited, so:

* the recorded author is the Builder, never whoever started the server;
* no global or system git configuration applies (aliases, signing, templates);
* hooks do not run, so a file a Builder wrote into `.git/hooks` cannot execute
  on its next commit;
* a filesystem monitor, external diff program or textconv driver named in the
  working copy's own `.git/config` does not run either;
* git never prompts.

Not covered: a clean/smudge filter defined in the working copy's `.git/config`
still runs on `git add`. It runs with the environment built here (a PATH and
nothing else of the caller's), so it gains nothing over a command the Builder
could already run in the folder, but it is not stopped.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from maistro.protocols.version_control import Revision, VersionControlError

_TIMEOUT_S = 60
_FIELD = "\x1f"
_DEFAULT_BRANCH = "main"


class GitWorkingCopy:
    """A git working copy. Build one through `GitVersionControl`, not directly."""

    def __init__(self, root: Path, *, env: dict[str, str]) -> None:
        self._root = root
        self._env = env

    @property
    def root(self) -> Path:
        return self._root

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return _run_git(self._root, args, env=self._env, check=check)

    def head(self) -> str | None:
        result = self._git("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def status(self) -> str:
        return self._git("status", "--porcelain").stdout

    def diff(self) -> str:
        # Mark untracked files as intended additions so their content shows in
        # the diff. `--no-all` keeps removals unstaged, so they show too;
        # nothing is staged for the next commit by this.
        self._git("add", "--intent-to-add", "--no-all", "--", ".")
        return self._git("diff", "--no-ext-diff", "--no-textconv").stdout

    def commit(self, message: str) -> Revision | None:
        summary = message.strip()
        if not summary:
            raise VersionControlError("commit message must not be blank")
        self._git("add", "--all")
        if not self.status():
            return None
        self._git("commit", "--quiet", "--message", summary)
        head = self.head()
        if head is None:
            raise VersionControlError("git recorded no revision for the commit")
        return Revision(revision_id=head, summary=summary.splitlines()[0])

    def log(self, *, limit: int = 20) -> tuple[Revision, ...]:
        if limit < 1 or self.head() is None:
            return ()
        out = self._git("log", f"--max-count={limit}", f"--format=%H{_FIELD}%s").stdout
        revisions = []
        for line in out.splitlines():
            revision_id, _, summary = line.partition(_FIELD)
            revisions.append(Revision(revision_id=revision_id, summary=summary))
        return tuple(revisions)


class GitVersionControl:
    """Creates and opens plain-git working copies."""

    def __init__(
        self,
        *,
        author_name: str = "Maistro Builder",
        author_email: str = "builder@maistro.local",
    ) -> None:
        if not author_name.strip() or not author_email.strip():
            raise ValueError("author name and email must not be blank")
        self._env = _git_env(author_name.strip(), author_email.strip())

    @property
    def backend(self) -> str:
        return "git"

    def create(self, root: Path) -> GitWorkingCopy:
        root = Path(root)
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise VersionControlError(f"{root} is not an empty folder")
        root.mkdir(parents=True, exist_ok=True)
        resolved = root.resolve()
        _run_git(
            resolved,
            ("init", "--quiet", f"--initial-branch={_DEFAULT_BRANCH}"),
            env=self._env,
        )
        return GitWorkingCopy(resolved, env=self._env)

    def open(self, root: Path) -> GitWorkingCopy:
        resolved = Path(root).resolve()
        if not resolved.is_dir():
            raise VersionControlError(f"{root} is not a folder")
        result = _run_git(resolved, ("rev-parse", "--show-toplevel"), env=self._env, check=False)
        top = result.stdout.strip()
        if result.returncode != 0 or not top or Path(top).resolve() != resolved:
            raise VersionControlError(f"{root} is not the top folder of a git working copy")
        return GitWorkingCopy(resolved, env=self._env)


def _git_env(author_name: str, author_email: str) -> dict[str, str]:
    """The whole environment a git process gets; nothing else is inherited."""
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }


def _run_git(
    root: Path,
    args: tuple[str, ...],
    *,
    env: dict[str, str],
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    argv = [
        "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.fsmonitor=false",
        "-C",
        str(root),
        *args,
    ]
    try:
        result = subprocess.run(
            argv,
            env=env,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError as exc:
        raise VersionControlError("git is not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise VersionControlError(f"git {args[0]} timed out after {_TIMEOUT_S}s") from exc
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise VersionControlError(f"git {args[0]} failed: {detail}")
    return result
