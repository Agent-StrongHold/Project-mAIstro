"""Independent checkout / forge / tracker resolution for Project repo bindings.

Implements the Project-side half of issue #3134 ([M3 PI-5], ADR-121926-e83d
"Independent checkout forge and tracker bindings"): the Project owns logical
aliases and resource identity, and prompts receive verified URLs resolved from
the bound provider instance — never from a hardcoded provider.

Three rules shape every API here:

1. **Explicit mappings only.** The legacy ``RepoResourceBinding.host`` hint is
   migrated exclusively through :data:`LEGACY_HOST_HINTS`. An unmapped hint is
   a typed gap (:class:`RepoLinkGapReason.HOST_HINT_UNMAPPED`), never a guess;
   a self-hosted hint resolves its roles but still requires an explicit
   instance origin.
2. **No ambient provider.** Link resolution needs an explicitly bound provider
   instance. A binding without one (or a slug matching two different
   instances) yields a typed :class:`RepoLinkUnresolved` — never a substituted
   ``github.com``.
3. **Historical links are immutable.** Migration is pure and in-memory: it
   never rewrites the persisted ``host`` string and never grants access or
   touches authorization — :mod:`maistro.projects.authorization` remains the
   only authorization owner.

Builders consume this through :class:`ProjectRepoLinkSource`, which maps a
``namespace/name`` slug to one binding. The Git clone-host policy
(``MAISTRO_GIT_CLONE_HOSTS`` in :mod:`maistro.tools.git.server`) is untouched:
these links are rendered for prompts, not used as clone candidates.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from maistro.projects.types import (
    Project,
    ProviderInstanceBinding,
    RepoResourceBinding,
    ReviewKind,
    ReviewTargetBinding,
    TrackerBinding,
    TrackerKind,
    VcsKind,
)

__all__ = [
    "FORGE_PROVIDER_SPECS",
    "LEGACY_HOST_HINTS",
    "ForgeProviderSpec",
    "LegacyHostHint",
    "LegacyHostNotMapped",
    "ProjectRepoLinkSource",
    "RepoLinkGapReason",
    "RepoLinkUnresolved",
    "ResolvedRepoLinks",
    "migrate_legacy_host_binding",
    "resolve_repo_links",
]


# ── Legacy host hints ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class LegacyHostHint:
    """The explicit meaning of one legacy ``RepoResourceBinding.host`` string.

    ``saas_base_url`` is set only for the hosted service that IS the provider
    (``github`` is github.com). Self-hosted families (``*_enterprise``, gitea)
    have no resolvable origin — their instance URL must be explicitly bound
    later, which is why migration never fills one in.
    """

    provider_id: str
    saas_base_url: str
    vcs: VcsKind
    review_kind: ReviewKind


LEGACY_HOST_HINTS: Mapping[str, LegacyHostHint] = {
    "github": LegacyHostHint(
        provider_id="github",
        saas_base_url="https://github.com",
        vcs=VcsKind.GIT,
        review_kind=ReviewKind.PULL_REQUEST,
    ),
    "github_enterprise": LegacyHostHint(
        provider_id="github_enterprise",
        saas_base_url="",
        vcs=VcsKind.GIT,
        review_kind=ReviewKind.PULL_REQUEST,
    ),
    "gitlab": LegacyHostHint(
        provider_id="gitlab",
        saas_base_url="https://gitlab.com",
        vcs=VcsKind.GIT,
        review_kind=ReviewKind.MERGE_REQUEST,
    ),
    "gitlab_enterprise": LegacyHostHint(
        provider_id="gitlab_enterprise",
        saas_base_url="",
        vcs=VcsKind.GIT,
        review_kind=ReviewKind.MERGE_REQUEST,
    ),
}


class LegacyHostNotMapped(ValueError):
    """A legacy host hint has no explicit mapping.

    Raised instead of guessing: a host string outside
    :data:`LEGACY_HOST_HINTS` cannot resolve roles without inventing provider
    facts, and the binding stays exactly as persisted. The offending hint is
    carried verbatim in the message.
    """

    def __init__(self, host: str) -> None:
        super().__init__(
            f"legacy host hint {host!r} has no explicit mapping "
            f"(known: {', '.join(sorted(LEGACY_HOST_HINTS))})"
        )


def migrate_legacy_host_binding(binding: RepoResourceBinding) -> RepoResourceBinding:
    """Resolve a binding's legacy ``host`` hint through the explicit mappings.

    Pure and idempotent: returns a new binding, never mutates the input, never
    rewrites ``host`` (historical identity survives rebinding), and only fills
    roles that are still unset — an explicitly bound role always wins over the
    hint. Roles the hint cannot determine (the instance origin of a
    self-hosted family, the repository id) stay unset, so resolution later
    reports the honest gap.

    Raises:
        LegacyHostNotMapped: the host hint has no entry in
            :data:`LEGACY_HOST_HINTS`.
    """
    hint = LEGACY_HOST_HINTS.get(binding.host)
    if hint is None:
        raise LegacyHostNotMapped(binding.host)

    updates: dict[str, object] = {}
    if binding.checkout is None:
        updates["checkout"] = {"vcs": hint.vcs.value}
    if binding.provider_instance is None:
        updates["provider_instance"] = {
            "provider_id": hint.provider_id,
            "base_url": hint.saas_base_url,
            "namespace": binding.owner,
            "repository_id": "",
        }
    if binding.tracker is None:
        updates["tracker"] = {"kind": TrackerKind.FORGE_NATIVE.value, "jira_project_key": ""}
    if binding.review is None:
        updates["review"] = {"kind": hint.review_kind.value}

    if not updates:
        return binding
    return RepoResourceBinding.model_validate({**binding.model_dump(), **updates})


# ── Provider metadata ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ForgeProviderSpec:
    """Provider metadata: how one forge family renders canonical URLs.

    ``issue_suffix`` / ``review_suffixes`` are path suffixes relative to the
    repository URL (``{origin}/{namespace}/{name}``). Keeping the shapes here
    — keyed by provider id, not hardcoded at call sites — is what lets the
    Builders prompts render links for GitHub, GitLab and Gitea alike.
    """

    provider_id: str
    issue_suffix: str
    review_suffixes: Mapping[ReviewKind, str]

    def repository_url(self, base_url: str, namespace: str, name: str) -> str:
        """The canonical repository URL on this provider instance."""
        return f"{base_url}/{namespace}/{name}"


_FORGE_PROVIDER_SPECS_BY_FAMILY: tuple[ForgeProviderSpec, ...] = (
    ForgeProviderSpec(
        provider_id="github",
        issue_suffix="issues/{number}",
        review_suffixes={ReviewKind.PULL_REQUEST: "pull/{number}"},
    ),
    ForgeProviderSpec(
        provider_id="gitlab",
        issue_suffix="-/issues/{number}",
        review_suffixes={ReviewKind.MERGE_REQUEST: "-/merge_requests/{number}"},
    ),
    ForgeProviderSpec(
        provider_id="gitea",
        issue_suffix="issues/{number}",
        review_suffixes={ReviewKind.PULL_REQUEST: "pulls/{number}"},
    ),
)

#: Provider metadata keyed by credential-provider catalog id. Families share a
#: spec: the enterprise ids differ only in their (explicitly bound) origin.
FORGE_PROVIDER_SPECS: Mapping[str, ForgeProviderSpec] = {
    "github": _FORGE_PROVIDER_SPECS_BY_FAMILY[0],
    "github_enterprise": _FORGE_PROVIDER_SPECS_BY_FAMILY[0],
    "gitlab": _FORGE_PROVIDER_SPECS_BY_FAMILY[1],
    "gitlab_enterprise": _FORGE_PROVIDER_SPECS_BY_FAMILY[1],
    "gitea": _FORGE_PROVIDER_SPECS_BY_FAMILY[2],
}


# ── Typed gaps ───────────────────────────────────────────────────────────────


class RepoLinkGapReason(StrEnum):
    """Why a link could not be resolved from a bound resource.

    Every reason is an explicit unsupported result, per ADR-121926-e83d —
    none of them ever falls back to a default provider.
    """

    UNBOUND_REPO = "unbound_repo"
    LOCAL_ONLY = "local_only"
    INSTANCE_URL_REQUIRED = "instance_url_required"
    UNKNOWN_PROVIDER = "unknown_provider"
    MISSING_NAMESPACE = "missing_namespace"
    MISSING_REPOSITORY_NAME = "missing_repository_name"
    HOST_HINT_UNMAPPED = "host_hint_unmapped"
    AMBIGUOUS_BINDING = "ambiguous_binding"
    TRACKER_NOT_BOUND = "tracker_not_bound"
    JIRA_PROJECT_NOT_BOUND = "jira_project_not_bound"
    AMBIGUOUS_TRACKER = "ambiguous_tracker"
    JIRA_SITE_MISSING = "jira_site_missing"
    REVIEW_NOT_CONFIGURED = "review_not_configured"
    REVIEW_KIND_UNSUPPORTED = "review_kind_unsupported"


class RepoLinkUnresolved(Exception):
    """A typed unsupported result for one unresolvable link.

    Carries the machine-readable :class:`RepoLinkGapReason` plus a
    human-readable detail. ``marker()`` renders the honest prompt-safe text
    Builders uses in place of a URL.
    """

    def __init__(self, reason: RepoLinkGapReason, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"repository link unavailable: {reason.value} ({detail})")

    def marker(self) -> str:
        """Prompt-safe text rendered where a resolved URL would have gone."""
        return f"(link unavailable: {self.reason.value}; {self.detail})"


# ── Resolution ───────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ResolvedRepoLinks:
    """Provider-resolved links for one repo binding — a deterministic snapshot.

    ``repository_url`` is always present (resolution fails closed with a typed
    gap otherwise). ``issue_url``/``review_url`` render on demand and raise
    :class:`RepoLinkUnresolved` when their target role is unbound, so a
    captured snapshot never silently changes meaning after a rebind: the
    values it renders derive solely from the binding it was resolved from.
    ``repository_id`` carries the immutable remote identity the instance
    exposes, for correlation with effect records (#3135/#3136 consumers).
    """

    provider_instance: ProviderInstanceBinding
    spec: ForgeProviderSpec
    repository_url: str
    repository_id: str
    repository_name: str
    tracker: TrackerBinding | None
    review: ReviewTargetBinding | None
    jira_site_url: str = ""
    jira_project_key: str = ""
    tracker_gap: RepoLinkUnresolved | None = None

    def issue_url(self, number: int) -> str:
        """The tracker link for work item ``number``.

        Raises:
            RepoLinkUnresolved: ``TRACKER_NOT_BOUND`` when the binding binds
                no tracker.
        """
        if self.tracker is None:
            raise RepoLinkUnresolved(
                RepoLinkGapReason.TRACKER_NOT_BOUND,
                f"repository '{self.provider_instance.namespace}/{self.repository_name}' binds no tracker",
            )
        if self.tracker.kind is TrackerKind.JIRA:
            if self.tracker_gap is not None:
                raise self.tracker_gap
            return f"{self.jira_site_url}/browse/{self.jira_project_key}-{number}"
        return f"{self.repository_url}/{self.spec.issue_suffix.format(number=number)}"

    def review_url(self, number: int) -> str:  # noqa: V105 - contract surface; #3136's forge adapters consume it
        """The review link for review ``number`` on the bound forge.

        Raises:
            RepoLinkUnresolved: ``REVIEW_NOT_CONFIGURED`` when the binding has
                no review target, or ``REVIEW_KIND_UNSUPPORTED`` when the
                configured review kind is not one this provider hosts.
        """
        if self.review is None:
            raise RepoLinkUnresolved(
                RepoLinkGapReason.REVIEW_NOT_CONFIGURED,
                f"repository '{self.provider_instance.namespace}/{self.repository_name}' has no review target",
            )
        suffix = self.spec.review_suffixes.get(self.review.kind)
        if suffix is None:
            raise RepoLinkUnresolved(
                RepoLinkGapReason.REVIEW_KIND_UNSUPPORTED,
                f"provider '{self.spec.provider_id}' does not host "
                f"{self.review.kind.value} objects",
            )
        return f"{self.repository_url}/{suffix.format(number=number)}"


def _no_forge_gap(binding: RepoResourceBinding) -> RepoLinkUnresolved:
    """The typed gap for a binding that names no provider instance.

    An explicit checkout is deliberate local work (:attr:`RepoLinkGapReason.LOCAL_ONLY`);
    a leftover legacy hint is a typed failure, never a guess
    (:attr:`RepoLinkGapReason.HOST_HINT_UNMAPPED`); anything else is simply
    unbound local work.
    """
    if binding.checkout is not None:
        return RepoLinkUnresolved(
            RepoLinkGapReason.LOCAL_ONLY,
            f"repository '{binding.owner}/{binding.name}' is bound for local "
            f"{binding.checkout.vcs.value} work only",
        )
    if binding.host.strip():
        return RepoLinkUnresolved(
            RepoLinkGapReason.HOST_HINT_UNMAPPED,
            f"legacy host hint '{binding.host}' has no explicit mapping",
        )
    return RepoLinkUnresolved(
        RepoLinkGapReason.LOCAL_ONLY,
        f"repository '{binding.owner}/{binding.name}' binds no provider instance",
    )


def _tracker_snapshot(
    project: Project, binding: RepoResourceBinding
) -> tuple[str, str, RepoLinkUnresolved | None]:
    """Resolve the Jira tracker reference, deferring failures to ``issue_url``.

    Returns ``(site_url, project_key, gap)``: a failed reference yields empty
    strings plus the gap that ``ResolvedRepoLinks.issue_url`` will raise, so
    the valid repository URL survives a broken tracker reference (#3134
    review fix).
    """
    try:
        site_url, project_key = _resolve_jira_tracker(project, binding)
    except RepoLinkUnresolved as exc:
        return "", "", exc
    return site_url, project_key, None


def _effective_binding(binding: RepoResourceBinding) -> RepoResourceBinding:
    """The binding link resolution sees: legacy hints migrate in memory.

    A mapped host hint migrates through the explicit mappings — never
    persisted, so the stored row (and its historical ``host`` identity) is
    untouched. Anything else resolves as bound. An explicit checkout is a
    deliberate local-only statement, so it suppresses migration regardless
    of the historical host hint.
    """
    if binding.checkout is not None:
        return binding
    if binding.provider_instance is None and binding.host in LEGACY_HOST_HINTS:
        return migrate_legacy_host_binding(binding)
    return binding


def resolve_repo_links(project: Project, binding: RepoResourceBinding) -> ResolvedRepoLinks:
    """Resolve one repo binding's links from provider metadata.

    Legacy host hints are migrated through the explicit mappings first (in
    memory, never persisted), then every link is derived from the bound
    provider instance. Jira trackers resolve against ``project.jira_bindings``
    — the Project owns logical aliases, per ADR-121926-e83d.

    Raises:
        RepoLinkUnresolved: with the reason the links cannot render — no
            forge (local-only work), an unmapped legacy hint, an unknown
            provider, or a missing instance origin/namespace/name. Tracker
            resolution failures are deferred to ``issue_url`` so the valid
            repository URL survives a broken Jira reference. No reason ever
            substitutes a default provider.
    """
    binding = _effective_binding(binding)
    instance = binding.provider_instance
    if instance is None:
        raise _no_forge_gap(binding)

    spec = FORGE_PROVIDER_SPECS.get(instance.provider_id)
    if spec is None:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.UNKNOWN_PROVIDER,
            f"provider '{instance.provider_id}' has no forge metadata",
        )
    if not instance.base_url:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.INSTANCE_URL_REQUIRED,
            f"provider instance '{instance.provider_id}' has no explicitly bound origin",
        )
    namespace = instance.namespace or binding.owner
    if not namespace:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.MISSING_NAMESPACE,
            f"binding for '{instance.provider_id}' names no namespace",
        )
    if not binding.name:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.MISSING_REPOSITORY_NAME,
            f"binding for '{instance.provider_id}' names no repository",
        )

    repository_url = spec.repository_url(instance.base_url, namespace, binding.name)
    jira_site_url, jira_project_key, tracker_gap = _tracker_snapshot(project, binding)

    return ResolvedRepoLinks(
        # The snapshot normalizes the forge to what resolution actually used:
        # a namespace falling back to the legacy owner field is reflected here,
        # so gap details name the same repository the URLs do.
        provider_instance=instance.model_copy(update={"namespace": namespace}),
        spec=spec,
        repository_url=repository_url,
        repository_id=instance.repository_id,
        repository_name=binding.name,
        tracker=None if binding.tracker is None else binding.tracker.model_copy(),
        review=None if binding.review is None else binding.review.model_copy(),
        jira_site_url=jira_site_url,
        jira_project_key=jira_project_key,
        tracker_gap=tracker_gap,
    )


def _resolve_jira_tracker(project: Project, binding: RepoResourceBinding) -> tuple[str, str]:
    """Resolve a jira tracker reference against the Project's jira bindings.

    Returns the (site_url, project_key) pair, or ("", "") when the binding
    tracks issues natively on the forge or binds no tracker at all.

    Raises:
        RepoLinkUnresolved: the referenced key matches no
            ``project.jira_bindings`` entry, matches entries on different
            sites, or the matched entry carries no site URL.
    """
    tracker = binding.tracker
    if tracker is None or tracker.kind is not TrackerKind.JIRA:
        return "", ""
    key = tracker.jira_project_key
    matches = [jb for jb in project.jira_bindings if jb.project_key == key]
    if not matches:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.JIRA_PROJECT_NOT_BOUND,
            f"tracker key '{key}' matches no jira binding on project '{project.id}'",
        )
    sites = {(jb.site_url.strip(), jb.flavor) for jb in matches}
    if len(sites) > 1:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.AMBIGUOUS_TRACKER,
            f"tracker key '{key}' matches jira bindings on {len(sites)} different sites",
        )
    site_url = matches[0].site_url.strip().rstrip("/")
    if not site_url:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.JIRA_SITE_MISSING,
            f"jira binding '{key}' on project '{project.id}' has no site_url",
        )
    return site_url, key


# ── Builders seam ────────────────────────────────────────────────────────────


def _binding_namespace(binding: RepoResourceBinding) -> str:
    """The namespace a binding identifies its repository under.

    The explicit forge namespace wins; the legacy ``owner`` field remains the
    namespace source for bindings that predate the forge role.
    """
    if binding.provider_instance is not None and binding.provider_instance.namespace:
        return binding.provider_instance.namespace
    return binding.owner


def _slug_parts(repo: str) -> tuple[str, str, str]:
    """Split a ``namespace/name`` repo slug into ``(slug, namespace, name)``.

    Raises:
        RepoLinkUnresolved: ``UNBOUND_REPO`` when the string is not a
            ``namespace/name`` slug.
    """
    slug = repo.strip()
    namespace, sep, name = slug.rpartition("/")
    if not sep or not namespace or not name:
        raise RepoLinkUnresolved(
            RepoLinkGapReason.UNBOUND_REPO,
            f"repository {repo!r} is not a namespace/name slug",
        )
    return slug, namespace, name


def _binding_identity(binding: RepoResourceBinding) -> tuple[str, str, str, str]:
    """The provider identity a binding names.

    ``(provider_id, base_url, repository_id)`` from the explicit instance, or
    the legacy ``host`` hint verbatim when the binding predates the forge
    role — the two shapes never collide because the hint sits in the slot the
    instance id would occupy.
    """
    instance = binding.provider_instance
    if instance is None:
        return ("", "", "", binding.host)
    return (instance.provider_id, instance.base_url, instance.repository_id, "")


def _different_instance_gap(slug: str, matches: list[RepoResourceBinding]) -> RepoLinkUnresolved:
    """Build the ``AMBIGUOUS_BINDING`` gap for matches on different instances."""
    identities = sorted({_binding_identity(m) for m in matches})
    detail = "; ".join(
        f"{provider or '(no instance)'}@{base or host or '(unbound origin)'}"
        f"{f' [id {repo_id}]' if repo_id else ''}"
        for provider, base, repo_id, host in identities
    )
    return RepoLinkUnresolved(
        RepoLinkGapReason.AMBIGUOUS_BINDING,
        f"repository '{slug}' matches {len(matches)} bindings on "
        f"different provider instances: {detail}",
    )


def _tracker_roles_gap(slug: str, matches: list[RepoResourceBinding]) -> RepoLinkUnresolved | None:
    """The ``AMBIGUOUS_BINDING`` gap when same-instance rows disagree on tracker.

    Rows bound to the same instance are redundant — unless they configure
    different tracker roles, where picking the first row silently flips the
    issue URL between a forge tracker and a Jira work item. ``None`` when the
    rows agree.
    """
    trackers = {
        (t.kind.value if t else "", t.jira_project_key if t else "")
        for t in (_effective_binding(m).tracker for m in matches)
    }
    if len(trackers) <= 1:
        return None
    detail = "; ".join(
        (kind or "(none)") + (f"[key {key}]" if key else "") for kind, key in sorted(trackers)
    )
    return RepoLinkUnresolved(
        RepoLinkGapReason.AMBIGUOUS_BINDING,
        f"repository '{slug}' matches {len(matches)} bindings on "
        f"the same provider instance with different tracker roles: {detail}",
    )


class ProjectRepoLinkSource:
    """Maps a Builders ``namespace/name`` repo slug to one Project binding.

    Explicit-only by construction: a slug that matches no binding, or matches
    bindings on two *different* provider instances, raises a typed
    :class:`RepoLinkUnresolved` instead of selecting an ambient provider. Two
    rows bound to the same instance are redundant, not ambiguous, and resolve
    to that instance — unless they configure different tracker roles, which is
    reported as an ambiguity gap instead of silently honoring the first row. Resolution itself never grants access or consults
    ambient configuration.
    """

    def __init__(self, project: Project) -> None:
        self._project = project

    def links_for_repo(self, repo: str) -> ResolvedRepoLinks:
        """Resolve builder links for ``namespace/name`` from the Project.

        Raises:
            RepoLinkUnresolved: ``UNBOUND_REPO`` when no binding names that
                slug, ``AMBIGUOUS_BINDING`` when the slug matches two
                different provider instances or two rows with conflicting
                tracker roles, or any reason
                :func:`resolve_repo_links` reports for the single match.
        """
        slug, namespace, name = _slug_parts(repo)
        matches = [
            b
            for b in self._project.repo_bindings
            if _binding_namespace(b) == namespace and b.name == name
        ]
        if not matches:
            raise RepoLinkUnresolved(
                RepoLinkGapReason.UNBOUND_REPO,
                f"repository '{slug}' has no binding on project '{self._project.id}'",
            )
        if len(matches) > 1:
            identities = {_binding_identity(m) for m in matches}
            if len(identities) > 1:
                raise _different_instance_gap(slug, matches)
            tracker_gap = _tracker_roles_gap(slug, matches)
            if tracker_gap is not None:
                raise tracker_gap
        return resolve_repo_links(self._project, matches[0])
