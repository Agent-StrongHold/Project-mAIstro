"""Project model — a per-user workspace that scopes outcomes, DAGs, and
integration resources.

A `Project` is the smallest unit a user might work in: it carries the
profile prompt (what the AI should know about this work), the integration
resource bindings (which Jira projects, Airtable bases, repos belong to it),
and the per-project optimizer settings (eval cadence, budget cap, etc.).

Outcomes and durable runs are tagged with project_id so a thumbs-down on
DAG run in Project A never pollutes Project B's experience-context.

Capped at 10 projects per user by default (configurable via
MAISTRO_MAX_PROJECTS_PER_USER) — prevents accidental sprawl.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ProjectMemberRole(StrEnum):
    """Role of a user within a project."""

    OWNER = "owner"  # full control + can add/remove members
    EDITOR = "editor"  # can mutate DAGs + credentials + run pulses
    VIEWER = "viewer"  # read-only (sees runs, can submit thumbs)


class ProjectMember(BaseModel):
    """A user's membership in a project."""

    user_id: str
    role: ProjectMemberRole = ProjectMemberRole.OWNER
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class JiraResourceBinding(BaseModel):
    """One Jira project bound to this Maistro project."""

    project_key: str  # e.g. "PROJ"
    flavor: str = "server"  # "server" | "cloud"
    site_url: str = ""  # https://jira.example.com or https://acme.atlassian.net


class AirtableResourceBinding(BaseModel):
    """One Airtable base bound to this Maistro project.

    `table_descriptions` is the user-supplied "what does this table track?"
    text — injected into LLM prompts as project context so the AI knows what
    each table means.
    """

    base_id: str
    base_name: str = ""
    table_descriptions: dict[str, str] = Field(
        default_factory=dict,
        description="table_name → user-supplied description (one line)",
    )


class VcsKind(StrEnum):
    """Source-control system that materializes local work in a checkout.

    A checkout identifies local work and is independent of any remote
    collaboration service (ADR-121926-e83d): a Jujutsu checkout can push to a
    GitHub forge, and a Git checkout can exist with no forge at all.
    """

    GIT = "git"
    JUJUTSU = "jj"  # noqa: V107 - contract value; #3135's source operations consume jj checkouts


class CheckoutBinding(BaseModel):
    """Checkout role of a repo binding: which VCS materializes local work."""

    vcs: VcsKind


class ReviewKind(StrEnum):
    """Native review-object kind a forge hosts.

    GitHub-family forges call reviews pull requests; GitLab calls them merge
    requests. The distinction is provider metadata, not a user preference, so
    a review target must never be inferred from a repository string.
    """

    PULL_REQUEST = "pull_request"
    MERGE_REQUEST = "merge_request"


class ReviewTargetBinding(BaseModel):
    """Review target of a repo binding: where changes are reviewed.

    Belongs to the bound provider instance; a review target without a forge
    binding is a configuration error, not a local-work statement.
    """

    kind: ReviewKind


class TrackerKind(StrEnum):
    """Where the work items for a bound repository live."""

    FORGE_NATIVE = "forge_native"  # the provider instance's own issue tracker
    JIRA = "jira"  # a Project jira_bindings entry, by project_key


class TrackerBinding(BaseModel):
    """Issue-tracker target of a repo binding, independent of the forge.

    ``jira_project_key`` references :class:`Project.jira_bindings` entries and
    is required exactly when ``kind`` is ``jira``; a forge-native tracker is
    required to have a forge binding on the same repo binding.
    """

    kind: TrackerKind
    jira_project_key: str = ""


class ProviderInstanceBinding(BaseModel):
    """Provider-instance role of a repo binding: which forge holds the remote.

    ``provider_id`` names the forge family (credential-provider catalog ids:
    ``github``, ``github_enterprise``, ``gitlab``, ``gitlab_enterprise``,
    ``gitea``). ``base_url`` is the explicit instance origin — there is no
    ambient default, so a self-hosted instance without one cannot render links
    until it is explicitly bound. ``namespace`` is the (possibly nested)
    namespace path and ``repository_id`` the immutable remote repository
    identity used for correlation when the instance exposes one.
    """

    provider_id: str
    base_url: str = ""
    namespace: str = ""
    repository_id: str = ""

    @field_validator("provider_id")  # noqa: V105 - pydantic-dispatched validator
    @classmethod
    def _provider_id_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("provider_id must be a non-empty string")
        return value

    @field_validator("base_url")  # noqa: V105 - pydantic-dispatched validator
    @classmethod
    def _base_url_is_absolute_http_origin(cls, value: str) -> str:
        """Accept only an absolute http(s) origin; strip a trailing slash.

        An empty value stays legal — it means "instance bound, origin not yet
        explicitly supplied", which link resolution reports as a typed gap
        rather than substituting an ambient provider.
        """
        if not value:
            return value
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"base_url must be an absolute http(s) URL, got {value!r}")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError(f"base_url must be a bare origin (no query/fragment/auth): {value!r}")
        return value.rstrip("/")

    @field_validator("namespace")  # noqa: V105 - pydantic-dispatched validator
    @classmethod
    def _namespace_is_a_path(cls, value: str) -> str:
        if value and (value.startswith("/") or value.endswith("/")):
            raise ValueError(f"namespace must not have leading/trailing slashes: {value!r}")
        return value


