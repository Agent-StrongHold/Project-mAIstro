"""Issue #3134 — independent checkout / forge / tracker resolution per Project.

Covers the Project-side contract of ADR-121926-e83d: legacy ``host`` strings
migrate only through explicit mappings, links resolve from bound provider
instance metadata (never an ambient provider), and rebinding never rewrites
historical identity, grants access or silently picks an instance.

Acceptance matrix exercised here (issue #3134):
- two private instances with identical repo names,
- nested namespaces,
- custom base URLs,
- different trackers (forge-native vs Jira vs unbound),
- local-only projects.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from maistro.projects import (
    CheckoutBinding,
    JiraResourceBinding,
    LegacyHostNotMapped,
    Project,
    ProjectRepoLinkSource,
    ProviderInstanceBinding,
    RepoLinkGapReason,
    RepoLinkUnresolved,
    RepoResourceBinding,
    ReviewKind,
    TrackerBinding,
    TrackerKind,
    VcsKind,
    migrate_legacy_host_binding,
    resolve_repo_links,
)

EMPTY_PROJECT = Project(id="p-empty", owner_user_id="alice", name="Empty")


def _binding(**kwargs: Any) -> RepoResourceBinding:
    """A binding with a name, since every resolution needs one."""
    kwargs.setdefault("name", "ledger-service")
    return RepoResourceBinding.model_validate(kwargs)


def _gap(reason: RepoLinkGapReason, action: object) -> RepoLinkUnresolved:
    """Assert ``action`` raises the typed gap and return the exception."""
    with pytest.raises(RepoLinkUnresolved) as excinfo:
        action()  # type: ignore[operator]
    assert excinfo.value.reason is reason
    return excinfo.value


# ── Legacy host migration: explicit mappings, immutable identity ────────────


def test_legacy_saas_hosts_migrate_to_their_only_possible_origin() -> None:
    """`github`/`gitlab` hints name the hosted service itself, so the origin
    the hint carries is explicit, not ambient."""
    github = migrate_legacy_host_binding(_binding(host="github", owner="acme"))
    assert github.host == "github"  # historical identity preserved verbatim
    assert github.provider_instance is not None
    assert github.provider_instance.provider_id == "github"
    assert github.provider_instance.base_url == "https://github.com"
    assert github.provider_instance.namespace == "acme"
    assert github.checkout is not None and github.checkout.vcs is VcsKind.GIT
    assert github.review is not None and github.review.kind is ReviewKind.PULL_REQUEST
    assert github.tracker is not None and github.tracker.kind is TrackerKind.FORGE_NATIVE

    gitlab = migrate_legacy_host_binding(_binding(host="gitlab", owner="acme"))
    assert (
        gitlab.provider_instance is not None
        and gitlab.provider_instance.base_url == "https://gitlab.com"
    )
    assert gitlab.review is not None and gitlab.review.kind is ReviewKind.MERGE_REQUEST


def test_enterprise_hosts_migrate_roles_but_never_invent_an_origin() -> None:
    """A self-hosted hint resolves its roles and leaves the origin unset:
    explicit instance binding is required before any link may render."""
    migrated = migrate_legacy_host_binding(_binding(host="github_enterprise", owner="payments"))
    assert migrated.host == "github_enterprise"
    assert migrated.provider_instance is not None
    assert migrated.provider_instance.provider_id == "github_enterprise"
    assert migrated.provider_instance.base_url == ""  # no guessed github.example.com
    assert migrated.provider_instance.namespace == "payments"
    assert migrated.review is not None and migrated.review.kind is ReviewKind.PULL_REQUEST

    gap = _gap(
        RepoLinkGapReason.INSTANCE_URL_REQUIRED,
        lambda: resolve_repo_links(EMPTY_PROJECT, migrated),
    )
    assert "https://" not in gap.marker()  # never substituted a default provider URL


def test_migrate_legacy_host_is_pure_and_idempotent() -> None:
    original = _binding(host="gitlab_enterprise", owner="payments", name="ledger-service")
    snapshot = original.model_dump()

    migrated = migrate_legacy_host_binding(original)
    again = migrate_legacy_host_binding(migrated)

    # The persisted row is untouched: same identity, same shape.
    assert original.model_dump() == snapshot
    assert original.provider_instance is None
    # Idempotent: migrating a migrated binding changes nothing.
    assert again.model_dump() == migrated.model_dump()


def test_migrate_legacy_host_fills_only_unset_roles() -> None:
    """An explicitly bound role always wins over the legacy hint."""
    explicit = _binding(
        host="github_enterprise",
        owner="payments",
        provider_instance=ProviderInstanceBinding(
            provider_id="gitea",
            base_url="https://code.acme.example",
            namespace="payments/core",
        ),
        tracker=TrackerBinding(kind=TrackerKind.JIRA, jira_project_key="PAY"),
    )
    migrated = migrate_legacy_host_binding(explicit)

    assert migrated.provider_instance is not None
    assert migrated.provider_instance.provider_id == "gitea"  # explicit binding kept
    assert migrated.tracker is not None
    assert migrated.tracker.kind is TrackerKind.JIRA  # explicit tracker kept
    # Roles the hint CAN fill and nothing claimed are still filled:
    assert migrated.checkout is not None and migrated.checkout.vcs is VcsKind.GIT
    assert migrated.review is not None and migrated.review.kind is ReviewKind.PULL_REQUEST


def test_unmapped_host_hint_is_a_typed_failure_not_a_guess() -> None:
    with pytest.raises(LegacyHostNotMapped, match="bitbucket_server"):
        migrate_legacy_host_binding(_binding(host="bitbucket_server", owner="acme"))
    gap = _gap(
        RepoLinkGapReason.HOST_HINT_UNMAPPED,
        lambda: resolve_repo_links(EMPTY_PROJECT, _binding(host="bitbucket_server", owner="acme")),
    )
    assert "bitbucket_server" in gap.detail  # the marker names the unmapped hint
    assert "http" not in gap.marker()  # and never renders a provider URL for it


def test_resolution_never_mutates_the_binding_under_resolution() -> None:
    binding = _binding(host="github", owner="acme")
    snapshot = binding.model_dump()
    resolve_repo_links(EMPTY_PROJECT, binding)
    assert binding.model_dump() == snapshot


# ── Role-shape validation ────────────────────────────────────────────────────


def test_review_target_requires_a_forge_binding() -> None:
    with pytest.raises(ValidationError, match="review target requires a provider instance"):
        _binding(checkout=CheckoutBinding(vcs=VcsKind.GIT), review={"kind": "pull_request"})


def test_forge_native_tracker_requires_a_forge_binding() -> None:
    with pytest.raises(ValidationError, match="forge_native tracker requires a provider instance"):
        _binding(
            checkout=CheckoutBinding(vcs=VcsKind.GIT),
            tracker={"kind": "forge_native"},
        )


def test_jira_tracker_requires_a_project_key() -> None:
    with pytest.raises(ValidationError, match="jira tracker requires jira_project_key"):
        _binding(
            provider_instance={"provider_id": "github", "base_url": "https://github.com"},
            tracker={"kind": "jira"},
        )


@pytest.mark.parametrize(
    "bad_url",
    ["github.com/acme/widget", "ftp://github.com", "https://user:pw@github.com", "https://x/?q=1"],
)
def test_forge_base_url_must_be_a_bare_absolute_http_origin(bad_url: str) -> None:
    with pytest.raises(ValidationError, match="base_url"):
        _binding(provider_instance={"provider_id": "github", "base_url": bad_url})


def test_forge_base_url_normalizes_a_trailing_slash() -> None:
    forge = ProviderInstanceBinding(provider_id="github", base_url="https://github.com/")
    assert forge.base_url == "https://github.com"


def test_empty_base_url_is_legal_and_resolution_reports_the_gap() -> None:
    """Empty origin = 'instance bound, origin not yet supplied' — never an
    ambient default."""
    binding = _binding(provider_instance={"provider_id": "github", "base_url": ""}, owner="acme")
    _gap(
        RepoLinkGapReason.INSTANCE_URL_REQUIRED,
        lambda: resolve_repo_links(EMPTY_PROJECT, binding),
    )


# ── Provider metadata: link shapes per forge family ─────────────────────────


@pytest.mark.parametrize(
    ("provider_id", "base_url", "expected_repo"),
    [
        ("github", "https://github.com", "https://github.com/acme/ledger-service"),
        (
            "github_enterprise",
            "https://git.acme.example",
            "https://git.acme.example/acme/ledger-service",
        ),
        ("gitlab", "https://gitlab.com", "https://gitlab.com/acme/ledger-service"),
        (
            "gitlab_enterprise",
            "https://git.acme.example",
            "https://git.acme.example/acme/ledger-service",
        ),
        ("gitea", "https://code.acme.example", "https://code.acme.example/acme/ledger-service"),
    ],
)
def test_provider_metadata_renders_canonical_repository_urls(
    provider_id: str, base_url: str, expected_repo: str
) -> None:
    binding = _binding(
        owner="acme", provider_instance={"provider_id": provider_id, "base_url": base_url}
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    assert links.repository_url == expected_repo
    assert links.repository_name == "ledger-service"


def test_gitlab_family_renders_merge_request_and_dashed_issue_paths() -> None:
    binding = _binding(
        owner="acme",
        provider_instance={"provider_id": "gitlab", "base_url": "https://gitlab.com"},
        tracker={"kind": "forge_native"},
        review={"kind": "merge_request"},
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    assert links.issue_url(41) == "https://gitlab.com/acme/ledger-service/-/issues/41"
    assert links.review_url(42) == "https://gitlab.com/acme/ledger-service/-/merge_requests/42"


def test_gitea_family_renders_pulls_paths() -> None:
    binding = _binding(
        owner="acme",
        provider_instance={"provider_id": "gitea", "base_url": "https://code.acme.example"},
        tracker={"kind": "forge_native"},
        review={"kind": "pull_request"},
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    assert links.issue_url(7) == "https://code.acme.example/acme/ledger-service/issues/7"
    assert links.review_url(9) == "https://code.acme.example/acme/ledger-service/pulls/9"


def test_review_kind_the_provider_does_not_host_is_a_typed_unsupported_result() -> None:
    """A merge-request target on GitHub-family metadata is explicitly
    unsupported — never silently rendered as a pull-request URL."""
    binding = _binding(
        owner="acme",
        provider_instance={"provider_id": "github", "base_url": "https://github.com"},
        review={"kind": "merge_request"},
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    gap = _gap(RepoLinkGapReason.REVIEW_KIND_UNSUPPORTED, lambda: links.review_url(3))
    assert "merge_request" in gap.detail


# ── Acceptance: two private instances, identical repo names ────────────────


def test_two_private_instances_with_identical_repo_names_resolve_by_instance() -> None:
    """Same repository name, two different self-hosted instances with custom
    base URLs: instance identity disambiguates; nothing collides."""
    gitea_copy = _binding(
        name="ledger-service",
        provider_instance={
            "provider_id": "gitea",
            "base_url": "https://code.acme.example",
            "namespace": "group/subteam",
        },
        review={"kind": "pull_request"},
    )
    gitlab_copy = _binding(
        name="ledger-service",
        provider_instance={
            "provider_id": "gitlab_enterprise",
            "base_url": "https://git.acme.example",
            "namespace": "payments/core",
            "repository_id": "424242",
        },
        review={"kind": "merge_request"},
    )
    project = Project(
        id="p-instances",
        owner_user_id="alice",
        name="Split brain",
        repo_bindings=[gitea_copy, gitlab_copy],
    )
    source = ProjectRepoLinkSource(project)

    gitea_links = source.links_for_repo("group/subteam/ledger-service")
    gitlab_links = source.links_for_repo("payments/core/ledger-service")

    assert gitea_links.repository_url == "https://code.acme.example/group/subteam/ledger-service"
    assert gitlab_links.repository_url == "https://git.acme.example/payments/core/ledger-service"
    assert gitlab_links.provider_instance.repository_id == "424242"  # immutable identity carried
    assert gitea_links.provider_instance.repository_id == ""
    # The identical names never bleed into each other's URLs:
    assert "git.acme.example" not in gitea_links.repository_url
    assert "code.acme.example" not in gitlab_links.repository_url


def test_identical_slug_across_two_instances_is_ambiguous_never_ambient() -> None:
    """A slug alone cannot pick between two private instances: the match is a
    typed ambiguity naming both candidates — never a silent choice."""
    project = Project(
        id="p-ambiguous",
        owner_user_id="alice",
        name="Ambiguous",
        repo_bindings=[
            _binding(
                owner="team",
                provider_instance={"provider_id": "gitea", "base_url": "https://code.acme.example"},
            ),
            _binding(
                owner="team",
                provider_instance={
                    "provider_id": "github_enterprise",
                    "base_url": "https://git.acme.example",
                },
            ),
        ],
    )
    gap = _gap(
        RepoLinkGapReason.AMBIGUOUS_BINDING,
        lambda: ProjectRepoLinkSource(project).links_for_repo("team/ledger-service"),
    )
    assert "code.acme.example" in gap.detail
    assert "git.acme.example" in gap.detail


def test_duplicate_rows_for_the_same_instance_are_redundant_not_ambiguous() -> None:
    instance: dict[str, str] = {
        "provider_id": "gitea",
        "base_url": "https://code.acme.example",
    }
    project = Project(
        id="p-dup",
        owner_user_id="alice",
        name="Duplicate rows",
        repo_bindings=[
            _binding(owner="team", provider_instance=instance),
            _binding(owner="team", provider_instance=dict(instance)),
        ],
    )
    links = ProjectRepoLinkSource(project).links_for_repo("team/ledger-service")
    assert links.repository_url == "https://code.acme.example/team/ledger-service"


def test_duplicate_rows_for_the_same_instance_with_conflicting_trackers_are_ambiguous() -> None:
    instance: dict[str, str] = {
        "provider_id": "gitea",
        "base_url": "https://code.acme.example",
    }
    project = Project(
        id="p-dup-tracker",
        owner_user_id="alice",
        name="Duplicate rows, conflicting trackers",
        jira_bindings=[
            JiraResourceBinding(
                project_key="PAY", flavor="server", site_url="https://jira.acme.example"
            )
        ],
        repo_bindings=[
            _binding(owner="team", provider_instance=instance),
            _binding(
                owner="team",
                provider_instance=dict(instance),
                tracker={"kind": "jira", "jira_project_key": "PAY"},
            ),
        ],
    )
    _gap(
        RepoLinkGapReason.AMBIGUOUS_BINDING,
        lambda: ProjectRepoLinkSource(project).links_for_repo("team/ledger-service"),
    )


# ── Acceptance: nested namespaces ───────────────────────────────────────────


def test_nested_namespace_round_trips_into_urls_and_slug_matching() -> None:
    binding = _binding(
        owner="ignored-legacy-owner",
        provider_instance={
            "provider_id": "gitlab",
            "base_url": "https://gitlab.com",
            "namespace": "group/subgroup/team",
        },
        review={"kind": "merge_request"},
    )
    project = Project(id="p-nested", owner_user_id="alice", name="Nested", repo_bindings=[binding])
    links = ProjectRepoLinkSource(project).links_for_repo("group/subgroup/team/ledger-service")
    assert links.repository_url == "https://gitlab.com/group/subgroup/team/ledger-service"
    assert links.review_url(5) == (
        "https://gitlab.com/group/subgroup/team/ledger-service/-/merge_requests/5"
    )


# ── Acceptance: different trackers ──────────────────────────────────────────


def test_a_jira_tracker_renders_jira_links_not_forge_links() -> None:
    project = Project(
        id="p-jira",
        owner_user_id="alice",
        name="Jira tracked",
        jira_bindings=[
            JiraResourceBinding(
                project_key="PAY", flavor="server", site_url="https://jira.acme.example/"
            )
        ],
        repo_bindings=[
            _binding(
                owner="acme",
                provider_instance={"provider_id": "gitea", "base_url": "https://code.acme.example"},
                tracker={"kind": "jira", "jira_project_key": "PAY"},
            )
        ],
    )
    links = ProjectRepoLinkSource(project).links_for_repo("acme/ledger-service")
    assert links.issue_url(14) == "https://jira.acme.example/browse/PAY-14"
    # The forge-native tracker is NOT silently used for a Jira-tracked repo.
    assert "code.acme.example" not in links.issue_url(14)


def test_tracker_reference_resolves_through_the_project_only() -> None:
    """The Project owns aliases: a key matching no jira binding is a typed
    gap on ``issue_url``, and two sites sharing one key are ambiguous. The
    valid forge link still resolves independently (#3134 review fix)."""
    forge = {"provider_id": "github", "base_url": "https://github.com"}
    unbound = Project(
        id="p-jira-unbound",
        owner_user_id="alice",
        name="No jira",
        repo_bindings=[
            _binding(
                owner="acme",
                tracker={"kind": "jira", "jira_project_key": "PAY"},
                provider_instance=forge,
            )
        ],
    )
    _gap(
        RepoLinkGapReason.JIRA_PROJECT_NOT_BOUND,
        lambda: resolve_repo_links(unbound, unbound.repo_bindings[0]).issue_url(7),
    )
    links = resolve_repo_links(unbound, unbound.repo_bindings[0])
    assert links.repository_url == "https://github.com/acme/ledger-service"
    _gap(
        RepoLinkGapReason.REVIEW_NOT_CONFIGURED,
        lambda: links.review_url(7),
    )

    ambiguous = Project(
        id="p-jira-amb",
        owner_user_id="alice",
        name="Two jira sites",
        jira_bindings=[
            JiraResourceBinding(
                project_key="PAY", flavor="server", site_url="https://jira-a.example"
            ),
            JiraResourceBinding(
                project_key="PAY", flavor="cloud", site_url="https://acme.atlassian.net"
            ),
        ],
        repo_bindings=[
            _binding(
                owner="acme",
                provider_instance={"provider_id": "github", "base_url": "https://github.com"},
                tracker={"kind": "jira", "jira_project_key": "PAY"},
            )
        ],
    )
    _gap(
        RepoLinkGapReason.AMBIGUOUS_TRACKER,
        lambda: resolve_repo_links(ambiguous, ambiguous.repo_bindings[0]).issue_url(7),
    )


def test_tracker_without_site_url_is_a_typed_gap() -> None:
    project = Project(
        id="p-jira-nosite",
        owner_user_id="alice",
        name="No site",
        jira_bindings=[JiraResourceBinding(project_key="PAY", flavor="server", site_url="")],
        repo_bindings=[
            _binding(
                owner="acme",
                provider_instance={"provider_id": "github", "base_url": "https://github.com"},
                tracker={"kind": "jira", "jira_project_key": "PAY"},
            )
        ],
    )
    _gap(
        RepoLinkGapReason.JIRA_SITE_MISSING,
        lambda: resolve_repo_links(project, project.repo_bindings[0]).issue_url(7),
    )


def test_unbound_tracker_reports_tracker_not_bound() -> None:
    binding = _binding(
        owner="acme",
        provider_instance={"provider_id": "github", "base_url": "https://github.com"},
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    _gap(RepoLinkGapReason.TRACKER_NOT_BOUND, lambda: links.issue_url(1))


# ── Acceptance: local-only projects ─────────────────────────────────────────


def test_local_only_project_stays_local_and_reports_typed_gaps() -> None:
    """A checkout without a forge is a complete binding for local work: jj
    identity survives, and every remote link is an explicit typed gap."""
    binding = _binding(
        host="",  # no legacy hint at all
        checkout=CheckoutBinding(vcs=VcsKind.JUJUTSU),
    )
    gap = _gap(RepoLinkGapReason.LOCAL_ONLY, lambda: resolve_repo_links(EMPTY_PROJECT, binding))
    assert "jj" in gap.detail
    assert binding.checkout is not None and binding.checkout.vcs is VcsKind.JUJUTSU


def test_explicit_local_checkout_wins_over_a_mapped_host_hint() -> None:
    """A checkout-only binding with a mapped legacy hint stays local-only:
    the explicit checkout decides, the historical hint never resurrects a
    forge role for deliberate local work."""
    binding = _binding(
        host="github_enterprise",
        checkout=CheckoutBinding(vcs=VcsKind.GIT),
    )
    gap = _gap(RepoLinkGapReason.LOCAL_ONLY, lambda: resolve_repo_links(EMPTY_PROJECT, binding))
    assert "git" in gap.detail


def test_explicit_local_checkout_wins_over_an_unmapped_host_hint() -> None:
    """A deliberate local-only binding with a stray legacy hint stays
    local-only: the explicit checkout statement decides, the unmapped hint
    does not resurrect a provider."""
    binding = _binding(
        host="bitbucket_server",
        checkout=CheckoutBinding(vcs=VcsKind.GIT),
    )
    gap = _gap(RepoLinkGapReason.LOCAL_ONLY, lambda: resolve_repo_links(EMPTY_PROJECT, binding))
    assert "git" in gap.detail


# ── Rebinding: immutable history, no grants, no ambient provider ────────────


def test_rebinding_never_rewrites_a_captured_snapshot() -> None:
    """Links resolved before a rebind keep rendering the old instance:
    snapshots derive solely from the binding they were resolved from."""
    project = Project(
        id="p-rebind",
        owner_user_id="alice",
        name="Rebind",
        repo_bindings=[
            _binding(
                owner="acme",
                provider_instance={"provider_id": "gitea", "base_url": "https://code.acme.example"},
                review={"kind": "pull_request"},
            )
        ],
    )
    source = ProjectRepoLinkSource(project)
    before = source.links_for_repo("acme/ledger-service")
    assert before.repository_url == "https://code.acme.example/acme/ledger-service"

    # Rebind: the same row now points at a different private instance.
    project.repo_bindings[0] = _binding(
        owner="acme",
        provider_instance={
            "provider_id": "gitlab_enterprise",
            "base_url": "https://git.acme.example",
            "namespace": "acme",
        },
        review={"kind": "merge_request"},
    )
    after = source.links_for_repo("acme/ledger-service")

    assert before.repository_url == "https://code.acme.example/acme/ledger-service"
    assert after.repository_url == "https://git.acme.example/acme/ledger-service"
    # New review numbering works on the rebind, old snapshot is untouched:
    assert after.review_url(2) == "https://git.acme.example/acme/ledger-service/-/merge_requests/2"


def test_resolution_does_not_touch_authorization_state() -> None:
    """Link resolution is a read over bindings: memberships, roles and the
    authorization surface are untouched (the authorization owner stays
    maistro.projects.authorization)."""
    from maistro.projects.types import ProjectMember, ProjectMemberRole

    project = Project(
        id="p-auth",
        owner_user_id="alice",
        name="Auth",
        members=[ProjectMember(user_id="bob", role=ProjectMemberRole.VIEWER)],
        repo_bindings=[
            _binding(
                owner="acme",
                provider_instance={"provider_id": "github", "base_url": "https://github.com"},
            )
        ],
    )
    source = ProjectRepoLinkSource(project)
    source.links_for_repo("acme/ledger-service")

    assert project.members[0].user_id == "bob"
    assert project.members[0].role is ProjectMemberRole.VIEWER
    assert project.role_of("bob") is ProjectMemberRole.VIEWER
    assert project.role_of("mallory") is None  # resolving links granted nobody access


def test_unbound_repo_and_missing_identity_are_typed_gaps() -> None:
    source = ProjectRepoLinkSource(EMPTY_PROJECT)
    _gap(
        RepoLinkGapReason.UNBOUND_REPO,
        lambda: source.links_for_repo("acme/ledger-service"),
    )
    _gap(
        RepoLinkGapReason.UNBOUND_REPO,
        lambda: source.links_for_repo("not-a-slug"),  # no namespace separator
    )


def test_unknown_provider_is_a_typed_gap_never_a_default() -> None:
    binding = _binding(
        owner="acme", provider_instance={"provider_id": "sourcehut", "base_url": "https://sr.ht"}
    )
    gap = _gap(
        RepoLinkGapReason.UNKNOWN_PROVIDER, lambda: resolve_repo_links(EMPTY_PROJECT, binding)
    )
    assert "github.com" not in gap.marker()
    assert "gitlab.com" not in gap.marker()


def test_missing_namespace_or_name_are_typed_gaps() -> None:
    no_namespace = _binding(
        name="ledger-service",
        provider_instance={"provider_id": "github", "base_url": "https://github.com"},
    )
    _gap(
        RepoLinkGapReason.MISSING_NAMESPACE,
        lambda: resolve_repo_links(EMPTY_PROJECT, no_namespace),
    )
    no_name = RepoResourceBinding.model_validate(
        {
            "name": "",
            "owner": "acme",  # namespace resolves via the legacy fallback
            "provider_instance": {"provider_id": "github", "base_url": "https://github.com"},
        }
    )
    _gap(
        RepoLinkGapReason.MISSING_REPOSITORY_NAME,
        lambda: resolve_repo_links(EMPTY_PROJECT, no_name),
    )


def test_legacy_fallback_namespace_comes_from_owner() -> None:
    """An explicit forge without a namespace falls back to the legacy owner
    field — the namespace source bindings predate the forge role."""
    binding = _binding(
        owner="acme",
        provider_instance={
            "provider_id": "github",
            "base_url": "https://github.com",
            "namespace": "",
        },
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    assert links.repository_url == "https://github.com/acme/ledger-service"


def test_binding_with_no_roles_at_all_reports_local_only() -> None:
    """A binding with neither a provider instance, nor a checkout, nor a
    mappable hint has nothing to resolve — the typed gap names the repository."""
    binding = _binding(host="", owner="acme")
    gap = _gap(RepoLinkGapReason.LOCAL_ONLY, lambda: resolve_repo_links(EMPTY_PROJECT, binding))
    assert "acme/ledger-service" in gap.detail


def test_review_target_unset_reports_review_not_configured() -> None:
    """A forge-bound repository without a review target renders repository and
    issue links, but its review link is an explicit typed gap."""
    binding = _binding(
        owner="acme",
        provider_instance={"provider_id": "github", "base_url": "https://github.com"},
        tracker={"kind": "forge_native"},
    )
    links = resolve_repo_links(EMPTY_PROJECT, binding)
    assert links.repository_url == "https://github.com/acme/ledger-service"
    gap = _gap(RepoLinkGapReason.REVIEW_NOT_CONFIGURED, lambda: links.review_url(1))
    assert "acme/ledger-service" in gap.detail


def test_empty_provider_id_is_rejected() -> None:
    with pytest.raises(ValidationError, match="provider_id must be a non-empty string"):
        _binding(provider_instance={"provider_id": " ", "base_url": "https://github.com"})


def test_namespace_with_edge_slashes_is_rejected() -> None:
    with pytest.raises(ValidationError, match="leading/trailing slashes"):
        _binding(
            provider_instance={
                "provider_id": "github",
                "base_url": "https://github.com",
                "namespace": "/acme/",
            }
        )


def test_jira_tracker_requires_a_bound_repository_target() -> None:
    """A jira tracker reference without any repository target (neither a
    provider instance nor a checkout) names nothing to attach issues to."""
    with pytest.raises(ValidationError, match="checkout or provider instance"):
        _binding(tracker={"kind": "jira", "jira_project_key": "PAY"}, host="")
