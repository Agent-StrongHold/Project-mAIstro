"""First-party composition modules: the shared renderer's identity authority (#2554).

The composition runtime (#2554) hosts *widget instances* — presentation
instances bound to canonical resources. Every instance names a **module** and
a **version** (`module@version`), a **representation** the module supports,
and a **configuration** validated against that version's typed schema. This
module is where those names resolve. It exists so that:

- the renderer can host two instances of the same module bound to two
  different resources, each with its own config, without either instance
  knowing how the other is bound;
- an unknown module, an unknown version, or a representation a version does
  not support **fails closed** (`ModuleUnavailable`) — the caller renders an
  honest "not available" state instead of guessing at a substitute;
- configuration is **declarative and typed or refused**: every field is a
  typed Pydantic field with `extra="forbid"`, so a payload carrying a URL,
  endpoint, method, header or script key has nowhere to land. There is no
  dispatch here and no consumer of config values that could reach the
  network — the values shape how canonical data is *displayed*, never where
  it comes from.

Scope boundary (#2552): this is the composition runtime's module *identity*
table — the minimum the shared renderer needs to host instances. It is not a
capability registry: no actions, no governed operations, no discovery, and
nothing a model could aim at an endpoint. #2552 owns the registry that
resolves named governed actions against canonical capability refs.

Reconciliation with #2551/#2552/#2553 (all open at the time of this slice):
this table declares only what the renderer itself hosts. First-party modules
map onto the projection sections `services.home_projections` already reads,
so the runtime gains module identity without a second data authority, a
second registry, or a second store.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: What a composition host may ask a module to render. M3 ships the compact
#: miniature alongside contextual expanded and inspector modes (#2555). Any
#: representation not declared here (such as dialog or editor) still fails
#: closed instead of silently degrading to compact.
REPRESENTATIONS: tuple[str, ...] = ("compact", "expanded", "inspector")

DEFAULT_REPRESENTATION = "compact"


class ModuleUnavailable(LookupError):
    """The named module, version or representation is not hosted by this build."""


class ConfigInvalid(ValueError):
    """The configuration payload is not valid for the module's typed schema."""


class _ModuleConfig(BaseModel):
    """Base for every module config: closed, typed, display-shaped only."""

    model_config = ConfigDict(extra="forbid")


class GoalsListConfig(_ModuleConfig):
    limit: int = Field(default=6, ge=1, le=20)
    only_active: bool = False


class GoalCardConfig(_ModuleConfig):
    show_runs: bool = True


class BacklogListConfig(_ModuleConfig):
    limit: int = Field(default=6, ge=1, le=20)
    only_blocked: bool = False


class BacklogCardConfig(_ModuleConfig):
    show_dependencies: bool = False


class RunListConfig(_ModuleConfig):
    limit: int = Field(default=6, ge=1, le=20)
    only_failed: bool = False


class RunCardConfig(_ModuleConfig):
    """A run card has no display options yet; the closed schema still refuses
    every key it does not declare."""


class ChatSessionsConfig(_ModuleConfig):
    limit: int = Field(default=6, ge=1, le=20)


class DesignSurfaceConfig(_ModuleConfig):
    show_preview: bool = False


class AttentionInboxConfig(_ModuleConfig):
    limit: int = Field(default=6, ge=1, le=20)


class NoteConfig(_ModuleConfig):
    text: str = Field(default="", max_length=2000)


class GitHubIssuesConfig(_ModuleConfig):
    limit: int = Field(default=10, ge=1, le=50)
    state: Literal["open", "closed", "all"] = "open"
    selected_issue: int | None = Field(default=None, ge=1)


class GitHubChangeInspectorConfig(_ModuleConfig):
    issue_number: int | None = Field(default=None, ge=1)
    pr_number: int | None = Field(default=None, ge=1)
    tab: Literal["files", "diff", "why"] = "files"
    show_heuristic_links: bool = True


class GitHubChecksConfig(_ModuleConfig):
    pr_number: int | None = Field(default=None, ge=1)
    only_failing: bool = False