class RepoResourceBinding(BaseModel):
    """One source-control repository bound to this Maistro project.

    The historical shape was a single ``host`` string naming the forge family.
    A repository string cannot express which VCS checks the work out, which
    provider instance holds the remote, where issues live and where reviews
    happen — so those roles are represented independently (issue #3134,
    ADR-121926-e83d):

    - ``checkout`` — the VCS that materializes local work (git or jj);
    - ``provider_instance`` — the forge (id + explicit origin + namespace
      + immutable repository id);
    - ``tracker`` — where issues live (the forge's native tracker or a Jira
      binding reference);
    - ``review`` — the native review target (pull request vs merge request).

    ``host`` remains the legacy hint. It is migrated only through the explicit
    mappings in :mod:`maistro.projects.source_bindings` — never rewritten in
    place, so historical identity survives rebinding. Any role left unset
    simply stays unresolved; resolution reports typed gaps instead of
    selecting an ambient provider.
    """

    host: str = (
        "github_enterprise"  # legacy hint: github_enterprise | gitlab_enterprise | github | gitlab
    )
    owner: str = ""
    name: str = ""
    description: str = ""  # what this repo is in this project's context
    checkout: CheckoutBinding | None = None
    provider_instance: ProviderInstanceBinding | None = None
    tracker: TrackerBinding | None = None
    review: ReviewTargetBinding | None = None

    @model_validator(mode="after")  # noqa: V105 - pydantic-dispatched validator
    def _roles_reference_existing_targets(self) -> RepoResourceBinding:
        """Roles may only reference targets that exist on this binding."""
        self._review_references_the_forge()
        self._tracker_references_a_bound_target()
        return self

    def _review_references_the_forge(self) -> None:
        """A review target reviews on the forge, so it requires the instance."""
        if self.review is not None and self.provider_instance is None:
            raise ValueError("review target requires a provider instance (it reviews on the forge)")

    def _tracker_references_a_bound_target(self) -> None:
        """A tracker references the forge's native tracker or a jira binding."""
        if self.tracker is None:
            return
        if self.tracker.kind is TrackerKind.FORGE_NATIVE and self.provider_instance is None:
            raise ValueError("forge_native tracker requires a provider instance binding")
        if self.tracker.kind is not TrackerKind.JIRA:
            return
        if self.tracker.jira_project_key.strip() == "":
            raise ValueError("jira tracker requires jira_project_key")
        if self.provider_instance is None and self.checkout is None:
            raise ValueError("jira tracker requires a checkout or provider instance binding")


class ProjectSettings(BaseModel):
    """Per-project tunables.

    Each project may set its own optimizer cadence / budget. Defaults are
    safe-conservative; the user dials them up as they trust the optimizer.
    """

    model_config = ConfigDict(extra="ignore")

    eval_judge_cadence_runs: int = Field(
        default=5,
        ge=1,
        le=100,
        description="External eval-judge fires every N DAG runs",
    )
    monthly_budget_usd: float = Field(
        default=100.0,
        ge=0.0,
        description="Project-level $ cap; intended to halt non-critical runs at 100%. "
        "NOT YET ENFORCED: no spend ledger consults it, so the cap does not "
        "bound anything today.",
    )
    edit_lock_days: int = Field(
        default=30,
        ge=1,
        le=365,
        description="How long user-edited params are locked from auto-mutation",
    )
    auto_apply_topology_changes: bool = Field(
        default=False,
        description="If True, optimizer applies topology mutations directly; "
        "if False, they go to the OptimizationInbox for approval.",
    )


