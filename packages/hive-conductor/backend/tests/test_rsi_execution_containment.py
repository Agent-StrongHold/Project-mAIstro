"""The RSI API cannot pick a host path or a host shell command (#305).

`POST /v1/rsi/runs` took `repo_path` and `test_command` as free strings and
passed both into `LocalRsiConfig`, whose `_run_tests` executes the command with
`shell=True` on the host. A principal holding `rsi.execute` -- a scope that says
"you may run the self-improvement loop" -- therefore held "you may run any
command as the Conductor process, against any directory on the box". Those are
not the same grant, and nothing in between them was checked.

The exploit is kept here as a regression test, per the issue's definition of
done. It asserts on refusal, never on execution: the canary path is one the
test then proves was never created.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _tier_evidence_vm(monkeypatch: pytest.MonkeyPatch):
    """Deterministic Tier 1 evidence for this module's argv-building tests.

    `container_argv` names the daemon runtime the canonical tier evidence
    selects; without injected evidence these tests would depend on whatever
    isolation the CI host happens to have. The dispatch module's containment
    cache is reset around each test for the same reason.
    """
    from services import rsi_container_dispatch as dispatch

    monkeypatch.setattr(dispatch, "_tier_evidence", lambda: ("vm",))
    dispatch._containment_cache = None
    yield
    dispatch._containment_cache = None


@pytest.fixture
def authorized_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repository the deployment has actually authorized."""
    from services import rsi_execution_policy as policy

    root = tmp_path / "authorized"
    repo = root / "checkout"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))
    return repo


class TestTheExploit:
    """The demonstrated attack, retained. Each of these was a 200 before #305."""

    def test_an_arbitrary_host_path_is_refused(self, admin_client, authorized_repo: Path) -> None:
        """With a root configured and a legitimate profile named, so the only
        thing wrong with this request is the path it points at."""
        response = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": "/etc", "test_profile": "pytest"},
        )

        assert response.status_code == 400
        # Kind-only public detail (CodeQL py/stack-trace-exposure).
        assert response.json()["detail"] == "RsiPolicyError: run refused; see server logs"

    def test_a_shell_command_is_refused(self, admin_client, tmp_path: Path) -> None:
        """The payload writes a canary. The assertion is that it does not
        exist -- a test that asserted only on the status code would pass
        against a route that refused *and* ran it."""
        canary = tmp_path / "pwned"

        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(tmp_path),
                "test_command": f"touch {canary}",
            },
        )

        assert response.status_code == 400
        assert not canary.exists()

    @pytest.mark.parametrize(
        "payload",
        ["pytest; id", "pytest && id", "pytest | id", "pytest $(id)", "pytest `id`", "pytest\nid"],
    )
    def test_no_shell_metacharacter_reaches_a_command(
        self, admin_client, authorized_repo: Path, payload: str
    ) -> None:
        """With a legitimate repository, so the refusal is about the command
        and not about the path -- otherwise these would pass against a route
        that took any command inside an authorized root."""
        response = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": str(authorized_repo), "test_command": payload},
        )

        assert response.status_code == 400
        assert "test_command" in response.json()["detail"]

    def test_a_command_cannot_arrive_as_a_profile_name_either(
        self, admin_client, authorized_repo: Path
    ) -> None:
        """Renaming the field would be no fix at all if the new one were still
        a command. `test_profile` is looked up, never executed."""
        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest; id",
            },
        )

        assert response.status_code == 400
        # Kind-only public detail (CodeQL py/stack-trace-exposure).
        assert response.json()["detail"] == "RsiPolicyError: run refused; see server logs"