class ModuleSpec(BaseModel):
    """One hosted module version. Frozen by being a closed Pydantic model.

    `kind` is the projection section the module's miniatures read — one
    module, one kind, so the renderer routes data through the same canonical
    sections every other surface uses. `resource_types` is the closed set of
    canonical resource types an instance may bind; empty means the module
    references no canonical resource (note), and a bind outside the set is
    refused rather than reinterpreted.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str
    version: str
    title: str
    kind: str
    resource_types: frozenset[str] = frozenset()
    representations: tuple[str, ...] = REPRESENTATIONS
    config_model: Any = None

    @property
    def bindable(self) -> bool:
        return bool(self.resource_types)


#: The hosted table. `VERSION` is the build's module generation: every
#: first-party module is versioned together so a stored instance naming an
#: older generation fails closed and renders honestly until it is re-saved.
VERSION = "1.0.0"

_MODULES: dict[str, ModuleSpec] = {
    spec.module_id: spec
    for spec in (
        ModuleSpec(
            module_id="goal-list",
            version=VERSION,
            title="Goals",
            kind="goals",
            resource_types=frozenset({"goal"}),
            config_model=GoalsListConfig,
        ),
        ModuleSpec(
            module_id="goal-card",
            version=VERSION,
            title="Goal",
            kind="goals",
            resource_types=frozenset({"goal"}),
            config_model=GoalCardConfig,
        ),
        ModuleSpec(
            module_id="backlog-list",
            version=VERSION,
            title="Backlog",
            kind="backlog",
            resource_types=frozenset({"backlog_item"}),
            config_model=BacklogListConfig,
        ),
        ModuleSpec(
            module_id="backlog-card",
            version=VERSION,
            title="Backlog item",
            kind="backlog",
            resource_types=frozenset({"backlog_item"}),
            config_model=BacklogCardConfig,
        ),
        ModuleSpec(
            module_id="run-list",
            version=VERSION,
            title="Runs",
            kind="runs",
            resource_types=frozenset({"run"}),
            config_model=RunListConfig,
        ),
        ModuleSpec(
            module_id="run-card",
            version=VERSION,
            title="Run",
            kind="runs",
            resource_types=frozenset({"run"}),
            config_model=RunCardConfig,
        ),
        ModuleSpec(
            module_id="chat-sessions",
            version=VERSION,
            title="Chat",
            kind="chat",
            resource_types=frozenset({"chat_session"}),
            config_model=ChatSessionsConfig,
        ),
        ModuleSpec(
            module_id="design-surface",
            version=VERSION,
            title="Design",
            kind="design",
            resource_types=frozenset({"design_surface"}),
            config_model=DesignSurfaceConfig,
        ),
        ModuleSpec(
            module_id="attention-inbox",
            version=VERSION,
            title="Attention",
            kind="attention",
            resource_types=frozenset({"attention_item"}),
            config_model=AttentionInboxConfig,
        ),
        ModuleSpec(
            module_id="note",
            version=VERSION,
            title="Note",
            kind="note",
            resource_types=frozenset(),
            config_model=NoteConfig,
        ),
        ModuleSpec(
            module_id="github-issues",
            version=VERSION,
            title="GitHub Issues",
            kind="github",
            resource_types=frozenset({"github_repo"}),
            config_model=GitHubIssuesConfig,
        ),
        ModuleSpec(
            module_id="github-change-inspector",
            version=VERSION,
            title="Change Inspector",
            kind="github",
            resource_types=frozenset({"github_repo", "github_issue", "github_pr"}),
            config_model=GitHubChangeInspectorConfig,
        ),
        ModuleSpec(
            module_id="github-checks",
            version=VERSION,
            title="GitHub Checks",
            kind="github",
            resource_types=frozenset({"github_repo", "github_pr"}),
            config_model=GitHubChecksConfig,
        ),
    )
}

#: The module a region without explicit module identity resolves to, by its
#: projection kind. This is the generalization seam: a legacy kind-only
#: payload (or a legacy stored record) keeps rendering — resolved lazily to
#: these modules on the next write — while new instances can name any hosted
#: module.
DEFAULT_MODULE_BY_KIND: dict[str, str] = {
    "goals": "goal-list",
    "backlog": "backlog-list",
    "runs": "run-list",
    "chat": "chat-sessions",
    "design": "design-surface",
    "attention": "attention-inbox",
    "note": "note",
    "github": "github-issues",
}


def resolve(module_id: str, *, version: str | None = None) -> ModuleSpec:
    """Resolve `module_id[@version]`, or fail closed.

    An unknown module and a known module at an unknown version are the same
    failure: this build does not host them, and guessing would render a
    different widget than the one the composition asked for.
    """
    spec = _MODULES.get(module_id)
    if spec is None:
        raise ModuleUnavailable(f"module {module_id!r} is not hosted by this build")
    if version is not None and version != spec.version:
        raise ModuleUnavailable(
            f"module {module_id!r} is hosted at {spec.version}, not {version!r}"
        )
    return spec


def resolve_representation(spec: ModuleSpec, representation: str | None) -> str:
    """The representation an instance will render, checked against the spec.

    `None` means "the module's default" and resolves to compact; anything the
    spec does not list is refused (fail closed — a future build's expanded
    instance must not silently render as compact).
    """
    chosen = representation or DEFAULT_REPRESENTATION
    if chosen not in spec.representations:
        raise ModuleUnavailable(
            f"module {spec.module_id!r}@{spec.version} does not support representation {chosen!r}"
        )
    return chosen


def validate_config(spec: ModuleSpec, config: dict[str, Any] | None) -> dict[str, Any]:
    """Validate a config payload against the module's typed schema.

    Returns the normalized config (defaults filled in). Raises
    `ConfigInvalid` for unknown keys, wrong types, or out-of-range values —
    including any key that smells like dispatch (url/endpoint/method/...),
    which closed schemas refuse by not declaring it.
    """
    payload = config or {}
    if not isinstance(payload, dict):
        raise ConfigInvalid("widget config must be an object")
    model = spec.config_model
    if model is None:
        if payload:
            raise ConfigInvalid(f"module {spec.module_id!r} takes no configuration")
        return {}
    try:
        validated = model.model_validate(payload)
    except Exception as exc:
        raise ConfigInvalid(f"invalid config for module {spec.module_id!r}: {exc}") from exc
    return dict(validated.model_dump())


def validate_binding(spec: ModuleSpec, resource_type: str | None, resource_id: str | None) -> None:
    """Check a canonical resource binding against what the module may bind.

    A module that binds nothing must not carry a binding; a binding must name
    a resource type in the module's closed set. The *identity* is still never
    resolved here — only its shape against the module's contract.
    """
    if resource_type in (None, "none") and resource_id is None:
        return
    if resource_type in (None, "none") or resource_id is None:
        raise ConfigInvalid(
            f"module {spec.module_id!r} binds resource_type and resource_id together"
        )
    if resource_type not in spec.resource_types:
        raise ConfigInvalid(
            f"module {spec.module_id!r} cannot bind resource_type {resource_type!r}"
        )


def default_module_for_kind(kind: str) -> ModuleSpec:
    """The first-party module a legacy kind-only region resolves to."""
    module_id = DEFAULT_MODULE_BY_KIND.get(kind)
    if module_id is None:
        raise ModuleUnavailable(f"no hosted module projects kind {kind!r}")
    return resolve(module_id)


def list_modules() -> list[dict[str, Any]]:
    """The hosted catalog, for the renderer's discovery read.

    Names identity and supported representations only — never dispatch
    targets, never actions (#2552 owns those against canonical refs).
    """
    out: list[dict[str, Any]] = []
    for spec in sorted(_MODULES.values(), key=lambda s: (s.kind, s.module_id)):
        out.append(
            {
                "module_id": spec.module_id,
                "version": spec.version,
                "title": spec.title,
                "kind": spec.kind,
                "resource_types": sorted(spec.resource_types),
                "representations": list(spec.representations),
                "config_schema": spec.config_model.model_json_schema()
                if spec.config_model is not None
                else {"type": "object", "properties": {}, "additionalProperties": False},
            }
        )
    return out
