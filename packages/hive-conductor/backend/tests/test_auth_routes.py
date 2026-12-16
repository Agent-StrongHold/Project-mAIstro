class TestCapabilitySnapshot:
    def test_admin_role_is_effective_without_task_elevation(self, admin_client):
        body = admin_client.get("/v1/auth/capabilities").json()
        assert body["role"] == "admin"
        assert body["surfaces"]["rsi"]["effective"] is True
        assert body["capabilities"]["config.write"]["reason"] == "admin role"

    def test_zero_permission_user_gets_live_explainable_policy(self, authed_client):
        response = authed_client.get("/v1/auth/capabilities")
        assert response.status_code == 200
        body = response.json()
        assert response.headers["cache-control"] == "no-store"
        assert body["role"] == "user"
        from services.authorization import required_permission

        assert body["surfaces"]["settings"]["permission"] == required_permission(
            "PATCH", "/v1/settings"
        )
        assert body["surfaces"]["credentials"]["permission"] == required_permission(
            "PUT", "/v1/credentials"
        )
        assert body["surfaces"]["integrations"]["permission"] == required_permission(
            "POST", "/v1/mcp/servers"
        )
        assert body["surfaces"]["rsi"]["permission"] == required_permission("GET", "/v1/rsi/status")
        assert body["surfaces"]["rsi"]["permission"] == "rsi.execute"
        assert body["surfaces"]["rsi"]["effective"] is False
        assert body["capabilities"]["rsi.execute"]["reason"] == "permission not assigned"

    def test_assignment_and_task_elevation_change_effective_policy(
        self, admin_client, authed_client
    ):
        import stores
        from routes.auth import revoke_task_elevation

        assignment = admin_client.patch(
            "/v1/auth/users/user/permissions", json={"permissions": ["rsi.execute"]}
        )
        assert assignment.status_code == 200
        try:
            assigned = authed_client.get("/v1/auth/capabilities").json()
            assert assigned["capabilities"]["rsi.execute"]["assigned"] is True
            assert assigned["capabilities"]["rsi.execute"]["effective"] is False
            assert assigned["capabilities"]["rsi.execute"]["can_elevate"] is True

            elevated = authed_client.post(
                "/v1/auth/elevate",
                json={
                    "password": "testpass",
                    "permissions": ["rsi.execute"],
                    "task_id": "cap-test",
                },
            )
            assert elevated.status_code == 200, elevated.text
            live = authed_client.get("/v1/auth/capabilities").json()
            assert live["capabilities"]["rsi.execute"]["effective"] is True
            assert "cap-test" in live["elevated_tasks"]

            session_id = authed_client.cookies.get("hive_session")
            assert session_id is not None
            session = stores.sessions[str(session_id)]
            stores.sessions[str(session_id)] = {
                **session,
                "elevated_grant_expires": {"cap-test": "2000-01-01T00:00:00+00:00"},
            }
            expired = authed_client.get("/v1/auth/capabilities").json()
            assert expired["capabilities"]["rsi.execute"]["effective"] is False

            re_elevated = authed_client.post(
                "/v1/auth/elevate",
                json={
                    "password": "testpass",
                    "permissions": ["rsi.execute"],
                    "task_id": "cap-test",
                },
            )
            assert re_elevated.status_code == 200, re_elevated.text
            revoke_task_elevation(str(session_id), "cap-test")
            revoked = authed_client.get("/v1/auth/capabilities").json()
            assert revoked["capabilities"]["rsi.execute"]["effective"] is False
        finally:
            stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})