class TestPathContainment:
    def test_a_path_outside_the_authorized_root_is_refused(
        self, admin_client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        (root / "repo" / ".git").mkdir(parents=True)
        outside = tmp_path / "outside"
        (outside / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="not beneath"):
            policy.resolve_repo(str(outside))

    def test_a_symlink_out_of_the_root_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`..` is the obvious escape and the easy one to block. A symlink
        planted inside the root points outward while every path component
        reads as legal, which is why containment is decided after resolution."""
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        root.mkdir()
        outside = tmp_path / "outside"
        (outside / ".git").mkdir(parents=True)
        link = root / "escape"
        link.symlink_to(outside, target_is_directory=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="not beneath"):
            policy.resolve_repo(str(link))

    def test_a_sibling_whose_name_merely_starts_with_the_root_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A prefix test without the separator would read `/srv/rsi-evil` as a
        child of `/srv/rsi`."""
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        root.mkdir()
        sibling = tmp_path / "root-evil"
        (sibling / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="not beneath"):
            policy.resolve_repo(str(sibling))

    def test_a_root_that_is_itself_a_symlink_still_accepts_its_own_repos(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other way this check can be wrong.

        `_authorized_roots` resolves what the operator configured, so a root
        spelled `/srv/rsi` when `/srv/rsi -> /data/rsi` is held as `/data/rsi`.
        A containment test against the *requested string* then refuses every
        legitimate repository under the spelling the operator actually set —
        and the obvious way out of that refusal is to widen the root, which is
        the opposite of what this module is for.
        """
        from services import rsi_execution_policy as policy

        real = tmp_path / "real"
        repo = real / "repo"
        (repo / ".git").mkdir(parents=True)
        link = tmp_path / "configured"
        link.symlink_to(real, target_is_directory=True)
        # Exactly what `_authorized_roots` would hold for RSI_REPO_ROOTS=<link>.
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (link.resolve(),))

        assert policy.resolve_repo(str(link / "repo")) == repo.resolve()

    def test_a_repo_inside_the_root_is_accepted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        repo = root / "repo"
        (repo / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        assert policy.resolve_repo(str(repo)) == repo.resolve()

    def test_a_directory_that_is_not_a_repository_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        (root / "plain").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="git"):
            policy.resolve_repo(str(root / "plain"))

    def test_a_file_beneath_the_root_is_not_a_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        root.mkdir()
        plain = root / "plain.txt"
        plain.write_text("not a repo\n", encoding="utf-8")
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="not a directory"):
            policy.resolve_repo(str(plain))

    def test_startswith_match_that_fails_beneath_check_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Defensive break when the CodeQL-visible guard and dual check disagree."""
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        repo = root / "repo"
        (repo / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))
        monkeypatch.setattr(policy, "_beneath_an_authorized_root", lambda *_a, **_k: False)

        with pytest.raises(policy.RsiPolicyError, match="not beneath"):
            policy.resolve_repo(str(repo))

    def test_dotdot_traversal_out_of_the_root_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``realpath`` collapses ``..`` before the startswith guard runs."""
        from services import rsi_execution_policy as policy

        root = tmp_path / "root"
        root.mkdir()
        outside = tmp_path / "outside"
        (outside / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", lambda: (root.resolve(),))

        with pytest.raises(policy.RsiPolicyError, match="not beneath"):
            policy.resolve_repo(str(root / ".." / "outside"))

    def test_no_configured_root_fails_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unset allow-list means "nothing is authorized", never
        "everything is"."""
        from services import rsi_execution_policy as policy

        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        monkeypatch.setattr(policy, "_authorized_roots", tuple)

        with pytest.raises(policy.RsiPolicyError, match="no authorized"):
            policy.resolve_repo(str(repo))


class TestTestCommandPolicy:
    def test_a_profile_resolves_to_an_argument_vector(self) -> None:
        from services import rsi_execution_policy as policy

        profile = policy.resolve_test_profile("pytest")

        assert isinstance(profile.argv, tuple)
        assert all(isinstance(token, str) for token in profile.argv)
        assert profile.argv[0] != ""

    def test_an_unknown_profile_is_refused_and_lists_what_exists(self) -> None:
        from services import rsi_execution_policy as policy

        with pytest.raises(policy.RsiPolicyError) as caught:
            policy.resolve_test_profile("rm -rf /")

        assert "pytest" in str(caught.value)

    def test_no_profile_argv_goes_through_a_shell(self) -> None:
        """The whole point of an argv: there is no shell to interpret it. A
        profile that smuggled one back in -- `sh -c "..."` -- would restore the
        defect behind a name that reads as policy."""
        from services import rsi_execution_policy as policy

        for profile in policy.test_profiles():
            assert Path(profile.argv[0]).name not in {"sh", "bash", "zsh", "dash", "cmd", "cmd.exe"}
            assert "-c" not in profile.argv


class TestIsolationFailsClosed:
    def test_the_route_never_selects_the_host_backed_sandbox(self) -> None:
        """`LocalSandbox` runs on the host with no isolation at all. It is a
        development convenience for the CLI; reaching it over HTTP is the
        escalation this issue is about."""
        from services import rsi_execution_policy as policy

        assert policy.REQUIRED_ISOLATION == "container"

    def test_this_process_does_not_claim_containment_it_cannot_provide(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The load-bearing assertion of the whole change.

        `isolation="container"` sandboxes only the builders agent's edits; the
        loop then runs the test command against the edited worktree on the
        host. `python -m pytest` over a candidate-edited tree imports that
        tree's conftest, its test modules and any plugin it declares, so an
        argument vector is not an isolation boundary. Attesting on "is the
        sandbox importable and is docker on PATH" would answer a narrower
        question than the one being asked, and read as containment to every
        caller.

        In its #509 form the gate is no longer the literal `False` that
        refused every run: it is `None`, meaning the answer must come from the
        container dispatch backend's probe — CLI, reachable daemon, runner
        image. What stays load-bearing is that the default attests nothing by
        itself. A literal `True` in source would be the silenced check this
        test exists to catch.
        """
        from services import rsi_container_dispatch as dispatch
        from services import rsi_execution_policy as policy

        assert policy.IN_PROCESS_ISOLATION_AVAILABLE is None
        monkeypatch.setattr(dispatch, "backend_available", lambda: False)
        assert policy._isolation_available() is False

    def test_unavailable_isolation_is_an_error_not_a_downgrade(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_container_dispatch as dispatch
        from services import rsi_execution_policy as policy

        monkeypatch.setattr(dispatch, "backend_available", lambda: False)
        # The refusal quotes the backend's reason; keep the probe off the
        # host's real docker — this asserts the policy, not daemon state.
        monkeypatch.setattr(
            dispatch,
            "unavailability_reason",
            lambda: "the docker daemon is not reachable from this process",
        )

        with pytest.raises(policy.RsiPolicyError, match="no contained RSI backend"):
            policy.require_isolation()

    def test_the_refusal_names_the_path_that_does_contain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refusal that leaves the operator with no way to run the loop
        invites the workaround. The isolated wrapper is the answer, so the
        error says so."""
        from services import rsi_container_dispatch as dispatch
        from services import rsi_execution_policy as policy

        monkeypatch.setattr(dispatch, "backend_available", lambda: False)
        monkeypatch.setattr(
            dispatch,
            "unavailability_reason",
            lambda: "the docker CLI is not on this process's PATH",
        )

        with pytest.raises(policy.RsiPolicyError, match=r"run_rsi_isolated\.sh"):
            policy.require_isolation()

    def test_an_available_backend_would_yield_the_required_isolation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other side of the gate, so this is a gate rather than a
        hard-coded refusal: when a contained backend is wired, the same call
        returns it."""
        from services import rsi_execution_policy as policy

        monkeypatch.setattr(policy, "IN_PROCESS_ISOLATION_AVAILABLE", True)

        assert policy.require_isolation() == policy.REQUIRED_ISOLATION


class TestTheProfileListingIsTheHonestAnswer:
    """`GET /v1/rsi/test-profiles` is not a convenience for the UI. It is the
    complete list of what an RSI run can execute on this host, so it is also
    the answer to that question for anyone auditing the deployment.
    """

    def test_it_lists_every_profile_with_its_argv(self, admin_client) -> None:
        response = admin_client.get("/v1/rsi/test-profiles")

        assert response.status_code == 200
        profiles = response.json()["profiles"]
        assert profiles
        assert all(isinstance(p["argv"], list) and p["argv"] for p in profiles)

    def test_the_names_it_lists_are_the_names_a_run_accepts(
        self, admin_client, authorized_repo: Path
    ) -> None:
        """A listing that named something the route would refuse would be worse
        than no listing: it would send an operator to a request that 400s."""
        listed = {p["name"] for p in admin_client.get("/v1/rsi/test-profiles").json()["profiles"]}

        from services import rsi_execution_policy as policy

        for name in listed:
            assert policy.resolve_test_profile(name).name == name

    def test_a_broken_policy_file_is_a_server_error_not_an_empty_list(
        self, admin_client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An empty list reads as "this deployment runs nothing", which is a
        different and more reassuring claim than "the policy could not be
        read"."""
        from services import rsi_execution_policy as policy

        def _broken() -> None:
            raise policy.RsiPolicyError("profile file is malformed")

        monkeypatch.setattr(policy, "test_profiles", _broken)

        response = admin_client.get("/v1/rsi/test-profiles")

        assert response.status_code == 500
        # Public detail is kind-only (CodeQL py/stack-trace-exposure); the
        # policy message stays in the server log.
        assert "RsiPolicyError" in response.json()["detail"]
        assert "malformed" not in response.json()["detail"]


class TestTheServiceRefusesWhatTheRouteWouldNotSend:
    """The route resolves policy before the service sees it. The service still
    checks, because an in-process caller that skipped the route would otherwise
    get a quieter version of the door the route just closed.
    """

    def _drive(self, config: dict) -> None:
        import asyncio

        from services.rsi import RunState, _RsiService

        run = RunState(run_id="t", mode="cleanup", config=config)
        asyncio.run(_RsiService()._drive_cleanup(run))

    def test_a_config_without_a_policy_resolved_argv_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="policy-resolved test_argv"):
            self._drive({"repo_path": str(tmp_path), "isolation": "container"})

    def test_a_config_that_is_not_container_isolated_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="container isolation"):
            self._drive(
                {
                    "repo_path": str(tmp_path),
                    "test_argv": ["python", "-m", "pytest"],
                    "isolation": "local",
                }
            )

    def test_absent_isolation_is_refused_rather_than_defaulted(self, tmp_path: Path) -> None:
        """The dangerous default. An absent value must not read as the
        permissive one."""
        with pytest.raises(ValueError, match="container isolation"):
            self._drive({"repo_path": str(tmp_path), "test_argv": ["python"]})

    def test_a_policy_resolved_config_reaches_the_dispatch_with_its_argv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The success branch of both checks. Without it, a service that
        refused every config would satisfy the three refusals above."""
        import json

        from services import rsi_container_dispatch as dispatch

        import maistro_rsi.local_loop as local_loop

        specs: list[object] = []

        def fake_launch(spec: object) -> str:
            specs.append(spec)
            return "container-t"

        monkeypatch.setattr(dispatch, "launch", fake_launch)
        monkeypatch.setattr(dispatch, "wait", lambda _cid: 0)
        monkeypatch.setattr(dispatch, "poll_reports", lambda _report_dir: {})
        monkeypatch.setattr(dispatch, "final_summary", lambda _report_dir: None)
        monkeypatch.setattr(dispatch, "_detect_gateway_network", lambda: "test-net")

        def _no_host_loop(*_a: object, **_kw: object) -> None:
            raise AssertionError("the loop must not start in this process")

        monkeypatch.setattr(local_loop, "LocalRsiLoop", _no_host_loop)

        self._drive(
            {
                "repo_path": str(tmp_path),
                "test_argv": ["python", "-m", "pytest", "-q"],
                "isolation": "container",
            }
        )

        spec = specs[0]
        assert spec.test_argv == ("python", "-m", "pytest", "-q")
        # The policy-resolved vector crosses as a vector: the container-side
        # command carries it as --test-argv JSON, and no shell string is
        # composed on either side of the boundary. The bare interpreter is
        # resolved to the image's virtualenv python in the same step: the base
        # env's pinned PATH would otherwise pick the base-image interpreter,
        # which cannot import pytest (Codex, #509).
        argv = dispatch.container_argv(spec)
        assert json.loads(argv[argv.index("--test-argv") + 1]) == [
            "/workspace/.venv/bin/python",
            "-m",
            "pytest",
            "-q",
        ]

    def test_the_loop_argv_runs_inside_the_runner_image(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The agent-sandbox decision this file used to pin on
        `make_builders_apply_patch` (#305, SPEC-082926-a6ab/AC-7) moved with
        the loop: the whole loop — builders agent included — runs inside the
        runner container, so the host-side proof is that the dispatch command
        is the image's own venv interpreter importing the container's
        maistro_rsi, and that this process builds no agent at all."""
        from services import rsi_container_dispatch as dispatch

        import maistro_rsi.local_loop as local_loop

        specs: list[object] = []

        def fake_launch(spec: object) -> str:
            specs.append(spec)
            return "container-t"

        monkeypatch.setattr(dispatch, "launch", fake_launch)
        monkeypatch.setattr(dispatch, "wait", lambda _cid: 0)
        monkeypatch.setattr(dispatch, "poll_reports", lambda _report_dir: {})
        monkeypatch.setattr(dispatch, "final_summary", lambda _report_dir: None)
        monkeypatch.setattr(dispatch, "_detect_gateway_network", lambda: "test-net")
        monkeypatch.setattr(
            local_loop,
            "make_builders_apply_patch",
            lambda **_kw: (_ for _ in ()).throw(AssertionError("no agent is built host-side")),
        )

        self._drive(
            {
                "repo_path": str(tmp_path),
                "test_argv": ["python", "-m", "pytest", "-q"],
                "isolation": "container",
            }
        )

        argv = dispatch.container_argv(specs[0])
        image_at = argv.index(dispatch.runner_image())
        loop_cmd = argv[image_at + 1 :]
        assert loop_cmd[0] == "/workspace/.venv/bin/python"
        assert loop_cmd[1:4] == ["-m", "maistro_rsi", "run"]


