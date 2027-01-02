"""Builders interactive app — Textual TUI.

Flow:
  1. Welcome screen: "Open a repo" (paste a local path or git URL) or "Resume session"
     (pick from recently-opened local checkouts)
  2. A local path is used directly; a git URL is cloned to a host cache dir. No
     Docker/dev-container involved — the agent loop already operates on the
     local filesystem via LocalWorktreeSandbox, so a container session added
     nothing but a startup failure (see _builders_sessions.py).
  3. Drops into the coding session TUI (agent loop + diff viewer)
"""

from __future__ import annotations

# mypy: disable-error-code="misc,untyped-decorator,unused-ignore"
import tempfile
from datetime import datetime
from pathlib import Path

from textual import on, work  # type: ignore[import-not-found]
from textual.app import App, ComposeResult  # type: ignore[import-not-found]
from textual.binding import Binding  # type: ignore[import-not-found]
from textual.containers import Horizontal, Vertical  # type: ignore[import-not-found]
from textual.screen import ModalScreen  # type: ignore[import-not-found]
from textual.widgets import (  # type: ignore[import-not-found]
    Button,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Static,
)

from maistro.cli._builders_sessions import (
    BuilderSessionEntry,
    get_session,
    load_sessions,
    make_session_id,
    record_session,
)
from maistro.tools.git.server import ClonePolicyError, git_clone, validate_clone_source

_GIT_URL_PREFIXES = ("http://", "https://", "git@", "ssh://")
# Candidate source must pass through `git_clone`, whose workspace containment
# and digest verification are the one #404 clone authority. Keep the UI cache
# under that approved root instead of maintaining a second raw-git path.
_BUILDERS_CACHE_DIR = Path(tempfile.gettempdir()) / "maistro-workspace" / "builders_repos"


def _is_git_url(repo: str) -> bool:
    # `git://` is rejected before classification (#404): the protocol is
    # unauthenticated and unencrypted, so a clone from it is candidate source
    # an attacker could substitute on-path. The `.endswith(".git")` catch-all
    # below would otherwise wave `git://host/repo.git` straight through, and
    # git parses remote schemes case-insensitively (RFC 3986), so the check is
    # case-insensitive too.
    #
    # Classification is not acceptance: a URL classified here still has to
    # pass `validate_clone_source` in `_open_repo` before any subprocess —
    # the same verdict as the MCP git tool, so `http://` (unauthenticated
    # transport), off-allowlist hosts, scp-style spellings and `-`-prefixed
    # flag strings are refused on every surface, not just this one.
    if repo.lower().startswith("git://"):
        return False
    return repo.startswith(_GIT_URL_PREFIXES) or repo.endswith(".git")


class WelcomeScreen(Vertical):
    """Landing screen — pick a repo or resume a session."""

    def compose(self) -> ComposeResult:
        yield Static(
            "\n  [bold cyan]maistro builders[/bold cyan]\n\n"
            "  Open a repo to start coding.\n"
            "  Paste a git URL, a local path, or pick a recent session.\n",
            id="welcome-title",
        )
        yield Label("  Repo URL or path:")
        yield Input(
            placeholder="https://github.com/org/repo  or  /path/to/local/repo",
            id="repo-input",
        )
        yield Label("")
        yield Horizontal(
            Button("Open", variant="primary", id="btn-open"),
            Button("Resume", variant="default", id="btn-resume"),
            id="welcome-buttons",
        )
        yield Static("", id="recent-sessions")


