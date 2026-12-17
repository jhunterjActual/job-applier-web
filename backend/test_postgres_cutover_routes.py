"""Shared-route qualification against disposable PostgreSQL.

Set CAREERTRELLIS_POSTGRES_TEST_ADMIN_URL to an isolated PostgreSQL 18 server.
The integration class reuses the reviewed disposable-role harness, exercises
both synthetic owners, and skips without that explicit test URL.
"""

from __future__ import annotations

import base64
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import unittest
from unittest.mock import Mock, patch

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import app as app_module
import discovery_repository as discovery_repository_module
from discovery_repository import PostgreSQLDiscoveryRepository
import generated_material_repository as generated_material_module
from local_users import AuthorizedLocalUser
import object_store as object_store_module
import postgres_database as postgres_database_module
import provider_secrets as provider_secrets_module
import stored_objects as stored_objects_module
import test_postgres_rls as postgres_harness
from provider_secrets import SHARED_SECRET_STORE
from web_auth import SESSION_COOKIE_NAME, SessionAuthentication


# Every API route is assigned to one reviewed shared-host policy. This inventory
# makes a new route fail the qualification suite until its authority boundary is
# explicit; the disposable integration test below exercises each repository
# family without attempting destructive or external-provider mutations. Routes
# whose stable public shape is empty in this fixture are dispatch/no-SQLite
# smoke evidence; owner-distinct assertions below cover the private payloads.
SHARED_ROUTE_POLICIES: dict[str, set[tuple[str, str]]] = {
    "public-maintenance-notice": {("GET", "/api/maintenance-notice")},
    "session-and-build": {
        ("GET", "/api/session"),
        ("GET", "/api/version"),
    },
    "private-objects": {
        ("GET", "/api/private-objects/{object_id}"),
    },
    "profile-and-resumes": {
        ("GET", "/api/profile"),
        ("POST", "/api/profile"),
        ("GET", "/api/base-resumes"),
        ("GET", "/api/base-resumes/{resume_id}"),
        ("POST", "/api/base-resumes/{resume_id}/activate"),
        ("GET", "/api/base-resumes/{resume_id}/versions"),
        ("GET", "/api/base-resumes/{resume_id}/versions/{version_number}"),
        ("POST", "/api/base-resumes/{resume_id}/versions/{version_number}/restore"),
        ("DELETE", "/api/base-resumes/{resume_id}"),
    },
    "provider-context": {
        ("PUT", "/api/profile/secrets"),
        ("GET", "/api/sources/status"),
        ("PUT", "/api/sources/secrets"),
        ("POST", "/api/profile/ai-provider/validate"),
        ("POST", "/api/profile/maps-provider/validate"),
        ("POST", "/api/profile/upload-resume"),
    },
    "search-runs": {
        ("GET", "/api/operations/{operation_id}/status"),
        ("POST", "/api/operations/{operation_id}/cancel"),
        ("GET", "/api/jobs/status"),
        ("POST", "/api/jobs/search"),
        ("POST", "/api/jobs/search/plan"),
        ("POST", "/api/jobs/search/cancel"),
    },
    "discovery": {
        ("GET", "/api/jobs"),
        ("POST", "/api/jobs/import/preview"),
        ("POST", "/api/jobs/import"),
        ("GET", "/api/job-suppressions"),
        ("DELETE", "/api/job-suppressions/{suppression_id}"),
        ("DELETE", "/api/job-suppressions"),
        ("GET", "/api/source-diagnostics"),
        ("GET", "/api/source-diagnostics/export"),
        ("GET", "/api/source-diagnostics/maintainer-report"),
        ("DELETE", "/api/source-diagnostics"),
        ("GET", "/api/saved-searches"),
        ("GET", "/api/saved-searches/due"),
        ("DELETE", "/api/saved-searches/{search_id}"),
    },
    "job-writes": {
        ("PATCH", "/api/jobs/{job_id}/lifecycle"),
        ("POST", "/api/jobs/{job_id}/lifecycle/undo"),
        ("POST", "/api/jobs/{job_id}/verify"),
    },
    "retention": {
        ("GET", "/api/jobs/cleanup-preview"),
        ("POST", "/api/jobs/cleanup"),
        ("DELETE", "/api/jobs/{job_id}"),
    },
    "portable-data-policy": {
        ("GET", "/api/data-export"),
        ("POST", "/api/account/erasure"),
        ("POST", "/api/full-backup"),
        ("POST", "/api/full-backup/restore"),
    },
    "generated-materials": {
        ("POST", "/api/jobs/{job_id}/tailor"),
        ("GET", "/api/jobs/{job_id}/tailored"),
        ("PATCH", "/api/jobs/{job_id}/tailored"),
        ("GET", "/api/jobs/{job_id}/materials/resume"),
        ("GET", "/api/jobs/{job_id}/materials/resume.docx"),
        ("GET", "/api/jobs/{job_id}/materials/cover-letter"),
        ("GET", "/api/jobs/{job_id}/materials/cover-letter.pdf"),
        ("GET", "/api/jobs/{job_id}/apply-manually"),
    },
    "application-workspace": {
        ("GET", "/api/jobs/{job_id}/interview-prep"),
        ("PUT", "/api/jobs/{job_id}/interview-prep"),
        ("POST", "/api/jobs/{job_id}/interview-prep/generate"),
        ("GET", "/api/jobs/{job_id}/engagements"),
        ("POST", "/api/jobs/{job_id}/engagements"),
        ("PUT", "/api/jobs/{job_id}/engagements/{engagement_id}"),
        ("DELETE", "/api/jobs/{job_id}/engagements/{engagement_id}"),
    },
    "application-reads": {
        ("GET", "/api/applications"),
        ("GET", "/api/application-insights"),
    },
}


class SharedRoutePolicyInventoryTests(unittest.TestCase):
    def test_every_api_route_has_one_shared_host_policy(self) -> None:
        classified = [
            route
            for routes in SHARED_ROUTE_POLICIES.values()
            for route in routes
        ]
        self.assertEqual(len(classified), len(set(classified)))
        actual = {
            (method, route.path)
            for route in app_module.app.routes
            if isinstance(route, APIRoute) and route.path.startswith("/api/")
            for method in route.methods
        }
        self.assertEqual(actual, set(classified))