class TestModelIdentifiersCrossTheBoundaryValidated:
    """#309 on the dispatch path. The wrapper validated its own roster before
    mounting gateway credentials; the Conductor route forwarded `model` and
    `genome_models` from the request body into the launch argv with no
    grammar at all. The boundary is here, before any launch — a refusal while
    the blast radius is a 400, not inside the container that already holds
    the credentials."""

    @pytest.mark.parametrize(
        "hostile",
        [
            "openrouter/model'; id",  # quote breakout (the #309 payload)
            "model$(id)",  # command substitution
            "model`id`",  # backtick substitution
            "model\nid",  # newline
            "model\u2028id",  # Unicode line separator
            "model\u00a0id",  # non-breaking space
            "-model",  # option injection
            "model;id",  # separator
        ],
    )
    def test_a_hostile_single_model_is_refused(self, monkeypatch, hostile: str) -> None:
        from services import rsi_execution_policy as policy

        with pytest.raises(policy.RsiPolicyError):
            policy.resolve_model(hostile)

    @pytest.mark.parametrize(
        "hostile",
        [
            "code,gemini/x'; id",  # one bad entry poisons the roster
            "code,code,code,code,code,code,code,code,code,code,code,code,code,code,"
            "code,code,code,code,code,code,code,code,code,code,code,code,code,code,"
            "code,code,code,code,code",  # 33 entries, over the roster limit
            "code,,gemini/flash",  # empty entry
        ],
    )
    def test_a_hostile_roster_is_refused(self, monkeypatch, hostile: str) -> None:
        from services import rsi_execution_policy as policy

        with pytest.raises(policy.RsiPolicyError):
            policy.resolve_genome_roster(hostile)

    def test_a_valid_roster_is_canonicalized_not_echoed(self, monkeypatch) -> None:
        """What crosses is the parsed-and-rejoined form the grammar vouched
        for, so whitespace an entry carried cannot travel onward."""
        from services import rsi_execution_policy as policy

        assert policy.resolve_genome_roster(" code , gemini/gemini-2.5-flash ") == (
            "code,gemini/gemini-2.5-flash"
        )
        assert policy.resolve_model(" gemini/gemini-2.5-flash:free ") == (
            "gemini/gemini-2.5-flash:free"
        )

    def test_blank_identifiers_forward_as_nothing(self, monkeypatch) -> None:
        from services import rsi_execution_policy as policy

        assert policy.resolve_model(None) is None
        assert policy.resolve_model("") is None
        assert policy.resolve_genome_roster(None) == ""

    def test_a_missing_grammar_refuses_rather_than_forwards(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The grammar reaches this process by file path (maistro-rsi is
        deliberately not a backend dependency); when it cannot be found, a
        supplied identifier is REFUSED — forwarding an unvalidated model name
        to a container holding gateway credentials is the defect, absent
        validation tooling does not excuse it."""
        import sys

        from services import rsi_execution_policy as policy

        monkeypatch.setattr(policy, "_MODEL_GRAMMAR", [])
        monkeypatch.setattr(policy, "_model_grammar_path", lambda: None)
        monkeypatch.setitem(sys.modules, "maistro_rsi.model_identifiers", None)

        with pytest.raises(policy.RsiPolicyError, match="cannot be validated"):
            policy.resolve_model("gemini/gemini-2.5-flash")
        with pytest.raises(policy.RsiPolicyError, match="cannot be validated"):
            policy.resolve_genome_roster("code")

    def test_the_grammar_is_the_canonical_module_not_a_copy(self) -> None:
        """One authority: whatever module the loader binds must be the
        maistro_rsi grammar FILE itself, not a re-implementation that can
        drift from the wrapper's rules."""
        from services import rsi_execution_policy as policy

        grammar = policy._require_model_grammar()

        assert str(getattr(grammar, "__file__", "")).endswith(
            "maistro_rsi" + os.sep + "model_identifiers.py"
        )

    def test_the_grammar_loads_from_file_path_when_package_is_not_installed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """In the shipped Conductor runtime image (`packages/hive-conductor/`
        `Dockerfile`), `maistro_rsi` is not installed; `_model_grammar()` falls
        back to loading the canonical stdlib-only file via workspace layout or
        `RSI_MODEL_GRAMMAR_FILE`."""
        import shutil
        import sys

        from services import rsi_execution_policy as policy

        # Block package import so only the file-path loader can resolve it.
        monkeypatch.setitem(sys.modules, "maistro_rsi.model_identifiers", None)

        # 1. Workspace layout fallback (no env override).
        monkeypatch.delenv(policy._MODEL_GRAMMAR_ENV, raising=False)
        monkeypatch.setattr(policy, "_MODEL_GRAMMAR", [])
        assert policy.resolve_model("gemini/gemini-2.5-flash") == "gemini/gemini-2.5-flash"

        # 2. Explicit RSI_MODEL_GRAMMAR_FILE override (exact Dockerfile shape).
        canonical = Path(policy.__file__).resolve().parents[3] / (
            "maistro-rsi/src/maistro_rsi/model_identifiers.py"
        )
        shipped_copy = tmp_path / "maistro_rsi_grammar" / "model_identifiers.py"
        shipped_copy.parent.mkdir(parents=True)
        shutil.copy2(canonical, shipped_copy)

        monkeypatch.setenv(policy._MODEL_GRAMMAR_ENV, str(shipped_copy))
        monkeypatch.setattr(policy, "_MODEL_GRAMMAR", [])
        assert policy.resolve_genome_roster(" code , gemini/gemini-2.5-flash ") == (
            "code,gemini/gemini-2.5-flash"
        )
        with pytest.raises(policy.RsiPolicyError):
            policy.resolve_model("openrouter/model'; id")

        # 3. Missing env-override path refuses rather than silently falling back.
        monkeypatch.setenv(policy._MODEL_GRAMMAR_ENV, str(tmp_path / "absent.py"))
        monkeypatch.setattr(policy, "_MODEL_GRAMMAR", [])
        with pytest.raises(policy.RsiPolicyError, match="cannot be validated"):
            policy.resolve_model("gemini/gemini-2.5-flash")

    @pytest.fixture
    def started(self, monkeypatch: pytest.MonkeyPatch, rsi_activated) -> list:
        """The success-path harness, mirroring the route tests above: the
        containment gate's attestation is short-circuited so these tests
        exercise the grammar boundary, not the backend probe."""
        from services import rsi_execution_policy as policy
        from services.rsi import RunState, get_rsi_service

        monkeypatch.setattr(policy, "IN_PROCESS_ISOLATION_AVAILABLE", True)

        configs: list[dict] = []

        def _start(mode: str, config: dict) -> RunState:
            configs.append(config)
            return RunState(run_id="started", mode=mode, config=config)

        monkeypatch.setattr(get_rsi_service(), "start_run", _start)
        monkeypatch.setattr(type(get_rsi_service()), "available", property(lambda _self: True))
        return configs

    def test_the_route_refuses_a_hostile_model_before_anything_starts(
        self, admin_client, authorized_repo: Path, started: list, rsi_activated
    ) -> None:
        """HTTP-level: the #309 payload aimed at the dispatch path comes back
        as the same kind-only 400 as every other policy refusal."""
        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
                "model": "openrouter/model'; id",
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == "RsiPolicyError: run refused; see server logs"
        assert started == []

    def test_the_route_forwards_the_canonical_forms(
        self, admin_client, authorized_repo: Path, started: list, rsi_activated
    ) -> None:
        admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
                "model": "gemini/gemini-2.5-flash",
                "genome_models": "code, gemini/gemini-2.5-flash:free",
            },
        )

        assert started[0]["model"] == "gemini/gemini-2.5-flash"
        assert started[0]["genome_models"] == "code,gemini/gemini-2.5-flash:free"