class SessionPickerScreen(ModalScreen[str | None]):
    """Modal to pick a recent session to resume."""

    BINDINGS = [("escape", "cancel", "Cancel")]  # type: ignore[assignment, misc]  # noqa: RUF012

    def __init__(self, sessions: list[BuilderSessionEntry]) -> None:
        super().__init__()
        self.sessions = sessions

    def compose(self) -> ComposeResult:
        with Vertical(id="session-picker"):
            yield Static("[bold]Recent sessions[/bold]\n")
            for s in self.sessions:
                status_icon = {"available": "🟢", "missing": "⚪"}.get(s.status_label, "⚫")
                when = datetime.fromtimestamp(s.last_opened).strftime("%Y-%m-%d %H:%M")
                label = f"{status_icon} {s.repo_url}  [dim]{s.path}  {when}[/dim]"
                yield Button(label, id=f"pick-{s.id}", classes="session-btn")
            yield Button("Cancel", variant="default", id="pick-cancel")

    @on(Button.Pressed, "#pick-cancel")
    def cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, ".session-btn")
    def pick(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        session_id = btn_id.replace("pick-", "", 1)
        self.dismiss(session_id)


class CodingScreen(Vertical):
    """The actual coding session — agent chat + diff viewer."""

    BINDINGS = [  # type: ignore[assignment, misc]  # noqa: RUF012
        Binding("ctrl+q", "quit", "Quit"),
        Binding("ctrl+d", "show_diff", "Diff"),
        Binding("ctrl+a", "apply_changes", "Apply"),
        Binding("ctrl+r", "reject_changes", "Reject"),
    ]

    def __init__(
        self,
        session_id: str,
        repo_url: str,
        work_dir: Path,
        canonical_run_ids: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.session_id = session_id
        self.repo_url = repo_url
        self.work_dir = work_dir
        self.canonical_run_ids = list(canonical_run_ids or [])
        self._builder_session: object | None = None
        self._turn_runner: object | None = None
        self._pending_diff: str = ""
        self._accepted_hunk_indices: set[int] | None = None

    def compose(self) -> ComposeResult:
        yield Horizontal(
            Vertical(
                Static(
                    self._session_bar_text(),
                    id="session-bar",
                ),
                RichLog(id="chat-log", highlight=True, markup=True),
                Input(placeholder="Tell the agent what to do...", id="chat-input"),
                id="chat-pane",
            ),
            Vertical(
                Static("[bold]diff[/bold]", id="diff-title"),
                RichLog(id="diff-viewer", highlight=True, markup=True),
                id="diff-pane",
            ),
            id="coding-layout",
        )

    def on_mount(self) -> None:
        chat = self.query_one("#chat-log", RichLog)
        chat.write("[dim]Session started. Type a task or ask a question.[/dim]")
        self.query_one("#chat-input", Input).focus()

    @on(Input.Submitted, "#chat-input")
    def on_chat_input(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        event.input.value = ""
        chat = self.query_one("#chat-log", RichLog)
        chat.write(f"\n[bold cyan]you:[/bold cyan] {text}")
        self._run_agent_turn(text)

    def _session_bar_text(self) -> str:
        latest = self.canonical_run_ids[-1] if self.canonical_run_ids else "none"
        return (
            f"[bold]session:[/bold] {self.session_id}  [bold]repo:[/bold] {self.repo_url}  "
            f"[bold]canonical run:[/bold] {latest}"
        )

    async def _get_execution(self) -> tuple[object, object]:
        if self._builder_session is None or self._turn_runner is None:
            from maistro.builders.agent_loop import AgentLoopConfig, TurnRunner
            from maistro.builders.sandbox import LocalWorktreeSandbox
            from maistro.builders.session import BuilderSession
            from maistro.builders.tool_dispatch import turn_context_from_env

            session = BuilderSession(sandbox=LocalWorktreeSandbox(self.work_dir))
            runner = TurnRunner(
                session=session,
                config=AgentLoopConfig(turn_context=turn_context_from_env()),
            )
            # Builders left M1. The turn runner stays without a model client
            # until #3385 reconnects the client to maistro-server.
            self._builder_session = session
            self._turn_runner = runner

        return self._builder_session, self._turn_runner

    @work(exclusive=True)
    async def _run_agent_turn(self, text: str) -> None:
        chat = self.query_one("#chat-log", RichLog)
        try:
            from maistro.builders.interactive import (
                BuildersExecutionSpine,
                InteractiveTurnResult,
            )
            from maistro.runs.model import RunStatus

            session, runner = await self._get_execution()
            session.add_user(text)  # type: ignore[attr-defined]
            messages = list(session.messages)  # type: ignore[attr-defined]
            # The spine owns an aiosqlite connection (or a PostgreSQL pool
            # user). Open it for the turn and release it in `finally` so a
            # finished or failed turn never keeps the process alive.
            spine = await BuildersExecutionSpine.open()
            try:
                result = await spine.executor().execute(  # type: ignore[attr-defined]
                    session_id=self.session_id,
                    repo=str(self.work_dir),
                    prompt=text,
                    messages=messages,
                    runner=runner,
                )
            finally:
                await spine.close()  # type: ignore[attr-defined]
            if not isinstance(result, InteractiveTurnResult):  # pragma: no cover - type guard
                raise TypeError("canonical Builders executor returned an invalid result")
            self.canonical_run_ids.append(result.run_id)
            from maistro.cli._builders_sessions import record_session_run

            record_session_run(self.session_id, result.run_id)
            self.query_one("#session-bar", Static).update(self._session_bar_text())
            if result.status is not RunStatus.COMPLETED:
                self._write_failed_turn(chat, result.run_id, result.error)
                return
            chat.write(f"\n[bold green]agent:[/bold green] {result.output or 'done'}")
            self._refresh_pending_diff(session)  # type: ignore[arg-type]
        except ImportError:
            chat.write("[yellow]Agent not available (install maistro-core[builders,llm]).[/yellow]")
            chat.write(f"[dim]You said: {text}[/dim]")
        except Exception as exc:
            chat.write(f"[red]Error: {exc}[/red]")

    def _write_failed_turn(self, chat: RichLog, run_id: str, error: str) -> None:
        if "#3385" in error:
            chat.write(
                "[yellow]Builders model calls are disabled until the client uses "
                "maistro-server (#3385).[/yellow]"
            )
            return
        chat.write(f"[red]Canonical run {run_id} failed: {error}[/red]")

    def _refresh_pending_diff(self, session: object) -> None:
        sandbox = getattr(session, "sandbox", None)
        if sandbox is None or not hasattr(sandbox, "diff"):
            self._pending_diff = ""
            return
        try:
            self._pending_diff = str(sandbox.diff())
        except Exception:
            self._pending_diff = ""
        self._accepted_hunk_indices = None

    def action_show_diff(self) -> None:
        viewer = self.query_one("#diff-viewer", RichLog)
        viewer.clear()
        if not self._pending_diff.strip():
            viewer.write("[dim]No diff yet. Run a turn that edits files, then press Diff.[/dim]")
            return
        viewer.write(self._pending_diff)

    def action_apply_changes(self) -> None:
        from maistro.builders.hunk_apply import finalize_worktree_diff

        chat = self.query_one("#chat-log", RichLog)
        if not self._pending_diff.strip():
            chat.write("[dim]No changes to apply.[/dim]")
            return
        try:
            # The session's sandbox edits ``work_dir`` in place and the pending
            # diff is read back from that same directory, so the changes are
            # already there. Replaying the patch onto them cannot apply; the
            # action settles them instead: accepted hunks stay, rejected ones
            # are taken back out.
            count = finalize_worktree_diff(
                self.work_dir,
                self._pending_diff,
                accepted_hunk_indices=self._accepted_hunk_indices,
                confirmed=True,
            )
        except Exception as exc:
            chat.write(f"[red]Apply failed: {exc}[/red]")
            return
        chat.write(f"[green]Applied {count} hunk(s).[/green]")
        self._pending_diff = ""
        self._accepted_hunk_indices = None
        self.action_show_diff()

    def action_reject_changes(self) -> None:
        chat = self.query_one("#chat-log", RichLog)
        if not self._pending_diff.strip():
            chat.write("[dim]No changes to reject.[/dim]")
            return
        self._pending_diff = ""
        self._accepted_hunk_indices = None
        viewer = self.query_one("#diff-viewer", RichLog)
        viewer.clear()
        viewer.write("[dim]Pending diff cleared (worktree files unchanged).[/dim]")
        chat.write("[dim]Rejected pending diff view.[/dim]")


class BuildersApp(App[None]):
    """maistro builders — interactive AI coding environment."""

    TITLE = "maistro builders"
    CSS = """
    #welcome-title { padding: 1 2; }
    #repo-input { margin: 0 2; width: 90%; }
    #welcome-buttons { margin: 0 2; height: 3; }
    #welcome-buttons Button { margin-right: 1; }
    #session-picker { padding: 1 2; border: solid green; width: 60; height: auto; }
    #coding-layout { height: 1fr; }
    #chat-pane { width: 2fr; }
    #diff-pane { width: 1fr; border-left: solid $surface; }
    #chat-log { height: 1fr; }
    #diff-viewer { height: 1fr; }
    #session-bar { padding: 0 1; background: $surface; }
    #diff-title { padding: 0 1; background: $surface; }
    """

    BINDINGS = [("ctrl+q", "quit", "Quit")]  # type: ignore[assignment, misc]  # noqa: RUF012

    def compose(self) -> ComposeResult:
        yield Header()
        yield WelcomeScreen()
        yield Footer()

    def on_mount(self) -> None:
        self._load_recent_sessions()

    @work
    async def _load_recent_sessions(self) -> None:
        try:
            sessions = load_sessions()
            if sessions:
                lines = ["\n  [bold]Recent sessions:[/bold]"]
                for s in sessions[:5]:
                    icon = {"available": "🟢", "missing": "⚪"}.get(s.status_label, "⚫")
                    lines.append(f"  {icon} {s.repo_url}  [dim]{s.path}[/dim]")
                recent = self.query_one("#recent-sessions", Static)
                recent.update("\n".join(lines))
        except Exception:
            pass

    @on(Input.Submitted, "#repo-input")
    def on_repo_submitted(self, event: Input.Submitted) -> None:
        repo = event.value.strip()
        if repo:
            self._open_repo(repo)

    @on(Button.Pressed, "#btn-open")
    def on_open_button(self) -> None:
        repo = self.query_one("#repo-input", Input).value.strip()
        if repo:
            self._open_repo(repo)

    @on(Button.Pressed, "#btn-resume")
    def on_resume_button(self) -> None:
        self._show_session_picker()

    def _show_session_picker(self) -> None:
        try:
            sessions = load_sessions()
            if not sessions:
                self.query_one("#recent-sessions", Static).update(
                    "\n  [dim]No sessions found.[/dim]"
                )
                return
            self.push_screen(SessionPickerScreen(sessions), self._on_session_picked)
        except Exception as exc:
            self.query_one("#recent-sessions", Static).update(f"\n  [red]Error: {exc}[/red]")

    def _on_session_picked(self, session_id: str | None) -> None:
        if not session_id:
            return
        entry = get_session(session_id)
        if entry is None:
            self.query_one("#recent-sessions", Static).update("\n  [red]Session not found.[/red]")
            return
        work_dir = Path(entry.path)
        if not work_dir.is_dir():
            self.query_one("#recent-sessions", Static).update(
                f"\n  [red]Path no longer exists: {work_dir}[/red]"
            )
            return
        self._open_coding_screen(
            session_id,
            entry.repo_url,
            work_dir,
            canonical_run_ids=entry.canonical_run_ids,
        )

    @work
    async def _open_repo(self, repo: str) -> None:
        recent = self.query_one("#recent-sessions", Static)
        session_id = make_session_id(repo)

        try:
            if repo.lower().startswith("git://"):
                # Same verdict as the MCP git server (#404): name the policy,
                # don't fall through to "Not a directory" and leave the
                # operator guessing why a URL was treated as a path.
                recent.update(
                    "\n  [red]Blocked: git:// is unauthenticated transport — "
                    "use https:// or ssh:// (#404)[/red]"
                )
                return
            if _is_git_url(repo):
                # Same source policy as the MCP git tool (#404): one verdict,
                # every surface. Classification above only says "this is a
                # URL"; only https/ssh to an allowlisted host (or a verified
                # local path) may become candidate source the coding agent
                # will read and execute.
                try:
                    validate_clone_source(repo)
                except ClonePolicyError as exc:
                    recent.update(
                        f"\n  [red]Blocked: {exc.message}[/red]"
                        f"\n  [dim]{exc.suggested_action}[/dim]"
                    )
                    return
                recent.update(f"\n  [dim]Cloning {repo}…[/dim]")
                work_dir = _BUILDERS_CACHE_DIR / session_id
                work_dir.parent.mkdir(parents=True, exist_ok=True)
                # `git_clone` resolves an omitted digest to the vetted
                # remote's HEAD then proves the checkout matches it. Reusing
                # it here prevents this UI from becoming an unpinned raw-git
                # source path beside the MCP and RSI surfaces.
                result = await git_clone(repo, str(work_dir), timeout=120)
                if not result["success"]:
                    recent.update(
                        f"\n  [red]Clone failed: {str(result.get('stdout', ''))[:300]}[/red]"
                    )
                    return
            else:
                work_dir = Path(repo).expanduser().resolve()
                if not work_dir.is_dir():
                    recent.update(f"\n  [red]Not a directory: {work_dir}[/red]")
                    return

            record_session(session_id, work_dir, repo)
            self._open_coding_screen(session_id, repo, work_dir)
        except Exception as exc:
            recent.update(f"\n  [red]Failed to open: {exc}[/red]")

    def _open_coding_screen(
        self,
        session_id: str,
        repo: str,
        work_dir: Path,
        canonical_run_ids: list[str] | None = None,
    ) -> None:
        welcome = self.query_one(WelcomeScreen)
        welcome.remove()
        self.mount(CodingScreen(session_id, repo, work_dir, canonical_run_ids))