class SearchPlanRoutePolicyTests(unittest.TestCase):
    """Exercise HTTP authentication and pure planning without a database fixture."""

    def setUp(self) -> None:
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(app_module.signup_http, "enabled", return_value=False))
        self.stack.enter_context(patch.object(app_module, "get_auth_configuration", return_value=Mock()))
        self.stack.enter_context(patch.object(app_module, "check_postgres_ready"))
        self.stack.enter_context(patch.object(app_module, "data_store_kind", return_value=app_module.SHARED_DATA_STORE))
        self.authentication = self.stack.enter_context(patch.object(
            app_module, "authenticate_session", return_value=SessionAuthentication(status="unauthenticated")
        ))
        self.authorization = self.stack.enter_context(patch.object(app_module, "authorized_local_user"))
        self.forbidden = []
        for name in ("get_db_connection", "runtime_profile_repository",
                     "runtime_search_run_repository", "runtime_discovery_repository",
                     "settings_from_profile", "current_provider_secret_configured"):
            self.forbidden.append(self.stack.enter_context(patch.object(
                app_module, name, side_effect=AssertionError(f"Planning must not call {name}")
            )))
        for target in ("discovery_sources.collect", "searcher.run_job_search_and_matching",
                       "searcher.extract_search_keywords_from_resume"):
            self.forbidden.append(self.stack.enter_context(patch(
                target, side_effect=AssertionError(f"Planning must not call {target}")
            )))
        self.client = TestClient(app_module.app, base_url="http://localhost")
        self.addCleanup(self.client.close)
        self.payload = {"keywords": "Data Engineer; Software Engineer - Data",
                        "title_alternatives": True, "location": "US remote"}

    def assert_no_work(self) -> None:
        for forbidden in self.forbidden:
            forbidden.assert_not_called()

    def authenticate(self, owner: int) -> None:
        self.authentication.return_value = SessionAuthentication(
            status="authenticated", workos_user_id=f"synthetic-{owner}", session_id=f"session-{owner}"
        )
        self.authorization.return_value = AuthorizedLocalUser(id=owner, role="user")

    def test_missing_session_rejected_before_planning_or_stores(self) -> None:
        with patch.object(app_module, "title_plan", side_effect=AssertionError("No unauthenticated plan")) as plan:
            response = self.client.post("/api/jobs/search/plan", json=self.payload)
        self.assertEqual(401, response.status_code, response.text)
        plan.assert_not_called()
        self.authorization.assert_not_called()
        self.assert_no_work()

    def test_two_authenticated_owners_get_only_submitted_plan_without_work(self) -> None:
        expected = {"mode": "manual", "titles": ["Data Engineer", "Software Engineer - Data"],
                    "max_titles": 3, "software_alias": False}
        for owner in (101, 202):
            with self.subTest(owner=owner):
                self.authenticate(owner)
                response = self.client.post("/api/jobs/search/plan", json={
                    **self.payload, "save_search": True, "saved_search_id": 7,
                })
                self.assertEqual(200, response.status_code, response.text)
                self.assertEqual(expected, response.json())
        self.assert_no_work()

    def test_cover_pdf_missing_session_stops_before_materials_or_renderer(self) -> None:
        with (
            patch.object(app_module, "_application_materials") as materials,
            patch.object(app_module, "generate_cover_letter_pdf") as renderer,
        ):
            response = self.client.get("/api/jobs/1/materials/cover-letter.pdf")
        self.assertEqual(401, response.status_code)
        materials.assert_not_called()
        renderer.assert_not_called()
        self.authorization.assert_not_called()

    def test_invalid_alternatives_rejected_without_work(self) -> None:
        self.authenticate(101)
        response = self.client.post("/api/jobs/search/plan", json={
            **self.payload, "keywords": "A;B;C;D",
        })
        self.assertEqual(422, response.status_code, response.text)
        self.assert_no_work()