class TestTheAuthorizedRootsComeFromConfiguration:
    def test_roots_are_read_from_the_setting_and_resolved(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        first = tmp_path / "a"
        second = tmp_path / "b"
        first.mkdir()
        second.mkdir()
        monkeypatch.setattr(
            policy,
            "_settings",
            lambda: SimpleNamespace(rsi_repo_roots=os.pathsep.join([str(first), str(second)])),
        )

        assert policy._authorized_roots() == (first.resolve(), second.resolve())

    def test_a_blank_entry_is_skipped_rather_than_becoming_the_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`Path("")` resolves to the working directory, which would authorize
        wherever the process happens to have been started."""
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        monkeypatch.setattr(
            policy,
            "_settings",
            lambda: SimpleNamespace(rsi_repo_roots=f"{os.pathsep}  {os.pathsep}{tmp_path}"),
        )

        assert policy._authorized_roots() == (tmp_path.resolve(),)

    def test_a_configured_root_that_does_not_exist_is_dropped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        monkeypatch.setattr(
            policy,
            "_settings",
            lambda: SimpleNamespace(rsi_repo_roots=str(tmp_path / "gone")),
        )

        assert policy._authorized_roots() == ()

    def test_an_empty_repo_path_is_refused_before_anything_is_resolved(self) -> None:
        from services import rsi_execution_policy as policy

        with pytest.raises(policy.RsiPolicyError, match="required"):
            policy.resolve_repo("   ")


class TestTheProfileOverlay:
    """Deployments test different things, so the built-ins cannot be the whole
    story -- but the extension point is a file on the server's disk, never a
    field in the request.
    """

    def _overlay(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        source = tmp_path / "profiles.json"
        source.write_text(content, encoding="utf-8")
        monkeypatch.setattr(
            policy,
            "_settings",
            lambda: SimpleNamespace(rsi_test_profiles_file=str(source)),
        )

    def test_an_operator_profile_joins_the_built_ins(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        self._overlay(tmp_path, monkeypatch, '{"house": ["python", "-m", "pytest", "house"]}')

        names = {p.name for p in policy.test_profiles()}
        assert "house" in names and "pytest" in names

    def test_an_unreadable_file_is_an_error_not_an_empty_overlay(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Falling back to the built-ins would present a smaller, differently
        named policy as if it were the configured one."""
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        monkeypatch.setattr(
            policy,
            "_settings",
            lambda: SimpleNamespace(rsi_test_profiles_file=str(tmp_path / "absent.json")),
        )

        with pytest.raises(policy.RsiPolicyError, match="could not be read"):
            policy.test_profiles()

    def test_malformed_json_is_an_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        self._overlay(tmp_path, monkeypatch, "{not json")

        with pytest.raises(policy.RsiPolicyError, match="could not be read"):
            policy.test_profiles()

    def test_a_file_that_is_not_an_object_is_an_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services import rsi_execution_policy as policy

        self._overlay(tmp_path, monkeypatch, '["python"]')

        with pytest.raises(policy.RsiPolicyError, match="name -> argv"):
            policy.test_profiles()

    @pytest.mark.parametrize("argv", ['"pytest -q"', "[]", "[1, 2]"])
    def test_a_profile_that_is_not_a_non_empty_list_of_strings_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: str
    ) -> None:
        """A string is the shape this whole change exists to remove; an empty
        list would run nothing and report it as a passing gate."""
        from services import rsi_execution_policy as policy

        self._overlay(tmp_path, monkeypatch, f'{{"bad": {argv}}}')

        with pytest.raises(policy.RsiPolicyError, match="non-empty list of strings"):
            policy.test_profiles()

    @pytest.mark.parametrize(
        "argv",
        ['["bash", "pytest"]', '["/bin/sh", "x"]', '["cmd.exe", "x"]', '["python", "-c", "x"]'],
    )
    def test_a_profile_that_smuggles_a_shell_back_in_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: str
    ) -> None:
        """`["bash", "-c", "..."]` is a well-formed argument vector that
        restores every property this module removed, behind a name that reads
        like policy."""
        from services import rsi_execution_policy as policy

        self._overlay(tmp_path, monkeypatch, f'{{"sneaky": {argv}}}')

        with pytest.raises(policy.RsiPolicyError):
            policy.test_profiles()

    def test_no_overlay_configured_leaves_the_built_ins_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from services import rsi_execution_policy as policy

        monkeypatch.setattr(policy, "_settings", lambda: SimpleNamespace(rsi_test_profiles_file=""))

        assert policy._overlay_profiles() == {}