class TestElevationTtlOverride:
    """HIVE_ELEVATION_TTL_SECONDS may only shorten the elevation window.

    The authorization browser E2E drives a real grant to its expiry through
    this override; the clamp is the security property under test: no env
    value can make an elevation outlive the 15-minute default.
    """

    def test_default_ttl_is_15_minutes(self, monkeypatch):
        from routes.auth import _ELEVATION_TTL_SECONDS, _elevation_ttl_seconds

        monkeypatch.delenv("HIVE_ELEVATION_TTL_SECONDS", raising=False)
        assert _elevation_ttl_seconds() == _ELEVATION_TTL_SECONDS == 900

    def test_override_shortens_and_is_honored_by_elevate(self, monkeypatch, authed_client):
        import time
        from datetime import datetime

        from routes.auth import _elevation_ttl_seconds, revoke_task_elevation

        monkeypatch.setenv("HIVE_ELEVATION_TTL_SECONDS", "2")

        assert _elevation_ttl_seconds() == 2

        r = authed_client.post(
            "/v1/auth/elevate",
            json={"password": "testpass", "permissions": [], "task_id": "ttl-probe"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        session_id = str(authed_client.cookies.get("hive_session"))
        try:
            until = datetime.fromisoformat(body["elevated_until"])
            assert until.timestamp() <= time.time() + 2
            assert "2 seconds" in body["message"]
        finally:
            revoke_task_elevation(session_id, "ttl-probe")

    def test_override_cannot_extend_past_default(self, monkeypatch):
        from routes.auth import _ELEVATION_TTL_SECONDS, _elevation_ttl_seconds

        monkeypatch.setenv("HIVE_ELEVATION_TTL_SECONDS", "999999")
        assert _elevation_ttl_seconds() == _ELEVATION_TTL_SECONDS

    def test_garbage_override_falls_back_to_default(self, monkeypatch):
        from routes.auth import _ELEVATION_TTL_SECONDS, _elevation_ttl_seconds

        monkeypatch.setenv("HIVE_ELEVATION_TTL_SECONDS", "not-a-number")
        assert _elevation_ttl_seconds() == _ELEVATION_TTL_SECONDS


class TestPermissionAssignment:
    """The grant flow that makes harness.execute/rsi.execute obtainable.

    Codex P1 on #263: scoping /v1/rsi and /v1/harness without an assignment
    path made those features permanently 403 for the intended daily account —
    registration assigns permissions=[] and /elevate can only raise
    permissions the account already holds.
    """

    def test_admin_assigns_then_user_elevates_and_passes_the_scope_check(self, admin_client):
        import stores
        from middleware.auth import AuthMiddleware

        r = admin_client.patch(
            "/v1/auth/users/user/permissions",
            json={"permissions": ["rsi.execute"]},
        )
        assert r.status_code == 200
        assert r.json()["permissions"] == ["rsi.execute"]
        assert stores.users["user"].permissions == ["rsi.execute"]

        # The assigned-but-not-elevated state must NOT satisfy the middleware
        # check (elevation is task-scoped by design)...
        mw = AuthMiddleware(app=None)
        assigned_only = {"role": "user", "permissions": ["rsi.execute"], "elevated_permissions": []}
        assert mw._check_permission(assigned_only, "rsi.execute") is False

        # ...and the assigned+elevated state must satisfy it.
        elevated = {
            "role": "user",
            "permissions": ["rsi.execute"],
            "elevated_permissions": ["rsi.execute"],
        }
        assert mw._check_permission(elevated, "rsi.execute") is True

        # Restore for other tests (session-scoped store).
        stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})

    def test_non_admin_cannot_assign_permissions(self, authed_client):
        r = authed_client.patch(
            "/v1/auth/users/user/permissions",
            json={"permissions": ["rsi.execute"]},
        )
        assert r.status_code == 403

    def test_unknown_user_is_404(self, admin_client):
        r = admin_client.patch(
            "/v1/auth/users/ghost/permissions",
            json={"permissions": ["rsi.execute"]},
        )
        assert r.status_code == 404