class PostgreSQLCutoverRouteQualificationTests(unittest.TestCase):
    """Read-only route qualification; destructive flows retain focused suites."""

    @classmethod
    def setUpClass(cls) -> None:
        harness = postgres_harness.PostgreSQLTenantIsolationTests
        harness.setUpClass()
        cls._harness = harness
        cls.admin_engine = harness.admin_engine
        cls.runtime_engine = harness.runtime_engine
        cls.runtime_url = harness._role_url(
            postgres_harness.RUNTIME_ROLE,
            postgres_harness.RUNTIME_PASSWORD,
        ).render_as_string(hide_password=False)

    @classmethod
    def tearDownClass(cls) -> None:
        postgres_database_module.dispose_postgres_engines()
        cls._harness.tearDownClass()

    def setUp(self) -> None:
        postgres_harness.PostgreSQLTenantIsolationTests.setUp(self)
        self.sqlite_fallback = Mock(
            side_effect=AssertionError("shared route attempted a SQLite fallback")
        )
        self.object_keyring = object_store_module.ObjectKeyring(
            active_key_id="route-test-kek",
            keys={"route-test-kek": b"r" * 32},
        )
        encoded_keyring = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "route-test-kek": base64.urlsafe_b64encode(b"r" * 32).decode("ascii")
                },
                separators=(",", ":"),
            ).encode("utf-8")
        ).decode("ascii")
        self.environment = patch.dict(
            os.environ,
            {
                "CAREERTRELLIS_ENVIRONMENT": "staging",
                "CAREERTRELLIS_ALLOWED_HOSTS": "shared.example.test",
                "CAREERTRELLIS_TRUSTED_PROXY_TOKEN": "p" * 40,
                "CAREERTRELLIS_DATA_STORE": "postgres",
                "CAREERTRELLIS_DATABASE_URL": self.runtime_url,
                "CAREERTRELLIS_PROVIDER_SECRET_STORE": SHARED_SECRET_STORE,
                "CAREERTRELLIS_PROVIDER_SECRET_ACTIVE_KEY_ID": "route-test-kek",
                "CAREERTRELLIS_PROVIDER_SECRET_KEYRING_B64": encoded_keyring,
                "CAREERTRELLIS_OBJECT_STORE": "r2_encrypted",
                "CAREERTRELLIS_OBJECT_STORE_ACTIVE_KEY_ID": "route-test-kek",
                "CAREERTRELLIS_OBJECT_STORE_KEYRING_B64": encoded_keyring,
            },
            clear=False,
        )
        self.environment.start()
        postgres_database_module.dispose_postgres_engines()

        self.object_backend = object_store_module.InMemoryObjectBackend()
        self._seed_applications_and_objects()
        owner_by_identity = {
            "user_tenant_one": self.user_one,
            "user_tenant_two": self.user_two,
        }

        def authenticate(_settings: object, sealed_session: str) -> SessionAuthentication:
            if sealed_session not in owner_by_identity:
                return SessionAuthentication(status="unauthenticated")
            return SessionAuthentication(
                status="authenticated",
                workos_user_id=sealed_session,
                session_id=f"session-{sealed_session}",
            )

        def authorize(
            identity: str, _expected_owner: str, *, touch: bool = False
        ) -> AuthorizedLocalUser | None:
            del touch
            owner_id = owner_by_identity.get(identity)
            if owner_id is None:
                return None
            return AuthorizedLocalUser(
                id=owner_id,
                role="owner" if identity == "user_tenant_one" else "user",
            )

        self.patchers = [
            patch.object(app_module, "get_auth_configuration", return_value=Mock()),
            patch.object(app_module, "authenticate_session", side_effect=authenticate),
            patch.object(
                app_module,
                "authorized_local_user",
                side_effect=authorize,
            ),
            patch.object(app_module, "get_db_connection", self.sqlite_fallback),
            patch.object(app_module, "provider_secret_store_kind", return_value=SHARED_SECRET_STORE),
            patch.object(provider_secrets_module, "provider_secret_store_kind", return_value=SHARED_SECRET_STORE),
            patch.object(app_module, "current_provider_secret_configured", return_value=False),
            patch.object(app_module, "provider_key_configured", return_value=False),
            patch.object(app_module, "maps_provider_ready", return_value=False),
            patch.object(
                generated_material_module,
                "runtime_object_backend",
                return_value=self.object_backend,
            ),
            patch.object(
                stored_objects_module,
                "runtime_object_backend",
                return_value=self.object_backend,
            ),
        ]
        for patcher in self.patchers:
            patcher.start()
        self.client = TestClient(
            app_module.app,
            base_url="https://shared.example.test",
            headers={app_module.TRUSTED_PROXY_TOKEN_HEADER: "p" * 40},
        )

    def tearDown(self) -> None:
        self.client.close()
        for patcher in reversed(self.patchers):
            patcher.stop()
        postgres_database_module.dispose_postgres_engines()
        self.environment.stop()

    def _seed_applications_and_objects(self) -> None:
        self.objects: dict[int, object_store_module.EncryptedStagedObject] = {}
        for owner_user_id in (self.user_one, self.user_two):
            staged = object_store_module.stage_object(
                self.object_backend,
                owner_user_id,
                f"Private material for owner {owner_user_id}".encode("utf-8"),
                "text/plain",
                keyring=self.object_keyring,
            )
            self.objects[owner_user_id] = staged
        self.resume_ids: dict[int, int] = {}
        with self.admin_engine.begin() as connection:
            for owner_user_id, job_id in (
                (self.user_one, self.job_one),
                (self.user_two, self.job_two),
            ):
                owner_label = "One" if owner_user_id == self.user_one else "Two"
                resume_id = connection.scalar(
                    text(
                        """INSERT INTO careertrellis.base_resumes
                           (owner_user_id, name, resume_mode, content)
                           VALUES (:owner, :name, 'general_professional', :content)
                           RETURNING id"""
                    ),
                    {
                        "owner": owner_user_id,
                        "name": f"Tenant {owner_label} Resume",
                        "content": f"Private resume content for tenant {owner_label}",
                    },
                )
                self.resume_ids[owner_user_id] = int(resume_id)
                connection.execute(
                    text(
                        """INSERT INTO careertrellis.base_resume_versions
                           (owner_user_id, base_resume_id, version_number, name,
                            resume_mode, content)
                           VALUES (:owner, :resume, 1, :name,
                                   'general_professional', :content)"""
                    ),
                    {
                        "owner": owner_user_id,
                        "resume": resume_id,
                        "name": f"Tenant {owner_label} Resume",
                        "content": f"Private resume content for tenant {owner_label}",
                    },
                )
                connection.execute(
                    text(
                        """UPDATE careertrellis.profiles
                           SET active_base_resume_id=:resume
                           WHERE owner_user_id=:owner"""
                    ),
                    {"resume": resume_id, "owner": owner_user_id},
                )
                staged = self.objects[owner_user_id]
                metadata = staged.metadata
                connection.execute(
                    text(
                        """INSERT INTO careertrellis.stored_objects
                           (id, owner_user_id, object_key, content_type,
                            plaintext_size, sha256, wrapped_data_key)
                           VALUES (:id, :owner, :key, :content_type,
                                   :size, :sha256, :wrapped)"""
                    ),
                    {
                        "id": metadata.id,
                        "owner": owner_user_id,
                        "key": metadata.object_key,
                        "content_type": metadata.content_type,
                        "size": metadata.size_bytes,
                        "sha256": bytes.fromhex(metadata.sha256),
                        "wrapped": metadata.wrapped_data_key,
                    },
                )
                connection.execute(
                    text(
                        """INSERT INTO careertrellis.applications
                           (owner_user_id, job_id, company, position, status,
                            tailored_resume_text, cover_letter,
                            cover_letter_object_id, interview_prep,
                            base_resume_id, base_resume_name, base_resume_version)
                           VALUES (:owner, :job, :company, :position, :status,
                                   'Synthetic resume', 'Synthetic letter',
                                   :object_id, 'Synthetic interview notes',
                                   :resume, :resume_name, 1)"""
                    ),
                    {
                        "owner": owner_user_id,
                        "job": job_id,
                        "company": f"Tenant {owner_user_id}",
                        "position": "Synthetic Role",
                        "status": "interview" if owner_user_id == self.user_one else "rejected",
                        "object_id": metadata.id,
                        "resume": resume_id,
                        "resume_name": f"Tenant {owner_label} Resume",
                    },
                )

    def _get(self, identity: str, path: str):
        return self.client.get(
            path,
            cookies={SESSION_COOKIE_NAME: identity},
            follow_redirects=False,
        )

    def test_representative_routes_use_postgres_for_both_owners(self) -> None:
        representative_paths = (
            "/api/session",
            "/api/profile",
            "/api/base-resumes",
            "/api/jobs",
            "/api/jobs/cleanup-preview",
            "/api/job-suppressions",
            "/api/jobs/status",
            "/api/sources/status",
            "/api/source-diagnostics",
            "/api/source-diagnostics/export",
            "/api/source-diagnostics/maintainer-report",
            "/api/saved-searches",
            "/api/saved-searches/due",
            "/api/applications",
            "/api/application-insights",
            "/api/data-export",
        )
        for identity in ("user_tenant_one", "user_tenant_two"):
            for path in representative_paths:
                with self.subTest(identity=identity, path=path):
                    response = self._get(identity, path)
                    self.assertEqual(200, response.status_code, response.text)

        owner_one_jobs = self._get("user_tenant_one", "/api/jobs").json()
        owner_two_jobs = self._get("user_tenant_two", "/api/jobs").json()
        self.assertEqual([self.job_one], [row["id"] for row in owner_one_jobs])
        self.assertEqual([self.job_two], [row["id"] for row in owner_two_jobs])
        self.assertEqual("Tenant One", self._get("user_tenant_one", "/api/profile").json()["name"])
        self.assertEqual("Tenant Two", self._get("user_tenant_two", "/api/profile").json()["name"])

        owner_one_resumes = self._get("user_tenant_one", "/api/base-resumes").json()
        owner_two_resumes = self._get("user_tenant_two", "/api/base-resumes").json()
        self.assertEqual(
            ["Tenant One Resume"],
            [row["name"] for row in owner_one_resumes],
        )
        self.assertEqual(
            ["Tenant Two Resume"],
            [row["name"] for row in owner_two_resumes],
        )

        owner_one_applications = self._get("user_tenant_one", "/api/applications").json()
        owner_two_applications = self._get("user_tenant_two", "/api/applications").json()
        self.assertEqual(
            [(f"Tenant {self.user_one}", "interview")],
            [(row["company"], row["status"]) for row in owner_one_applications],
        )
        self.assertEqual(
            [(f"Tenant {self.user_two}", "rejected")],
            [(row["company"], row["status"]) for row in owner_two_applications],
        )

        owner_one_insights = self._get(
            "user_tenant_one", "/api/application-insights"
        ).json()["summary"]
        owner_two_insights = self._get(
            "user_tenant_two", "/api/application-insights"
        ).json()["summary"]
        self.assertEqual((1, 0), (owner_one_insights["interviews"], owner_one_insights["rejections"]))
        self.assertEqual((0, 1), (owner_two_insights["interviews"], owner_two_insights["rejections"]))

        owner_one_export = self._get("user_tenant_one", "/api/data-export").json()
        owner_two_export = self._get("user_tenant_two", "/api/data-export").json()
        self.assertEqual("Tenant One", owner_one_export["profile"]["name"])
        self.assertEqual("Tenant Two", owner_two_export["profile"]["name"])
        self.assertEqual(
            ["Tenant One Resume"],
            [row["name"] for row in owner_one_export["base_resumes"]],
        )
        self.assertEqual(
            ["Tenant Two Resume"],
            [row["name"] for row in owner_two_export["base_resumes"]],
        )
        self.assertNotIn("Tenant Two", json.dumps(owner_one_export, sort_keys=True))
        self.assertNotIn("Tenant One", json.dumps(owner_two_export, sort_keys=True))
        self.sqlite_fallback.assert_not_called()

    def test_generated_workspace_and_private_object_routes_are_owner_isolated(self) -> None:
        owner_one_materials = self._get(
            "user_tenant_one", f"/api/jobs/{self.job_one}/tailored"
        )
        self.assertEqual(200, owner_one_materials.status_code)
        self.assertTrue(owner_one_materials.json()["success"])
        cross_owner_materials = self._get(
            "user_tenant_one", f"/api/jobs/{self.job_two}/tailored"
        )
        self.assertEqual(200, cross_owner_materials.status_code)
        self.assertFalse(cross_owner_materials.json()["success"])

        workspace = self._get(
            "user_tenant_one", f"/api/jobs/{self.job_one}/interview-prep"
        )
        self.assertEqual(200, workspace.status_code, workspace.text)
        cross_owner_workspace = self._get(
            "user_tenant_one", f"/api/jobs/{self.job_two}/interview-prep"
        )
        self.assertEqual(404, cross_owner_workspace.status_code)

        owner_one_object = self.objects[self.user_one].metadata.id
        own_download = self._get(
            "user_tenant_one", f"/api/private-objects/{owner_one_object}"
        )
        self.assertEqual(200, own_download.status_code, own_download.text)
        self.assertEqual(
            f"Private material for owner {self.user_one}".encode("utf-8"),
            own_download.content,
        )
        cross_owner_download = self._get(
            "user_tenant_two", f"/api/private-objects/{owner_one_object}"
        )
        self.assertEqual(404, cross_owner_download.status_code)
        self.sqlite_fallback.assert_not_called()

    def test_cover_pdf_routes_decrypt_only_the_authenticated_owners_object(self) -> None:
        rendered = []
        def render(letter, output):
            rendered.append(letter)
            Path(output).write_bytes(b"%PDF-synthetic-owner-scope")
        with patch.object(app_module, "generate_cover_letter_pdf", side_effect=render):
            for identity, owner, own_job, other_job in (
                ("user_tenant_one", self.user_one, self.job_one, self.job_two),
                ("user_tenant_two", self.user_two, self.job_two, self.job_one),
            ):
                with self.subTest(owner=owner):
                    own = self._get(identity, f"/api/jobs/{own_job}/materials/cover-letter.pdf")
                    self.assertEqual(200, own.status_code, own.text)
                    self.assertEqual("application/pdf", own.headers["content-type"])
                    self.assertEqual(f"Private material for owner {owner}", rendered[-1])
                    count = len(rendered)
                    other = self._get(identity, f"/api/jobs/{other_job}/materials/cover-letter.pdf")
                    self.assertEqual(404, other.status_code, other.text)
                    self.assertEqual(count, len(rendered))
        self.sqlite_fallback.assert_not_called()

    def test_provider_routes_use_owner_profile_before_mocked_external_calls(self) -> None:
        with (
            patch.object(app_module, "settings_from_profile", return_value=Mock()),
            patch.object(
                app_module,
                "validate_provider_capability",
                return_value={"success": True, "provider": "synthetic"},
            ) as ai_provider,
            patch.object(app_module, "maps_settings_from_profile", return_value=Mock()),
            patch.object(
                app_module,
                "validate_maps_provider",
                return_value={"success": True, "provider": "synthetic"},
            ) as maps_provider,
        ):
            for path in (
                "/api/profile/ai-provider/validate",
                "/api/profile/maps-provider/validate",
            ):
                response = self.client.post(
                    path,
                    cookies={SESSION_COOKIE_NAME: "user_tenant_one"},
                )
                self.assertEqual(200, response.status_code, response.text)
        ai_provider.assert_called_once()
        maps_provider.assert_called_once()
        self.sqlite_fallback.assert_not_called()

    def test_missing_session_stops_before_every_store(self) -> None:
        for path in (
            "/api/profile",
            "/api/jobs",
            "/api/sources/status",
            "/api/data-export",
            f"/api/private-objects/{self.objects[self.user_one].metadata.id}",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(401, response.status_code, response.text)
        unauth_put = self.client.put("/api/sources/secrets", json={"usajobs_api_key": "x"})
        self.assertEqual(401, unauth_put.status_code, unauth_put.text)
        self.sqlite_fallback.assert_not_called()

    def test_sources_secrets_and_status_route_through_postgres_per_owner(self) -> None:
        put_resp = self.client.put(
            "/api/sources/secrets",
            cookies={SESSION_COOKIE_NAME: "user_tenant_one"},
            json={
                "usajobs_api_key": "usa-secret-one",
                "usajobs_user_agent": "owner1@example.test",
            },
        )
        self.assertEqual(200, put_resp.status_code, put_resp.text)
        put_body = put_resp.json()
        self.assertTrue(put_body["success"])
        self.assertTrue(put_body["usajobs_api_key_configured"])
        self.assertTrue(put_body["usajobs_user_agent_configured"])
        self.assertNotIn("usa-secret-one", put_resp.text)

        one_status = self._get("user_tenant_one", "/api/sources/status").json()
        two_status = self._get("user_tenant_two", "/api/sources/status").json()
        one_usa = next(row for row in one_status if row["id"] == "usajobs")
        two_usa = next(row for row in two_status if row["id"] == "usajobs")
        self.assertTrue(one_usa["configured"])
        self.assertFalse(two_usa["configured"])
        self.sqlite_fallback.assert_not_called()

    def test_jobs_route_returns_owner_isolated_provenance_fit_and_freshness(self) -> None:
        repo_one = PostgreSQLDiscoveryRepository(self.user_one, engine=self.runtime_engine)
        repo_two = PostgreSQLDiscoveryRepository(self.user_two, engine=self.runtime_engine)

        repo_one.upsert_job_provenance(
            {
                "url": "https://example.test/one",
                "requisition_id": "REQ-ONE",
                "primary_source": "greenhouse",
                "also_seen_on": ["adzuna"],
                "first_seen_at": "2026-10-10T00:00:00Z",
                "last_seen_at": "2026-10-11T00:00:00Z",
                "uncertain_duplicate": True,
                "fit_breakdown": {"deterministic_score": 88, "score_source": "deterministic_only"},
                "freshness": {"label": "Recent (<7d)", "age_days": 1},
            }
        )
        repo_two.upsert_job_provenance(
            {
                "url": "https://example.test/two",
                "requisition_id": "REQ-TWO",
                "primary_source": "lever",
                "also_seen_on": ["remotive"],
                "first_seen_at": "2026-10-05T00:00:00Z",
                "last_seen_at": "2026-10-06T00:00:00Z",
                "uncertain_duplicate": False,
                "fit_breakdown": {"deterministic_score": 54, "score_source": "deterministic_only"},
                "freshness": {"label": "Older (14d+)", "age_days": 20},
            }
        )

        one_resp = self._get("user_tenant_one", "/api/jobs")
        two_resp = self._get("user_tenant_two", "/api/jobs")
        self.assertEqual(200, one_resp.status_code, one_resp.text)
        self.assertEqual(200, two_resp.status_code, two_resp.text)

        one_jobs = one_resp.json()
        two_jobs = two_resp.json()
        self.assertEqual([self.job_one], [row["id"] for row in one_jobs])
        self.assertEqual([self.job_two], [row["id"] for row in two_jobs])

        self.assertEqual(
            {"deterministic_score": 88, "score_source": "deterministic_only"},
            one_jobs[0]["fit_breakdown"],
        )
        self.assertEqual({"label": "Recent (<7d)", "age_days": 1}, one_jobs[0]["freshness"])
        self.assertEqual(
            {
                "primary_source": "greenhouse",
                "also_seen_on": ["adzuna"],
                "first_seen_at": "2026-10-10T00:00:00Z",
                "last_seen_at": "2026-10-11T00:00:00Z",
                "uncertain_duplicate": True,
            },
            one_jobs[0]["provenance"],
        )

        self.assertEqual(
            {"deterministic_score": 54, "score_source": "deterministic_only"},
            two_jobs[0]["fit_breakdown"],
        )
        self.assertEqual({"label": "Older (14d+)", "age_days": 20}, two_jobs[0]["freshness"])
        self.assertEqual(
            {
                "primary_source": "lever",
                "also_seen_on": ["remotive"],
                "first_seen_at": "2026-10-05T00:00:00Z",
                "last_seen_at": "2026-10-06T00:00:00Z",
                "uncertain_duplicate": False,
            },
            two_jobs[0]["provenance"],
        )
        self.sqlite_fallback.assert_not_called()


class SharedSearchSecretBoundaryTests(unittest.TestCase):
    """Offline checks ensuring shared-host search secret paths never fall back to SQLite."""

    def test_misconfigured_shared_host_never_touches_sqlite(self) -> None:
        sqlite_factory = Mock(side_effect=AssertionError("shared host must not touch SQLite"))
        with patch.dict(
            os.environ,
            {
                "CAREERTRELLIS_ENVIRONMENT": "staging",
                "CAREERTRELLIS_PROVIDER_SECRET_STORE": SHARED_SECRET_STORE,
                "CAREERTRELLIS_PROVIDER_SECRET_ACTIVE_KEY_ID": "",
                "CAREERTRELLIS_PROVIDER_SECRET_KEYRING_B64": "",
            },
            clear=False,
        ):
            creds = provider_secrets_module.load_search_provider_credentials(
                101,
                sqlite_connection_factory=sqlite_factory,
            )
        sqlite_factory.assert_not_called()
        self.assertEqual("", creds["usajobs_api_key"])

    def test_sources_status_and_secrets_in_shared_mode_never_touch_sqlite(self) -> None:
        sqlite_factory = Mock(side_effect=AssertionError("shared route attempted SQLite fallback"))
        stored: dict[tuple[int, str], str] = {}

        def fake_update(owner_id, updates):
            for prov, val in updates.items():
                if str(val).strip():
                    stored[(int(owner_id), str(prov))] = str(val).strip()
                else:
                    stored.pop((int(owner_id), str(prov)), None)

        def fake_load(owner_id, prov):
            return stored.get((int(owner_id), str(prov)), "")

        with ExitStack() as stack:
            stack.enter_context(patch.object(app_module.signup_http, "enabled", return_value=False))
            stack.enter_context(patch.object(app_module, "get_auth_configuration", return_value=Mock()))
            stack.enter_context(patch.object(app_module, "check_postgres_ready"))
            stack.enter_context(patch.object(app_module, "data_store_kind", return_value=app_module.SHARED_DATA_STORE))
            stack.enter_context(patch.object(app_module, "get_db_connection", sqlite_factory))
            stack.enter_context(patch.object(app_module, "provider_secret_store_kind", return_value=SHARED_SECRET_STORE))
            stack.enter_context(patch.object(provider_secrets_module, "provider_secret_store_kind", return_value=SHARED_SECRET_STORE))
            stack.enter_context(patch.object(provider_secrets_module, "update_provider_secrets", side_effect=fake_update))
            stack.enter_context(patch.object(provider_secrets_module, "load_provider_secret", side_effect=fake_load))
            stack.enter_context(patch.object(
                app_module,
                "authenticate_session",
                return_value=SessionAuthentication(status="authenticated", workos_user_id="synth-1", session_id="s-1"),
            ))
            stack.enter_context(patch.object(
                app_module,
                "authorized_local_user",
                return_value=AuthorizedLocalUser(id=101, role="user"),
            ))
            client = TestClient(app_module.app, base_url="http://localhost")
            stack.callback(client.close)

            put_resp = client.put(
                "/api/sources/secrets",
                json={"usajobs_api_key": "shared-usa-key", "usajobs_user_agent": "ops@example.test"},
            )
            self.assertEqual(200, put_resp.status_code, put_resp.text)
            self.assertTrue(put_resp.json()["usajobs_api_key_configured"])
            self.assertNotIn("shared-usa-key", put_resp.text)

            status_resp = client.get("/api/sources/status")
            self.assertEqual(200, status_resp.status_code, status_resp.text)
            usa_row = next(row for row in status_resp.json() if row["id"] == "usajobs")
            self.assertTrue(usa_row["configured"])

        sqlite_factory.assert_not_called()


class _FakeMappingsResult:
    def __init__(self, rows: list[dict[str, object]]):
        self._rows = rows

    def all(self) -> list[dict[str, object]]:
        return list(self._rows)

    def one_or_none(self) -> dict[str, object] | None:
        return self._rows[0] if self._rows else None

    def first(self) -> dict[str, object] | None:
        return self._rows[0] if self._rows else None

    def fetchone(self) -> dict[str, object] | None:
        return self._rows[0] if self._rows else None


class _FakeExecuteResult:
    def __init__(self, rows: list[dict[str, object]] | None = None, rowcount: int = 0):
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(self._rows)

    def all(self):
        return list(self._rows)


class _FakeDiscoveryConnection:
    """In-memory SQL simulation for offline PostgreSQLDiscoveryRepository unit tests."""

    def __init__(self) -> None:
        self.cursors: dict[tuple[int, str], dict[str, object]] = {}
        self.provenance: dict[tuple[int, str], dict[str, object]] = {}
        self.executed: list[tuple[str, dict[str, object]]] = []

    @staticmethod
    def _parse_json_field(value: object, default: object) -> object:
        if value is None:
            return default
        if isinstance(value, str):
            try:
                return json.loads(value)
            except (ValueError, TypeError):
                return default
        return value

    def execute(self, statement: object, params: dict[str, object] | None = None) -> _FakeExecuteResult:
        sql = " ".join(str(statement).split())
        sql_lower = sql.lower()
        bound = dict(params or {})
        self.executed.append((sql, bound))

        if "pg_advisory_xact_lock" in sql_lower:
            return _FakeExecuteResult()

        if "insert into careertrellis.discovery_cursors" in sql_lower:
            owner = int(bound.get("owner_user_id") or bound.get("owner") or 0)
            key = str(bound.get("provider_key") or "")
            page = int(bound.get("last_cursor_page") or 0)
            last_seen = str(bound.get("last_seen_published_at") or "")
            updated_at = bound.get("updated_at") or datetime.now(timezone.utc)
            existing = self.cursors.get((owner, key))
            if existing:
                if last_seen:
                    existing["last_seen_published_at"] = last_seen
                existing["last_cursor_page"] = page
                existing["updated_at"] = updated_at
            else:
                self.cursors[(owner, key)] = {
                    "provider_key": key,
                    "last_cursor_page": page,
                    "last_seen_published_at": last_seen,
                    "updated_at": updated_at,
                }
            return _FakeExecuteResult(rowcount=1)

        if "from careertrellis.discovery_cursors" in sql_lower:
            owner = int(bound.get("owner_user_id") or bound.get("owner") or 0)
            key = str(bound.get("provider_key") or "")
            row = self.cursors.get((owner, key))
            return _FakeExecuteResult([dict(row)] if row else [])

        if "insert into careertrellis.job_provenance" in sql_lower:
            owner = int(bound.get("owner_user_id") or bound.get("owner") or 0)
            url = str(bound.get("url") or "")
            existing = self.provenance.get((owner, url))
            req_id = str(bound.get("requisition_id") or "")
            primary_source = str(bound.get("primary_source") or "")
            also_raw = bound.get("also_seen_on") if "also_seen_on" in bound else bound.get("also_seen_on_json")
            also_list = self._parse_json_field(also_raw, [])
            first_seen = str(bound.get("first_seen_at") or "")
            last_seen = str(bound.get("last_seen_at") or "")
            uncertain = bool(bound.get("uncertain_duplicate"))
            fit_raw = bound.get("fit_breakdown") if "fit_breakdown" in bound else bound.get("fit_breakdown_json")
            fresh_raw = bound.get("freshness") if "freshness" in bound else bound.get("freshness_json")
            fit = self._parse_json_field(fit_raw, {})
            fresh = self._parse_json_field(fresh_raw, {})

            if existing:
                if req_id:
                    existing["requisition_id"] = req_id
                if not existing["primary_source"] and primary_source:
                    existing["primary_source"] = primary_source
                if not existing["first_seen_at"] and first_seen:
                    existing["first_seen_at"] = first_seen
                existing["last_seen_at"] = last_seen
                existing["uncertain_duplicate"] = bool(existing["uncertain_duplicate"]) or uncertain
                incoming_also = [str(item).strip().lower() for item in (also_list if isinstance(also_list, list) else []) if item]
                merged_also = [
                    item
                    for item in dict.fromkeys(list(existing["also_seen_on"]) + incoming_also)
                    if item and item != existing["primary_source"]
                ]
                existing["also_seen_on"] = merged_also
                existing["also_seen_on_json"] = json.dumps(merged_also)
                if isinstance(fit, dict) and fit:
                    existing["fit_breakdown"] = fit
                    existing["fit_breakdown_json"] = json.dumps(fit)
                if isinstance(fresh, dict) and fresh:
                    existing["freshness"] = fresh
                    existing["freshness_json"] = json.dumps(fresh)
            else:
                self.provenance[(owner, url)] = {
                    "url": url,
                    "requisition_id": req_id,
                    "primary_source": primary_source,
                    "also_seen_on": list(also_list) if isinstance(also_list, list) else [],
                    "also_seen_on_json": json.dumps(also_list if isinstance(also_list, list) else []),
                    "first_seen_at": first_seen,
                    "last_seen_at": last_seen,
                    "uncertain_duplicate": uncertain,
                    "fit_breakdown": fit if isinstance(fit, dict) else {},
                    "fit_breakdown_json": json.dumps(fit if isinstance(fit, dict) else {}),
                    "freshness": fresh if isinstance(fresh, dict) else {},
                    "freshness_json": json.dumps(fresh if isinstance(fresh, dict) else {}),
                }
            return _FakeExecuteResult(rowcount=1)

        if "from careertrellis.job_provenance" in sql_lower:
            owner = int(bound.get("owner_user_id") or bound.get("owner") or 0)
            if "url = :url" in sql_lower:
                url = str(bound.get("url") or "")
                row = self.provenance.get((owner, url))
                return _FakeExecuteResult([dict(row)] if row else [])
            if "urls" in bound:
                requested = set(bound["urls"] or [])
                rows = [
                    dict(row)
                    for (row_owner, row_url), row in self.provenance.items()
                    if row_owner == owner and row_url in requested
                ]
                return _FakeExecuteResult(rows)
            rows = [
                dict(row)
                for (row_owner, _), row in self.provenance.items()
                if row_owner == owner
            ]
            return _FakeExecuteResult(rows)

        raise AssertionError(f"Unexpected SQL in fake discovery connection: {sql}")


class PostgreSQLDiscoveryMetadataUnitTests(unittest.TestCase):
    """Offline unit tests for PostgreSQLDiscoveryRepository cursor & provenance methods."""

    def setUp(self) -> None:
        self.connection = _FakeDiscoveryConnection()
        self.engine = Mock(spec=Engine)

        @contextmanager
        def fake_tenant_transaction(_engine: object, _owner_user_id: int):
            yield self.connection

        self._patcher = patch.object(
            discovery_repository_module,
            "tenant_transaction",
            side_effect=fake_tenant_transaction,
        )
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def test_works_regardless_of_data_store_setting(self) -> None:
        repo = PostgreSQLDiscoveryRepository(42, engine=self.engine)
        for store_kind in ("sqlite", "postgres"):
            with self.subTest(store_kind=store_kind), patch.dict(
                os.environ, {"CAREERTRELLIS_DATA_STORE": store_kind}, clear=False
            ):
                repo.set_cursor("themuse", 3, f"2026-10-20T00:00:00Z-{store_kind}")
                cursor = repo.get_cursor("themuse")
                self.assertIsNotNone(cursor)
                self.assertEqual(3, cursor["last_cursor_page"])

                written = repo.upsert_job_provenance(
                    {
                        "url": f"https://example.test/job-{store_kind}",
                        "primary_source": "greenhouse",
                        "also_seen_on": ["adzuna"],
                    }
                )
                self.assertEqual(1, written)
                loaded = repo.get_job_provenance_map([f"https://example.test/job-{store_kind}"])
                self.assertIn(f"https://example.test/job-{store_kind}", loaded)

    def test_cursor_bounds_expiry_and_iso_timestamp_conversion(self) -> None:
        repo = PostgreSQLDiscoveryRepository(42, engine=self.engine)

        # Empty / whitespace keys are no-ops.
        repo.set_cursor("", 2, "2026-10-20T00:00:00Z")
        repo.set_cursor("   ", 2, "2026-10-20T00:00:00Z")
        self.assertEqual([], self.connection.executed)
        self.assertIsNone(repo.get_cursor(""))
        self.assertIsNone(repo.get_cursor("   "))
        self.assertEqual([], self.connection.executed)

        # Negative page clamped to 0, key[:120], last_seen[:64], non-empty last_seen preserved.
        repo.set_cursor("  " + ("p" * 135) + "  ", -7, "  " + ("t" * 80) + "  ")
        bounded = repo.get_cursor("p" * 135)
        self.assertIsNotNone(bounded)
        self.assertEqual("p" * 120, bounded["provider_key"])
        self.assertEqual(0, bounded["last_cursor_page"])
        self.assertEqual("t" * 64, bounded["last_seen_published_at"])
        self.assertIsInstance(bounded["updated_at"], str)
        datetime.fromisoformat(bounded["updated_at"].replace("Z", "+00:00"))

        repo.set_cursor("themuse", 6, "2026-10-21T00:00:00Z")
        repo.set_cursor("themuse", 8, "")
        preserved = repo.get_cursor("themuse")
        self.assertEqual(8, preserved["last_cursor_page"])
        self.assertEqual("2026-10-21T00:00:00Z", preserved["last_seen_published_at"])

        # Cursor > 24 hours old resets last_cursor_page to 0 while keeping last_seen and ISO updated_at.
        stale_ts = datetime.now(timezone.utc) - timedelta(hours=25)
        self.connection.cursors[(42, "themuse")]["updated_at"] = stale_ts
        expired = repo.get_cursor("themuse")
        self.assertEqual(0, expired["last_cursor_page"])
        self.assertEqual("2026-10-21T00:00:00Z", expired["last_seen_published_at"])
        self.assertEqual(stale_ts.isoformat(), expired["updated_at"])

    def test_provenance_preservation_merge_and_chunked_lookup(self) -> None:
        repo = PostgreSQLDiscoveryRepository(42, engine=self.engine)
        url = "https://boards.greenhouse.io/acme/jobs/555"

        self.assertEqual(
            1,
            repo.upsert_job_provenance(
                {
                    "url": url + "/?utm_source=email",
                    "requisition_id": "REQ-555",
                    "primary_source": "Greenhouse",
                    "also_seen_on": "Adzuna",
                    "first_seen_at": "2026-10-01T00:00:00Z",
                    "last_seen_at": "2026-10-01T01:00:00Z",
                    "uncertain_duplicate": False,
                    "fit_breakdown": {"deterministic_score": 80},
                    "freshness": {"label": "Recent (<7d)"},
                }
            ),
        )
        # Empty {}, whitespace requisition_id, string also_seen_on, primary_source exclusion,
        # and uncertain_duplicate OR-latch.
        self.assertEqual(
            1,
            repo.upsert_job_provenance(
                {
                    "url": url,
                    "requisition_id": "   ",
                    "primary_source": "lever",
                    "also_seen_on": ["Greenhouse", "Remotive", "ADZUNA"],
                    "first_seen_at": "2026-10-15T00:00:00Z",
                    "uncertain_duplicate": True,
                    "fit_breakdown": {},
                    "freshness": {},
                }
            ),
        )
        self.assertEqual(
            1,
            repo.upsert_job_provenance(
                {
                    "url": url,
                    "also_seen_on": "SerpAPI",
                    "uncertain_duplicate": False,
                }
            ),
        )
        row = repo.get_job_provenance_map([url])[url]
        self.assertEqual("REQ-555", row["requisition_id"])
        self.assertEqual("greenhouse", row["primary_source"])
        self.assertEqual("2026-10-01T00:00:00Z", row["first_seen_at"])
        self.assertEqual(["adzuna", "remotive", "serpapi"], row["also_seen_on"])
        self.assertTrue(row["uncertain_duplicate"])
        self.assertEqual({"deterministic_score": 80}, row["fit_breakdown"])
        self.assertEqual({"label": "Recent (<7d)"}, row["freshness"])

        # get_job_provenance_map([]) returns {} without querying; None returns all rows.
        self.connection.executed.clear()
        self.assertEqual({}, repo.get_job_provenance_map([]))
        self.assertEqual([], self.connection.executed)
        self.assertEqual([url], list(repo.get_job_provenance_map(None).keys()))

        # > 400 URLs issues chunked ANY(CAST(:urls AS text[])) queries.
        self.connection.executed.clear()
        urls = [f"https://example.test/p/{idx}" for idx in range(405)] + [url]
        chunked = repo.get_job_provenance_map(urls)
        self.assertEqual([url], list(chunked.keys()))
        selects = [
            (sql, params)
            for sql, params in self.connection.executed
            if "from careertrellis.job_provenance" in sql.lower()
        ]
        self.assertEqual(2, len(selects))
        self.assertEqual([400, 6], [len(params["urls"]) for _, params in selects])
        for sql, _ in selects:
            self.assertIn("any(cast(:urls as text[]))", sql.lower())


if __name__ == "__main__":
    unittest.main()