class TestAValidRequestStartsARunWithTheResolvedPolicy:
    """The success path. Every test above asserts a refusal, and a route that
    refused *everything* would satisfy all of them -- so this is the one that
    proves the door still opens for a legitimate request, and that what goes
    through it is the policy's values rather than the caller's.
    """

    @pytest.fixture
    def started(self, monkeypatch: pytest.MonkeyPatch, rsi_activated) -> list[dict]:
        from services import rsi_execution_policy as policy
        from services.rsi import RunState, get_rsi_service

        monkeypatch.setattr(policy, "IN_PROCESS_ISOLATION_AVAILABLE", True)
        # rsi_activated: since the #552 activation slice, a green containment
        # probe alone does not start a run — the deployment must also have
        # recorded its activation contract. These are the success-path tests
        # for the REST of the gate, so they run with the contract on file.

        configs: list[dict] = []

        def _start(mode: str, config: dict) -> RunState:
            configs.append(config)
            return RunState(run_id="started", mode=mode, config=config)

        monkeypatch.setattr(get_rsi_service(), "start_run", _start)
        monkeypatch.setattr(type(get_rsi_service()), "available", property(lambda _self: True))
        return configs

    def test_the_run_starts(self, admin_client, authorized_repo: Path, started: list[dict]) -> None:
        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
            },
        )

        assert response.status_code == 200
        assert response.json()["run_id"] == "started"

    def test_the_service_receives_the_argv_and_never_a_command(
        self, admin_client, authorized_repo: Path, started: list[dict]
    ) -> None:
        admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
            },
        )

        config = started[0]
        assert config["test_argv"] == ["python", "-m", "pytest", "-q"]
        assert "test_command" not in config

    def test_the_resolved_path_is_forwarded_not_the_requested_string(
        self, admin_client, authorized_repo: Path, started: list[dict]
    ) -> None:
        """`resolve_repo` returns the realpath. Forwarding the raw string would
        hand the loop a path the containment check never actually approved."""
        admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": f"{authorized_repo}/.",
                "test_profile": "pytest",
            },
        )

        assert started[0]["repo_path"] == str(authorized_repo.resolve())

    def test_the_isolation_the_policy_attested_is_forwarded(
        self, admin_client, authorized_repo: Path, started: list[dict]
    ) -> None:
        from services import rsi_execution_policy as policy

        admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
            },
        )

        assert started[0]["isolation"] == policy.REQUIRED_ISOLATION

    def test_a_missing_repo_path_is_refused_before_any_policy_lookup(
        self, admin_client, started: list[dict]
    ) -> None:
        response = admin_client.post(
            "/v1/rsi/runs",
            json={"mode": "cleanup", "repo_path": "", "test_profile": "pytest"},
        )

        assert response.status_code == 400
        assert "requires repo_path" in response.json()["detail"]
        assert started == []