class Project(BaseModel):
    """A user-owned (or team-shared) workspace.

    The `profile_markdown` is the most important field — it's injected as a
    prelude into every fleet LLM call's system prompt so the AI knows what
    this project is about. Set during the onboarding wizard.

    DOMAIN-NEUTRAL: PM Fleet is one *use case* riding on maistro; this
    record is shaped so a different use case (engineering RFC review,
    customer-support triage, marketing-campaign planning) plugs in by
    setting a different `use_case` value + composing different DAGs.
    The frontend reads `use_case` to pick which page set + nav label to
    render. No PM-specific fields live here.
    """

    model_config = ConfigDict(extra="ignore")

    id: str
    owner_user_id: str
    name: str
    summary: str = ""
    profile_markdown: str = Field(
        default="",
        description=(
            "One-paragraph project profile injected into every fleet agent's "
            "system prompt. Set during onboarding; user can edit any time."
        ),
    )
    use_case: str = Field(
        default="generic",
        description=(
            "Use-case tag that lets the frontend pick page set + nav labels. "
            "Examples: "
            "'pm_fleet' (current POC; program-management), "
            "'canvas_creative' (creative teams composing ad art via the "
            "maistro-canvas image-gen substrate — same DAG executor, "
            "different node kinds image.generate / image.composite / "
            "human.approve_draft for art-director review), "
            "'engineering_rfc' (code review / RFC drafting), "
            "'support_triage', 'marketing_campaign', 'generic'. "
            "The maistro substrate is identical across all of them; only "
            "the UI shell + default DAG templates + which node kinds are "
            "in the catalog differ per use case."
        ),
    )
    members: list[ProjectMember] = Field(default_factory=list)
    jira_bindings: list[JiraResourceBinding] = Field(default_factory=list)
    airtable_bindings: list[AirtableResourceBinding] = Field(default_factory=list)
    repo_bindings: list[RepoResourceBinding] = Field(default_factory=list)
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    # === Hyperagent-shaped meta-DAG (each project IS one) ================
    # A project's central artifact is a single hyperagent-shaped DAG. Its
    # nodes can be atomic kinds (jira.poll, llm.summarize, …), composite
    # sub-DAGs (registered as callable agents under agent_dag_ids), or
    # invocations of project-enabled skills. The meta-DAG itself is just
    # another DAG row in stores.dags — `meta_dag_id` is the pointer.
    meta_dag_id: str | None = Field(
        default=None,
        description=(
            "ID of the project's top-level hyperagent meta-DAG. When the user "
            "clicks 'Run' on the project, this DAG executes. None until the "
            "onboarding wizard finishes."
        ),
    )
    agent_dag_ids: list[str] = Field(
        default_factory=list,
        description=(
            "DAG IDs that the meta-DAG may invoke as sub-agents. Each is a "
            "saved DAG registered under dag:<id> in the agent catalog. "
            "Per-project so use cases don't see each other's agents."
        ),
    )
    enabled_skills: list[str] = Field(
        default_factory=list,
        description=(
            "Skill IDs (from maistro.skills.registry) available inside this "
            "project's DAGs. Per-project allowlist — a PM project might "
            "enable 'jira_search', 'web_research'; an art project enables "
            "'image_describe', 'color_palette_pick'. NOT YET ENFORCED: "
            "Project never reaches the graph executor, so nothing consults "
            "this list and every registered skill is reachable. Do not treat "
            "it as a security boundary until skill dispatch reads it."
        ),
    )
    enabled_mcp_servers: list[str] = Field(
        default_factory=list,
        description=(
            "MCP server IDs this project's DAGs may invoke (from the "
            "platform MCP catalog: 'mcp-atlassian-server', "
            "'mcp-atlassian-rovo', 'mcp-filesystem-local', etc.). Intended "
            "semantics: empty list = no outbound MCP calls allowed, explicit "
            "allowlist required. NOT YET ENFORCED: nothing reads this field, "
            "so the default empty list currently denies nothing. Do not treat "
            "it as a security boundary until MCP dispatch reads it."
        ),
    )
    dashboard_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Dashboard IDs registered for this project. Each dashboard is the "
            "accumulator that `dashboard.append_section` nodes write into "
            "(per-meta-DAG). The UI lifts these to render the project's "
            "rendered output panels (Daily Report being PM's first one; "
            "Asset Board being canvas_creative's; RFC Verdicts being "
            "engineering_rfc's, etc.)."
        ),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def has_member(self, user_id: str) -> bool:
        return any(m.user_id == user_id for m in self.members) or self.owner_user_id == user_id

    def role_of(self, user_id: str) -> ProjectMemberRole | None:
        """Effective role for a given user in this project. Owner > member role."""
        if self.owner_user_id == user_id:
            return ProjectMemberRole.OWNER
        for m in self.members:
            if m.user_id == user_id:
                return m.role
        return None

    def can_mutate(self, user_id: str) -> bool:
        """Owner or editor can mutate. Viewer cannot."""
        role = self.role_of(user_id)
        return role in (ProjectMemberRole.OWNER, ProjectMemberRole.EDITOR)


class ProjectQuotaExceeded(Exception):
    """Raised when a user tries to create a project past their cap."""


class ProjectNotFound(KeyError):
    """Raised when a project_id doesn't exist."""


class ProjectAccessDenied(PermissionError):
    """Raised when a user tries to access a project they don't belong to."""
