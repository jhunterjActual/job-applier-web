"""Offline Playwright browser tests for search presentation, modals, and recovery UX (M5b)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
import urllib.parse

from playwright.sync_api import sync_playwright

import role_queries as rq


STATIC_DIR = Path(__file__).resolve().parent / "static"


class SearchPresentationBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.playwright.stop()

    def _mount_app(
        self,
        *,
        jobs: list[dict] | None = None,
        sources_status: list[dict] | None = None,
    ):
        page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.addCleanup(page.close)

        state: dict = {
            "plan_requests": [],
            "secret_puts": [],
            "sources": sources_status
            if sources_status is not None
            else [
                {
                    "id": "ats_catalog",
                    "label": "Curated Employer ATS Boards",
                    "category": "free_ats",
                    "enabled": True,
                    "configured": True,
                    "requires_credentials": False,
                    "setup_env_vars": [],
                    "setup_url": "",
                    "notes": "Free built-in ATS boards.",
                },
                {
                    "id": "usajobs",
                    "label": "USAJOBS (Federal Government)",
                    "category": "optional_keyed",
                    "enabled": True,
                    "configured": False,
                    "requires_credentials": True,
                    "setup_env_vars": ["USAJOBS_API_KEY", "USAJOBS_USER_AGENT"],
                    "setup_url": "https://developer.usajobs.gov/",
                    "notes": "Official federal jobs API.",
                },
                {
                    "id": "serpapi",
                    "label": "SerpAPI (Google Jobs)",
                    "category": "optional_keyed",
                    "enabled": True,
                    "configured": False,
                    "requires_credentials": True,
                    "setup_env_vars": ["SERPAPI_API_KEY"],
                    "setup_url": "https://serpapi.com/",
                    "notes": "Optional Google Jobs search.",
                },
            ],
            "jobs": jobs if jobs is not None else [],
        }
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        def handle_route(route):
            url = route.request.url
            parsed = urllib.parse.urlsplit(url)
            if parsed.hostname != "mock.local":
                route.abort()
                return

            path = parsed.path
            if path == "/":
                route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body=(STATIC_DIR / "index.html").read_text(encoding="utf-8"),
                )
                return
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                file_path = (STATIC_DIR / rel).resolve()
                if file_path.is_file() and STATIC_DIR.resolve() in file_path.parents:
                    ctype = (
                        "application/javascript; charset=utf-8"
                        if rel.endswith(".js")
                        else "text/css; charset=utf-8"
                        if rel.endswith(".css")
                        else "application/octet-stream"
                    )
                    route.fulfill(status=200, content_type=ctype, body=file_path.read_text(encoding="utf-8"))
                    return
                route.abort()
                return

            def json_ok(payload):
                route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

            if path == "/api/session":
                json_ok({"authentication": "local", "authenticated": False})
            elif path == "/api/profile":
                json_ok({
                    "name": "Ada Lovelace",
                    "email": "ada@example.com",
                    "base_resume_text": "Senior Data Engineer",
                    "ai_provider": "gemini",
                    "ai_model": "gemini-2.5-flash",
                    "maps_provider": "openstreetmap",
                    "interface_language": "en",
                    "gemini_api_key_configured": False,
                    "openai_api_key_configured": False,
                    "anthropic_api_key_configured": False,
                    "anthropic_available": False,
                    "google_maps_api_key_configured": False,
                })
            elif path == "/api/base-resumes":
                json_ok([])
            elif path == "/api/saved-searches":
                json_ok([])
            elif path == "/api/saved-searches/due":
                json_ok([])
            elif path == "/api/jobs/status":
                json_ok({"active": False, "last_result": None})
            elif path == "/api/jobs":
                json_ok(state["jobs"])
            elif path == "/api/applications":
                json_ok([])
            elif path == "/api/application-insights":
                json_ok({"summary": {"applications": 0, "responses": 0, "interviews": 0, "offers": 0}, "groups": []})
            elif path == "/api/source-diagnostics":
                json_ok({"count": 0, "items": []})
            elif path == "/api/sources/status":
                json_ok(state["sources"])
            elif path == "/api/sources/secrets" and route.request.method == "PUT":
                body = json.loads(route.request.post_data or "{}")
                state["secret_puts"].append(body)
                for src in state["sources"]:
                    if src["id"] == "usajobs" and body.get("usajobs_api_key"):
                        src["configured"] = True
                    if src["id"] == "serpapi" and body.get("serpapi_api_key"):
                        src["configured"] = True
                json_ok({
                    "success": True,
                    "usajobs_api_key_configured": bool(body.get("usajobs_api_key")),
                    "serpapi_api_key_configured": bool(body.get("serpapi_api_key")),
                    "themuse_api_key_configured": bool(body.get("themuse_api_key")),
                })
            elif path == "/api/jobs/search/plan" and route.request.method == "POST":
                body = json.loads(route.request.post_data or "{}")
                state["plan_requests"].append(body)
                plan = rq.title_plan(
                    body.get("keywords", ""),
                    bool(body.get("title_alternatives", False)),
                    location=body.get("location", "") if body.get("expand_metro") else "",
                    search_scope=body.get("search_scope", "title"),
                    expand_metro=bool(body.get("expand_metro", False)),
                    remote_only=bool(body.get("remote_only", False)),
                )
                json_ok(plan)
            else:
                json_ok({})

        page.route("**/*", handle_route)
        page.goto("http://mock.local/", wait_until="domcontentloaded")
        page.wait_for_function("typeof renderFilteredJobs === 'function' && typeof openSourceCoverageModal === 'function'")
        page.locator("#nav-search").click()
        return page, state, page_errors

    def test_metro_expansion_and_duty_scope_plan_preview(self) -> None:
        page, state, page_errors = self._mount_app()
        page.fill("#s-keywords", "Data Engineer")
        page.fill("#s-location", "Dayton, OH")
        page.check("#s-expand-metro")
        page.check("#s-search-scope")
        page.evaluate("updateSearchTitlePlan()")
        page.wait_for_function("document.getElementById('search-title-plan').textContent.includes('Beavercreek, OH')")

        preview = page.locator("#search-title-plan").inner_text()
        self.assertIn("Beavercreek, OH", preview)
        self.assertIn("Kettering, OH", preview)
        self.assertIn("titles and affirmative job duties", preview)
        last_req = state["plan_requests"][-1]
        self.assertEqual("title_and_duties", last_req["search_scope"])
        self.assertTrue(last_req["expand_metro"])
        self.assertEqual("Dayton, OH", last_req["location"])
        self.assertEqual([], page_errors)

    def test_enriched_job_rows_badges_xss_safety_and_details_modal(self) -> None:
        now = datetime.now(timezone.utc)
        xss_title = '<img src=x onerror="window.__xss=1">Senior Data Engineer'
        jobs = [
            {
                "id": 101,
                "company": "Acme <script>window.__xss=2</script> Corp",
                "title": xss_title,
                "url": "https://boards.greenhouse.io/acme/jobs/101",
                "match_score": 84,
                "match_analysis": "Deterministic profile match (AI key not configured): 84/100.",
                "status": "matched",
                "date_found": now.date().isoformat(),
                "location": "Beavercreek, OH",
                "work_arrangement": "remote",
                "employment_type": "full_time",
                "compensation": "$140,000 - $170,000",
                "source": "greenhouse",
                "description": "Build Python, SQL, and AWS pipelines. Requires TS/SCI clearance.",
                "freshness": {
                    "label": "New (<48h)",
                    "posted_at": (now - timedelta(hours=6)).isoformat(),
                    "posted_age_days": 0,
                    "closing_at": (now + timedelta(days=3)).isoformat(),
                },
                "provenance": {
                    "primary_source": "greenhouse",
                    "also_seen_on": ["adzuna", "remotive"],
                    "first_seen_at": (now - timedelta(days=2)).isoformat(),
                    "last_seen_at": now.isoformat(),
                    "uncertain_duplicate": True,
                },
                "fit_breakdown": {
                    "deterministic_score": 84,
                    "sub_scores": {
                        "role_fit": 35,
                        "skills_overlap": 24,
                        "location_commute": 12,
                        "freshness": 10,
                        "compensation_fit": 3,
                    },
                    "matched_skills": ["Python", "SQL", "AWS"],
                    "missing_requirements": ["Kubernetes"],
                    "dealbreakers": ["clearance_required:ts_sci"],
                    "freshness_label": "New (<48h)",
                    "score_source": "deterministic_only",
                },
                "filter_facets": {},
            }
        ]
        page, _, page_errors = self._mount_app(jobs=jobs)
        row = page.locator('#jobs-table tbody tr[data-job-id="101"]')
        row.wait_for(state="visible")

        # Badges & metadata rendered accurately:
        row_text = row.inner_text()
        self.assertIn("Closing soon", row_text)
        self.assertIn("Greenhouse · +2 sources", row_text)
        self.assertIn("Possible duplicate", row_text)
        self.assertIn("Profile match (offline)", row_text)
        self.assertIn("$140,000 - $170,000", row_text)
        self.assertIn("Matched: Python, SQL, AWS", row_text)
        self.assertIn("Missing: Kubernetes", row_text)
        self.assertIn("TS/SCI clearance required", row_text)

        # XSS safety: literal text shown, zero injected <img> or <script> tags executed.
        self.assertIn("<img src=x", row_text)
        self.assertEqual(0, page.locator("#jobs-table tbody img").count())
        self.assertFalse(page.evaluate("Boolean(window.__xss)"))

        # Open #job-match-details-modal & verify accessibility + sub-scores + provenance:
        row.locator(".job-match-details-btn").click()
        modal = page.locator("#job-match-details-modal")
        self.assertEqual("dialog", modal.get_attribute("role"))
        self.assertEqual("true", modal.get_attribute("aria-modal"))
        self.assertEqual("false", modal.get_attribute("aria-hidden"))
        self.assertIsNone(modal.get_attribute("inert"))

        modal_text = modal.inner_text()
        self.assertIn("Profile Fit Breakdown (84 / 100)", modal_text)
        self.assertIn("35 / 35", modal_text)
        self.assertIn("24 / 30", modal_text)
        self.assertIn("Adzuna, Remotive", modal_text)
        self.assertIn("Possible duplicate posting", modal_text)
        self.assertIn("Profile match (offline)", modal_text)

        # Close modal restores inert + aria-hidden="true":
        page.locator("#close-job-match-details-modal").click()
        self.assertEqual("true", modal.get_attribute("aria-hidden"))
        self.assertIsNotNone(modal.get_attribute("inert"))
        self.assertEqual([], page_errors)

    def test_source_coverage_modal_and_isolated_secret_forms(self) -> None:
        page, state, page_errors = self._mount_app()

        # Critical invariant: #provider-secrets-form contains ONLY the 4 AI/Maps password inputs.
        provider_secret_ids = set(page.evaluate("""
            () => Array.from(document.querySelectorAll('#provider-secrets-form input[type="password"]')).map(el => el.id)
        """))
        self.assertEqual(
            {"p-apikey", "p-openai-apikey", "p-anthropic-apikey", "p-google-apikey"},
            provider_secret_ids,
        )

        # Open #source-coverage-modal via toolbar button
        page.locator("#open-source-coverage-btn").click()
        modal = page.locator("#source-coverage-modal")
        self.assertEqual("dialog", modal.get_attribute("role"))
        self.assertEqual("false", modal.get_attribute("aria-hidden"))
        page.wait_for_function("document.getElementById('source-coverage-status-list').children.length >= 3")
        self.assertIn("USAJOBS (Federal Government)", modal.inner_text())

        # Save optional search secret via isolated #search-provider-secrets-form
        page.fill("#sc-usajobs-api-key", "super-secret-usajobs-key")
        page.fill("#sc-usajobs-user-agent", "tester@example.com")
        page.locator("#save-search-secrets-btn").click()
        page.wait_for_function("document.getElementById('search-secrets-save-status').textContent.includes('saved securely')")

        self.assertEqual(1, len(state["secret_puts"]))
        self.assertEqual("super-secret-usajobs-key", state["secret_puts"][0]["usajobs_api_key"])
        # Entered value must be cleared from DOM input after save!
        self.assertEqual("", page.input_value("#sc-usajobs-api-key"))
        self.assertEqual("Saved", page.locator("#sc-usajobs-status").inner_text())
        self.assertEqual([], page_errors)

    def test_zero_result_recovery_banner_actions(self) -> None:
        page, _, page_errors = self._mount_app()
        page.evaluate("""
            () => renderZeroResultRecovery({
                success: true,
                outcome: 'no_results',
                jobs_added: 0,
                counts: { discovered: 5, saved: 0 },
                zero_result_outcome: {
                    classification: 'filter_excluded',
                    reason_summary: 'Postings were excluded by location filters.',
                    metrics: { discovered: 5, role_excluded: 1, location_excluded: 4 }
                }
            })
        """)
        banner = page.locator("#zero-result-recovery")
        self.assertTrue(banner.is_visible())
        banner_text = banner.inner_text()
        self.assertIn("Postings were excluded by search filters", banner_text)
        self.assertIn("Location excluded: 4", banner_text)

        # Click "Expand metro area" -> checks #s-expand-metro
        banner.get_by_role("button", name="Expand metro area").click()
        self.assertTrue(page.is_checked("#s-expand-metro"))

        # Click "Include job duties" -> checks #s-search-scope
        banner.get_by_role("button", name="Include job duties").click()
        self.assertTrue(page.is_checked("#s-search-scope"))

        # Click "Configure optional sources" -> opens #source-coverage-modal
        banner.get_by_role("button", name="Configure optional sources").click()
        self.assertEqual("false", page.locator("#source-coverage-modal").get_attribute("aria-hidden"))
        page.locator("#close-source-coverage-modal").click()

        # Click "Add Job by URL" -> opens #job-import-modal
        banner.get_by_role("button", name="Add Job by URL").click()
        self.assertEqual("false", page.locator("#job-import-modal").get_attribute("aria-hidden"))
        self.assertEqual([], page_errors)


if __name__ == "__main__":
    unittest.main()