class TestTaskScopedElevation:
    """Regression suite for #1239: task-scoped elevation never flattens to
    session-wide indefinite privilege."""

    @staticmethod
    def _seed_mission(mission_id: str, owner_id: str, status: str = "running") -> None:
        from datetime import UTC, datetime

        import stores
        from models.schemas import Mission

        now = datetime.now(UTC)
        stores.missions[mission_id] = Mission(
            id=mission_id,
            user_id=owner_id,
            name=f"Mission {mission_id}",
            description="Task-scoped elevation test",
            status=status,
            priority="medium",
            created_at=now,
            updated_at=now,
            progress=0.0,
            steps_total=1,
            steps_completed=0,
            assigned_agents=[],
            tags=[],
            metadata={},
        )

    def test_canonical_task_grant_authorizes_only_named_task_and_permissions(
        self, admin_client, authed_client
    ):
        import stores
        from routes.auth import revoke_task_elevation_for_task

        assert (
            admin_client.patch(
                "/v1/auth/users/user/permissions",
                json={"permissions": ["dags.write", "config.write"]},
            ).status_code
            == 200
        )
        self._seed_mission("task-A-1239", "user", status="running")
        self._seed_mission("task-B-1239", "user", status="running")
        self._seed_mission("task-foreign-1239", "other-user", status="running")

        try:
            elevate = authed_client.post(
                "/v1/auth/elevate",
                json={
                    "password": "testpass",
                    "permissions": ["dags.write"],
                    "task_id": "task-A-1239",
                },
            )
            assert elevate.status_code == 200, elevate.text
            assert elevate.json()["task_bound"] is True

            # Canonical task-bound grant must NOT flatten into session-wide permissions.
            whoami = authed_client.get("/v1/auth/whoami").json()["user"]
            assert "dags.write" not in whoami["elevated_permissions"]
            assert whoami["elevated_task_grants"]["task-A-1239"] == ["dags.write"]

            # Matching task via header or query clears middleware for dags.write.
            ok_header = authed_client.get("/v1/hitl/pending", headers={"X-Task-Id": "task-A-1239"})
            assert ok_header.status_code != 403, ok_header.text
            ok_query = authed_client.get("/v1/hitl/pending?task_id=task-A-1239")
            assert ok_query.status_code != 403, ok_query.text

            # Task B, missing task id, fabricated id, foreign task, blank id,
            # conflicting selectors, and ungranted permission all fail closed (403).
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "task-B-1239"}
                ).status_code
                == 403
            )
            assert authed_client.get("/v1/hitl/pending").status_code == 403
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "fabricated-task-id"}
                ).status_code
                == 403
            )
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "task-foreign-1239"}
                ).status_code
                == 403
            )
            assert (
                authed_client.get("/v1/hitl/pending", headers={"X-Task-Id": "   "}).status_code
                == 403
            )
            assert (
                authed_client.get(
                    "/v1/hitl/pending?task_id=task-B-1239",
                    headers={"X-Task-Id": "task-A-1239"},
                ).status_code
                == 403
            )
            # config.write is assigned to the user, but NOT granted to task-A-1239.
            assert (
                authed_client.patch(
                    "/v1/settings",
                    json={"default_model": "noop"},
                    headers={"X-Task-Id": "task-A-1239"},
                ).status_code
                == 403
            )

            # Ordinary non-elevated reads retain existing behavior.
            assert authed_client.get("/v1/tasks").status_code == 200

            # Audit trail records actor, task, and refusal without secret material.
            denials = [
                entry
                for entry in stores.audit_log.values()
                if isinstance(entry, dict) and entry.get("action") == "elevation_scope_denied"
            ]
            assert any(entry.get("target") == "task-B-1239" for entry in denials)
            assert all("testpass" not in str(entry) for entry in denials)
        finally:
            revoke_task_elevation_for_task("task-A-1239")
            for mid in ("task-A-1239", "task-B-1239", "task-foreign-1239"):
                stores.missions.pop(mid, None)
            stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})

    def test_elevate_refuses_foreign_terminal_and_blank_task_ids(self, admin_client, authed_client):
        import stores

        assert (
            admin_client.patch(
                "/v1/auth/users/user/permissions", json={"permissions": ["dags.write"]}
            ).status_code
            == 200
        )
        self._seed_mission("foreign-elev-1239", "other-user", status="running")
        self._seed_mission("done-elev-1239", "user", status="completed")

        try:
            blank = authed_client.post(
                "/v1/auth/elevate",
                json={"password": "testpass", "permissions": ["dags.write"], "task_id": "   "},
            )
            assert blank.status_code == 422

            foreign = authed_client.post(
                "/v1/auth/elevate",
                json={
                    "password": "testpass",
                    "permissions": ["dags.write"],
                    "task_id": "foreign-elev-1239",
                },
            )
            assert foreign.status_code == 403

            terminal = authed_client.post(
                "/v1/auth/elevate",
                json={
                    "password": "testpass",
                    "permissions": ["dags.write"],
                    "task_id": "done-elev-1239",
                },
            )
            assert terminal.status_code == 403
        finally:
            for mid in ("foreign-elev-1239", "done-elev-1239"):
                stores.missions.pop(mid, None)
            stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})

    def test_terminal_task_transition_and_deletion_revoke_elevation_immediately(
        self, admin_client, authed_client
    ):
        import stores
        from routes.auth import revoke_task_elevation_for_task

        assert (
            admin_client.patch(
                "/v1/auth/users/user/permissions", json={"permissions": ["dags.write"]}
            ).status_code
            == 200
        )
        self._seed_mission("lifecycle-complete-1239", "user", status="running")
        self._seed_mission("lifecycle-delete-1239", "user", status="running")

        try:
            for mid in ("lifecycle-complete-1239", "lifecycle-delete-1239"):
                resp = authed_client.post(
                    "/v1/auth/elevate",
                    json={"password": "testpass", "permissions": ["dags.write"], "task_id": mid},
                )
                assert resp.status_code == 200, resp.text
                assert (
                    authed_client.get("/v1/hitl/pending", headers={"X-Task-Id": mid}).status_code
                    != 403
                )

            # Completing a task immediately invalidates its elevation grant.
            done = authed_client.patch(
                "/v1/tasks/lifecycle-complete-1239/status", json={"status": "completed"}
            )
            assert done.status_code == 200, done.text
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "lifecycle-complete-1239"}
                ).status_code
                == 403
            )

            # Deleting a task immediately invalidates its elevation grant.
            deleted = authed_client.delete("/v1/tasks/lifecycle-delete-1239")
            assert deleted.status_code == 204, deleted.text
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "lifecycle-delete-1239"}
                ).status_code
                == 403
            )
        finally:
            for mid in ("lifecycle-complete-1239", "lifecycle-delete-1239"):
                revoke_task_elevation_for_task(mid)
                stores.missions.pop(mid, None)
            stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})

    def test_missing_expiry_and_expired_ttl_fail_closed(self, admin_client, authed_client):
        import stores
        from routes.auth import revoke_task_elevation_for_task

        assert (
            admin_client.patch(
                "/v1/auth/users/user/permissions", json={"permissions": ["dags.write"]}
            ).status_code
            == 200
        )
        session_id = str(authed_client.cookies.get("hive_session"))
        try:
            # A grant with no expiry entry must fail closed (never indefinite privilege).
            sess = stores.sessions[session_id]
            stores.sessions[session_id] = {
                **sess,
                "elevated_grants": {"no-expiry-1239": ["dags.write"]},
                "elevated_grant_expires": {},
            }
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "no-expiry-1239"}
                ).status_code
                == 403
            )
            assert authed_client.get("/v1/hitl/pending").status_code == 403

            # Expired TTL fails closed.
            stores.sessions[session_id] = {
                **sess,
                "elevated_grants": {"expired-1239": ["dags.write"]},
                "elevated_grant_expires": {"expired-1239": "2000-01-01T00:00:00+00:00"},
            }
            assert (
                authed_client.get(
                    "/v1/hitl/pending", headers={"X-Task-Id": "expired-1239"}
                ).status_code
                == 403
            )
        finally:
            revoke_task_elevation_for_task("no-expiry-1239")
            revoke_task_elevation_for_task("expired-1239")
            stores.users["user"] = stores.users["user"].model_copy(update={"permissions": []})

    def test_task_elevation_edge_cases_and_revocation_guard(self, monkeypatch, caplog):
        from datetime import UTC, datetime
        from types import SimpleNamespace

        import middleware.auth as auth_mw
        import routes.auth as auth_routes
        import routes.missions as missions_routes
        import services.authorization as authz_service
        from starlette.requests import Request

        # middleware.auth._extract_task_selector covers blank query param and path selectors.
        mw = auth_mw.AuthMiddleware(app=lambda s, r, se: None)  # type: ignore[arg-type]

        def _req(path: str, query: bytes = b"") -> Request:
            return Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": path,
                    "query_string": query,
                    "headers": [],
                }
            )

        assert mw._extract_task_selector(_req("/v1/hitl/pending", b"task_id=")) == (
            True,
            None,
            "empty_task_id",
        )
        assert mw._extract_task_selector(_req("/v1/tasks/task-abc")) == (
            True,
            "task-abc",
            None,
        )
        assert mw._extract_task_selector(_req("/v1/tasks/ ")) == (
            True,
            None,
            "empty_task_id",
        )

        # services.authorization.has_permission handles blank and scoped task_id on dict principals.
        user_dict = {
            "id": "u1",
            "role": "user",
            "permissions": ["dags.write"],
            "elevated_permissions": ["dags.write"],
            "elevated_task_grants": {"t1": ["dags.write"]},
        }
        assert authz_service.principal_has_permission(user_dict, "dags.write", task_id="") is False
        assert authz_service.principal_has_permission(user_dict, "dags.write", task_id="t1") is True
        assert (
            authz_service.principal_has_permission(user_dict, "dags.write", task_id="t2") is False
        )

        # routes.missions._revoke_task_elevation logs warning without raising on store failure.
        def _boom(_task_id: str) -> None:
            raise RuntimeError("session store offline")

        monkeypatch.setattr(auth_routes, "revoke_task_elevation_for_task", _boom)
        with caplog.at_level("WARNING"):
            missions_routes._revoke_task_elevation(_req("/v1/tasks/t1"), "t1")
        assert "Failed to revoke task elevation" in caplog.text

        # routes.auth helpers: malformed metadata/grants, naive/malformed expiry, task lookup, verify_task_elevation.
        now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        assert auth_routes._grant_meta({"elevated_grant_meta": "bad"}) == {}
        assert auth_routes._grant_is_unexpired({"t1": "not-a-date"}, "t1", now) is False
        assert auth_routes._grant_is_unexpired({"t1": "2099-01-01T00:00:00"}, "t1", now) is True
        assert auth_routes._active_grants({"elevated_grants": "bad"}) == ({}, {})

        # _lookup_canonical_task exercises engine backend hit + lookup exception handling.
        fake_engine = SimpleNamespace(
            _backend=object(),
            get_task=lambda tid: (
                SimpleNamespace(user_id="owner-1", mission_status="completed")
                if tid == "eng-done"
                else SimpleNamespace(user_id="other-owner", mission_status="running")
                if tid == "eng-foreign"
                else None
            ),
        )
        monkeypatch.setattr(auth_routes, "get_engine", lambda: fake_engine)

        def _raising_lookup(_tid: str) -> None:
            raise RuntimeError("lookup failure")

        monkeypatch.setattr(auth_routes, "_TASK_AUTHORITY_LOOKUPS", [_raising_lookup])
        assert auth_routes._lookup_canonical_task("eng-done") == (True, "owner-1", "completed")
        assert auth_routes._lookup_canonical_task("missing-task") == (False, None, None)

        # _resolve_active_task_meta fails closed on missing bound task, terminal task, and foreign owner.
        assert (
            auth_routes._resolve_active_task_meta(
                "missing-task", {"task_bound": True}, user_id="owner-1", is_admin=False
            )
            is None
        )
        assert (
            auth_routes._resolve_active_task_meta("eng-done", {}, user_id="owner-1", is_admin=False)
            is None
        )
        assert (
            auth_routes._resolve_active_task_meta(
                "eng-foreign", {}, user_id="owner-1", is_admin=False
            )
            is None
        )

        # verify_task_elevation covers invalid task_id, admin, unassigned perm, terminal/foreign/missing task.
        assert auth_routes.verify_task_elevation(user_dict, " ", "dags.write") == (
            False,
            "invalid_task_id",
        )
        assert auth_routes.verify_task_elevation({"role": "admin"}, "t1", "dags.write") == (
            True,
            "admin",
        )
        assert auth_routes.verify_task_elevation(user_dict, "t1", "other.perm") == (
            False,
            "permission_not_assigned",
        )
        rich_user = {
            "id": "owner-1",
            "role": "user",
            "permissions": ["dags.write"],
            "elevated_task_grants": {
                "eng-done": ["dags.write"],
                "eng-foreign": ["dags.write"],
                "missing-task": ["dags.write"],
            },
            "elevated_task_bound": ["missing-task"],
        }
        assert auth_routes.verify_task_elevation(rich_user, "eng-done", "dags.write") == (
            False,
            "terminal_task",
        )
        assert auth_routes.verify_task_elevation(rich_user, "eng-foreign", "dags.write") == (
            False,
            "foreign_task",
        )
        assert auth_routes.verify_task_elevation(rich_user, "missing-task", "dags.write") == (
            False,
            "task_missing",
        )