class TestTheCallerCannotAimTheLoopsWrites:
    """`repo_path` was not the only host path in the request. The loop WRITES
    to `work_root` and `report_dir`, and `export_promotions(..., clear=True)`
    DELETES `*.patch` and `manifest.json` under the export child -- so
    containing the repository while forwarding these verbatim left three doors
    open beside the one being shut.
    """

    @pytest.mark.parametrize("field", ["work_root", "report_dir", "export_dir"])
    def test_a_caller_supplied_output_directory_is_refused(
        self, admin_client, authorized_repo: Path, tmp_path: Path, field: str
    ) -> None:
        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
                field: str(tmp_path / "anywhere"),
            },
        )

        assert response.status_code == 400
        assert field in response.json()["detail"]

    def test_it_is_refused_rather_than_ignored(
        self, admin_client, authorized_repo: Path, tmp_path: Path
    ) -> None:
        """Silently substituting a different directory would mislead a caller
        who named one and then went looking for their reports there."""
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        response = admin_client.post(
            "/v1/rsi/runs",
            json={
                "mode": "cleanup",
                "repo_path": str(authorized_repo),
                "test_profile": "pytest",
                # A real directory the test owns, not a `/tmp` literal: bandit
                # flags the literal (B108) and the literal was never the point
                # -- what matters is that a caller-named directory is refused.
                "report_dir": str(elsewhere),
            },
        )

        assert response.status_code == 400
        assert list(elsewhere.iterdir()) == []

    def test_the_service_derives_them_under_its_own_working_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """And they are derived from the run id, so two runs cannot collide on
        the same reports directory."""
        from services import rsi_container_dispatch as dispatch

        monkeypatch.setattr(dispatch, "work_root", lambda: tmp_path)

        spec = dispatch.build_spec(
            run_id="derived",
            repo=tmp_path,
            test_argv=("python", "-m", "pytest"),
            cycles=1,
            agent_turns=6,
            model=None,
            objective="",
            targets=[],
            use_fitness=False,
            coverage_source=".",
            coverage_pytest_args="",
            scout=False,
            genome_models=[],
            roster_size=4,
        )

        assert "derived" in str(spec.report_dir)
        assert str(spec.report_dir).startswith(str(tmp_path))
        assert spec.report_dir.name == "reports"
