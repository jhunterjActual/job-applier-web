"""Offline tests for deterministic profile matching, dedup, scoring, and filtering (M5b)."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

import app as app_module
import candidate_filters as cf
import config
import database
import profile_matcher as pm
import role_queries as rq
import searcher


def _fake_public_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))]


class ProfileMatcherTests(unittest.TestCase):
    def test_extract_signals_and_keyless_fallback_invariants(self) -> None:
        profile = {
            "resume_mode": "technical_executive",
            "base_resume_text": (
                "Senior Data Architect & Data Engineer\n"
                "Designed AWS lakehouse pipelines using Python, SQL, PySpark, Snowflake, Terraform, and Kubernetes. "
                "Led Generative AI and RAG initiatives. Holds AWS Certified Solutions Architect and Secret clearance."
            ),
            "professional_evidence": {
                "skills": "FastAPI, Data Governance, dbt",
                "certifications": "CISSP",
            },
        }
        signals = pm.extract_candidate_profile_signals(profile)
        self.assertIn("Python", signals["skills"])
        self.assertIn("SQL", signals["skills"])
        self.assertIn("Snowflake", signals["skills"])
        self.assertIn("FastAPI", signals["skills"])
        self.assertIn("CISSP", signals["certifications"])
        self.assertEqual("secret", signals["clearance"])
        self.assertEqual("senior", signals["seniority"])
        self.assertIn("data", signals["domains"])
        self.assertTrue(signals["fallback_role_keywords"])
        self.assertTrue(any("Data" in title for title in signals["fallback_role_keywords"]))

        # Preserve exact keyless invariants outside expanded run_job_search_and_matching:
        self.assertEqual([], searcher.extract_search_keywords_from_resume("synthetic resume text", ""))
        with patch.object(app_module, "runtime_profile_repository") as mock_repo:
            mock_repo.return_value.get_profile.return_value = {
                "suggested_keywords": "",
                "base_resume_text": profile["base_resume_text"],
            }
            plan = app_module.preview_search_titles(app_module.SearchRequest(keywords=""))
            self.assertEqual([], plan["titles"])

    def test_role_families_negative_controls_and_duty_scope(self) -> None:
        # Narrow Software Engineer - Data rule + curated families:
        self.assertTrue(cf.role_matches("Software Engineer - Data", ["Data Engineer"]))
        self.assertTrue(cf.role_matches("Software Engineer, Data", ["Data Engineer"]))
        self.assertTrue(cf.role_matches("Platform Engineer", ["DevOps Engineer"]))
        self.assertTrue(cf.role_matches("Applied AI Engineer", ["ML Engineer"]))
        self.assertTrue(cf.role_matches("Full Stack Developer", ["Software Engineer"]))

        # Negative controls must remain strictly preserved:
        self.assertFalse(cf.role_matches("Forward Deployed Engineer, Internal Data Products", ["Data Engineer"]))
        self.assertFalse(cf.role_matches("Enterprise Solutions Architect", ["Enterprise Architect"]))
        self.assertFalse(cf.role_matches("Data Analyst", ["Data Engineer"]))

        # Affirmative-duty search_scope="title_and_duties" guard:
        affirmative_posting = {
            "title": "Member of Technical Staff",
            "description": (
                "About the role:\n"
                "This position is a Data Engineer role, responsible for building Snowflake pipelines.\n"
                "Equal Opportunity Employer without regard to race."
            ),
        }
        self.assertFalse(cf.matches_role_scope(affirmative_posting, ["Data Engineer"], search_scope="title"))
        self.assertTrue(cf.matches_role_scope(affirmative_posting, ["Data Engineer"], search_scope="title_and_duties"))

        for rejected_desc in (
            "We are hiring a Software Engineer. This is not a Data Engineer role.",
            "Equal Employment Opportunity: Data Engineer candidates welcome across teams.",
            "If promoted in two years you might act as a Data Engineer.",
            "Archived job description: We are hiring a Data Engineer.",
            'Customer feedback: "We need a Data Engineer."',
        ):
            self.assertFalse(
                cf.matches_role_scope({"title": "Generalist", "description": rejected_desc}, ["Data Engineer"], search_scope="title_and_duties"),
                rejected_desc,
            )

    def test_opt_in_metro_expansion_and_remote_state_matching(self) -> None:
        # Strict Dayton by default (expand_metro=False):
        self.assertFalse(cf.location_matches({"location": "Beavercreek, OH"}, ["Dayton, OH"], expand_metro=False))
        self.assertFalse(cf.location_matches({"location": "Kettering, OH"}, ["Dayton, OH"], expand_metro=False))
        self.assertFalse(cf.location_matches({"location": "Wright-Patterson AFB, OH"}, ["Dayton, OH"], expand_metro=False))

        # Expanded metro (expand_metro=True):
        for suburb in ("Beavercreek, OH", "Kettering, OH", "Fairborn, OH", "Wright-Patterson AFB, OH"):
            self.assertTrue(cf.location_matches({"location": suburb}, ["Dayton, OH"], expand_metro=True), suburb)

        expanded = cf.expand_metro_locations("Dayton, OH", expand_metro=True)
        self.assertIn("Beavercreek, OH", expanded)
        self.assertIn("Wright-Patterson AFB, OH", expanded)

        # Remote - US / U.S. / state-level remote:
        self.assertTrue(cf.detail_location_matches({"description": "Remote - U.S. position supporting cloud teams."}, ["US remote"]))
        self.assertTrue(cf.detail_location_matches({"description": "Remote - Ohio residents only."}, ["Ohio remote"]))
        self.assertTrue(cf.detail_location_matches({"description": "Remote (OH) schedule."}, ["OH remote"]))
        self.assertFalse(cf.detail_location_matches({"description": "Not remote. Office in Dayton, OH."}, ["US remote"]))

    def test_cross_source_and_requisition_dedup_cov_11(self) -> None:
        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        candidates = [
            {
                "title": "Data Engineer (Req #REQ-7788)",
                "company": "Acme Corp.",
                "url": "https://www.adzuna.com/land/ad/999",
                "source": "adzuna",
                "location": "Dayton, OH",
                "snippet": "Short snippet",
                "posted_at": "2026-12-10T10:00:00Z",
            },
            {
                "title": "Data Engineer",
                "company": "Acme",
                "requisition_id": "REQ-7788",
                "url": "https://boards.greenhouse.io/acme/jobs/12345?utm_source=feed",
                "source": "greenhouse",
                "location": "Dayton, OH",
                "description": "Full detailed description of the Data Engineer role building Python, SQL, and AWS pipelines.",
                "compensation": "$130,000 - $155,000",
                "work_arrangement": "remote",
                "posted_at": "2026-12-09T09:00:00Z",
            },
            # Fuzzy duplicate (same company/title/location, different req_id/URL) -> must be preserved with flag!
            {
                "title": "Data Engineer",
                "company": "Acme Inc.",
                "requisition_id": "REQ-8899",
                "url": "https://boards.greenhouse.io/acme/jobs/99999",
                "source": "greenhouse",
                "location": "Dayton, OH",
                "description": "Second requisition for a different team at Acme.",
            },
        ]

        consolidated, stats = pm.consolidate_cross_source_duplicates(candidates, now=now)
        self.assertEqual(2, len(consolidated))
        self.assertEqual(1, stats["dedup_merged"])
        self.assertEqual(1, stats["uncertain_duplicates"])

        merged = consolidated[0]
        self.assertEqual("greenhouse", merged["provenance"]["primary_source"])
        self.assertEqual(["adzuna"], merged["provenance"]["also_seen_on"])
        self.assertEqual("2026-12-09T09:00:00+00:00", merged["provenance"]["first_seen_at"])
        self.assertEqual("$130,000 - $155,000", merged["compensation"])
        self.assertFalse(merged["uncertain_duplicate"])

        fuzzy = consolidated[1]
        self.assertTrue(fuzzy["uncertain_duplicate"])
        self.assertTrue(fuzzy["provenance"]["uncertain_duplicate"])

    def test_fit_breakdown_dealbreakers_and_stable_priority_key(self) -> None:
        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        signals = {
            "skills": ["Python", "SQL", "AWS", "Snowflake"],
            "certifications": [],
            "clearance": "",
            "fallback_role_keywords": ["Data Engineer"],
        }
        prefs = {
            "target_roles": ["Data Engineer"],
            "locations": ["Dayton, OH"],
            "expand_metro": True,
            "min_salary": 120000,
            "needs_sponsorship": True,
        }
        job = {
            "title": "Data Engineer",
            "company": "Defense Tech",
            "location": "Beavercreek, OH",
            "compensation": "$130,000 - $150,000",
            "posted_at": (now - timedelta(hours=12)).isoformat(),
            "description": (
                "Build Python, SQL, AWS, and Kubernetes ETL pipelines. "
                "Requires an active TS/SCI security clearance. Unable to sponsor visas."
            ),
        }
        fit = pm.score_job_against_profile(job, signals, prefs, now=now)
        subs = fit["sub_scores"]
        self.assertEqual(35, subs["role_fit"])
        self.assertEqual(12, subs["location_commute"])  # metro sibling match
        self.assertEqual(10, subs["freshness"])         # New (<48h)
        self.assertEqual(10, subs["compensation_fit"])  # >= min_salary
        self.assertEqual(sum(subs.values()), fit["deterministic_score"])
        self.assertIn("Python", fit["matched_skills"])
        self.assertIn("Kubernetes", fit["missing_requirements"])
        self.assertIn("clearance_required:ts_sci", fit["dealbreakers"])
        self.assertIn("sponsorship:unavailable", fit["dealbreakers"])
        self.assertEqual("New (<48h)", fit["freshness_label"])
        self.assertEqual("deterministic_only", fit["score_source"])

        # Stable sort preserves exact tie order:
        tied_a = {"title": "Data Engineer", "location": "Dayton, OH", "tag": "first"}
        tied_b = {"title": "Data Engineer", "location": "Dayton, OH", "tag": "second"}
        other = {"title": "QA Tester", "location": "Austin, TX", "tag": "third"}
        ordered = sorted([other, tied_a, tied_b], key=lambda c: pm.pre_ai_priority_key(c, signals, prefs, now=now), reverse=True)
        self.assertEqual(["first", "second", "third"], [x["tag"] for x in ordered])

    def test_keyless_expanded_scoring_and_zero_result_classification(self) -> None:
        # 1. classify_zero_result_outcome: sparse_market vs filter_excluded
        sparse = pm.classify_zero_result_outcome(
            {"greenhouse": {"source_empty": 3, "source_failures": 0}},
            discovered=0,
            inspected=0,
            accepted=0,
            meeting_minimum=0,
            locations=["Dayton, OH"],
            expand_metro=False,
            search_scope="title",
        )
        self.assertEqual("sparse_market", sparse["classification"])
        self.assertEqual(["expand_metro", "search_duties", "configure_sources", "import_url"], [h["action"] for h in sparse["recovery_hints"]])

        filtered = pm.classify_zero_result_outcome(
            {"greenhouse": {"coverage_role_excluded": 2, "coverage_location_excluded": 8}},
            discovered=10,
            inspected=10,
            accepted=0,
            meeting_minimum=0,
            locations=["Dayton, OH"],
            expand_metro=True,
            search_scope="title_and_duties",
        )
        self.assertEqual("filter_excluded", filtered["classification"])
        self.assertIn("location", filtered["reason_summary"].lower())

        # 2. Keyless deterministic scoring in expanded mode + invalid-key error NOT masked:
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory())
            tmp_path = Path(tmp)
            db_path = tmp_path / "jobapplier.db"
            stack.enter_context(patch.object(config, "DATA_DIR", tmp_path))
            stack.enter_context(patch.object(config, "DB_PATH", db_path))
            stack.enter_context(patch.object(database, "DB_PATH", db_path))
            stack.enter_context(patch.object(socket, "getaddrinfo", side_effect=_fake_public_getaddrinfo))
            database.init_db()

            good_cand = {
                "title": "Data Engineer",
                "url": "https://boards.greenhouse.io/acme/jobs/101",
                "company": "Acme",
                "source": "greenhouse",
                "verify_query": True,
                "inline_details": {
                    "title": "Data Engineer",
                    "company": "Acme",
                    "url": "https://boards.greenhouse.io/acme/jobs/101",
                    "location": "Dayton, OH",
                    "description": "Build Python, SQL, AWS, and Snowflake data pipelines for analytics and enterprise data platforms across teams.",
                },
            }
            wrong_role_cand = {
                "title": "Account Executive",
                "url": "https://boards.greenhouse.io/acme/jobs/102",
                "company": "Acme",
                "source": "greenhouse",
                "verify_query": True,
                "inline_details": {
                    "title": "Account Executive",
                    "company": "Acme",
                    "url": "https://boards.greenhouse.io/acme/jobs/102",
                    "location": "Dayton, OH",
                    "description": "Manage enterprise software sales quota, territory accounts, and executive customer relationships nationwide.",
                },
            }

            class _FakeProfileRepo:
                def __init__(self, api_key: str):
                    self.api_key = api_key

                def get_profile(self):
                    return {
                        "base_resume_text": "Senior Data Engineer skilled in Python, SQL, AWS, Snowflake.",
                        "suggested_keywords": "",
                        "ai_provider": "gemini",
                        "ai_model": "gemini-2.5-flash",
                        "gemini_api_key": self.api_key,
                    }

                def cache_suggested_keywords_if_empty(self, kw):
                    pass

            class _FakeJobRepo:
                def __init__(self):
                    self.created = []

                def search_catalog_context(self):
                    return {"known_status_by_url": {}, "suppressed_fingerprints": set()}

                def create_job_if_available(self, **kwargs):
                    self.created.append(kwargs)
                    return {"outcome": "created", "job": {"id": len(self.created), **kwargs}}

            # Keyless run: produces deterministic_only scored match and skips wrong-role before scoring.
            keyless_jobs = _FakeJobRepo()
            with (
                patch("additional_sources.collect", return_value=[]),
                patch("public_job_feeds.collect", return_value=[]),
                patch("discovery_sources.collect", return_value=[]),
                patch("expanded_sources.collect_expanded_sources", return_value=[good_cand, wrong_role_cand]),
                patch.object(searcher, "search_yahoo_jobs", return_value=[]),
                patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
            ):
                res = searcher.run_job_search_and_matching(
                    "",
                    "Dayton, OH",
                    job_repository=keyless_jobs,
                    profile_repository=_FakeProfileRepo(""),
                    discovery_mode="expanded",
                )
            self.assertTrue(res["success"])
            self.assertEqual(1, res["jobs_added"])
            self.assertEqual(1, res["counts"]["deterministic_scored"])
            self.assertEqual(1, res["counts"]["hard_filtered"])
            self.assertIn("AI key not configured", keyless_jobs.created[0]["match_analysis"])

            # Invalid AI key present: must NOT silently mask AI authentication failure!
            keyed_jobs = _FakeJobRepo()
            with (
                patch("additional_sources.collect", return_value=[]),
                patch("public_job_feeds.collect", return_value=[]),
                patch("discovery_sources.collect", return_value=[]),
                patch("expanded_sources.collect_expanded_sources", return_value=[good_cand]),
                patch.object(searcher, "search_yahoo_jobs", return_value=[]),
                patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="bad-key", provider="gemini", model="gemini-2.5-flash")),
                patch.object(searcher, "analyze_job_matches_batch", return_value={"success": False, "error": "Invalid API key", "error_code": "authentication"}),
            ):
                err_res = searcher.run_job_search_and_matching(
                    "Data Engineer",
                    "Dayton, OH",
                    job_repository=keyed_jobs,
                    profile_repository=_FakeProfileRepo("bad-key"),
                    discovery_mode="expanded",
                )
            self.assertFalse(err_res["success"])
            self.assertEqual("authentication", err_res["failure_code"])
            self.assertEqual(0, len(keyed_jobs.created))

    def test_search_options_envelope_preserves_3_arg_defaults(self) -> None:
        self.assertEqual("Data Engineer", rq.encode_search_options("Data Engineer"))
        encoded = rq.encode_search_options("Data Engineer", search_scope="title_and_duties", expand_metro=True)
        self.assertTrue(encoded.startswith(rq.SEARCH_OPTIONS_PREFIX))
        inner, opts = rq.decode_search_options(encoded)
        self.assertEqual("Data Engineer", inner)
        self.assertEqual("title_and_duties", opts["search_scope"])
        self.assertTrue(opts["expand_metro"])
        self.assertFalse(opts["remote_only"])

    def test_negated_certification_guard_triggers_license_dealbreaker(self) -> None:
        profile = {
            "resume_mode": "healthcare",
            "base_resume_text": (
                "Healthcare Operations Manager (no active RN license). "
                "Lacks active RN license, expired PE license, non-CPA background, "
                "without PMP, unlicensed in nursing. Holds CISSP."
            ),
        }
        signals = pm.extract_candidate_profile_signals(profile)
        self.assertNotIn("Registered Nurse (RN)", signals["certifications"])
        self.assertNotIn("PE License", signals["certifications"])
        self.assertNotIn("CPA", signals["certifications"])
        self.assertNotIn("PMP", signals["certifications"])
        self.assertIn("CISSP", signals["certifications"])

        rn_job = {
            "title": "Clinical Nurse Manager",
            "location": "Dayton, OH",
            "description": "Requires active RN license and clinical leadership in inpatient care.",
        }
        fit = pm.score_job_against_profile(
            rn_job,
            signals,
            {"target_roles": ["Healthcare Operations Manager"], "locations": ["Dayton, OH"]},
        )
        self.assertIn("license_required:registered_nurse", fit["dealbreakers"])

        licensed_signals = pm.extract_candidate_profile_signals({
            "base_resume_text": "Clinical Manager holding an active RN license in Ohio."
        })
        self.assertIn("Registered Nurse (RN)", licensed_signals["certifications"])

    def test_title_and_duties_scope_awards_role_fit_score(self) -> None:
        signals = {"skills": ["Python", "SQL", "Snowflake"], "certifications": [], "clearance": ""}
        posting = {
            "title": "Member of Technical Staff",
            "location": "Dayton, OH",
            "description": (
                "About the role:\n"
                "This position is a Data Engineer role, responsible for building Snowflake and Python pipelines."
            ),
        }
        title_only_fit = pm.score_job_against_profile(
            posting,
            signals,
            {"target_roles": ["Data Engineer"], "locations": ["Dayton, OH"], "search_scope": "title"},
        )
        duties_fit = pm.score_job_against_profile(
            posting,
            signals,
            {"target_roles": ["Data Engineer"], "locations": ["Dayton, OH"], "search_scope": "title_and_duties"},
        )
        self.assertEqual(0, title_only_fit["sub_scores"]["role_fit"])
        self.assertGreaterEqual(duties_fit["sub_scores"]["role_fit"], 22)
        self.assertGreater(duties_fit["deterministic_score"], title_only_fit["deterministic_score"])

    def test_all_discovered_already_known_returns_no_new_matches(self) -> None:
        existing_url = "https://boards.greenhouse.io/acme/jobs/101"
        existing_cand = {
            "title": "Data Engineer",
            "url": existing_url,
            "company": "Acme",
            "source": "greenhouse",
            "verify_query": True,
            "inline_details": {
                "title": "Data Engineer",
                "company": "Acme",
                "url": existing_url,
                "location": "Dayton, OH",
                "description": "Build Python, SQL, AWS, and Snowflake data pipelines for analytics and enterprise data platforms.",
            },
        }

        class _FakeProfileRepo:
            def get_profile(self):
                return {
                    "base_resume_text": "Senior Data Engineer skilled in Python, SQL, AWS, Snowflake.",
                    "suggested_keywords": "Data Engineer",
                    "ai_provider": "gemini",
                    "ai_model": "gemini-2.5-flash",
                }

            def cache_suggested_keywords_if_empty(self, kw):
                pass

        class _FakeJobRepo:
            def search_catalog_context(self):
                return {
                    "known_status_by_url": {existing_url: "matched"},
                    "suppressed_fingerprints": set(),
                }

            def list_jobs(self, include_archived=False):
                return [{"url": existing_url, "status": "matched", "company": "Acme", "title": "Data Engineer"}]

            def create_job_if_available(self, **kwargs):
                raise AssertionError("Known posting must not be re-created")

        for unrelated_failure in (False, True):
            with self.subTest(unrelated_failure=unrelated_failure):
                def _fake_expanded(keywords, locations, health, check_cancelled, **_kwargs):
                    if unrelated_failure:
                        health["adzuna"]["source_failures"] = 1
                    return [dict(existing_cand)]

                with (
                    patch("additional_sources.collect", return_value=[]),
                    patch("public_job_feeds.collect", return_value=[]),
                    patch("discovery_sources.collect", return_value=[]),
                    patch("expanded_sources.collect_expanded_sources", side_effect=_fake_expanded),
                    patch.object(searcher, "search_yahoo_jobs", return_value=[]),
                    patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
                ):
                    res = searcher.run_job_search_and_matching(
                        "Data Engineer",
                        "Dayton, OH",
                        job_repository=_FakeJobRepo(),
                        profile_repository=_FakeProfileRepo(),
                        discovery_mode="expanded",
                    )

                self.assertTrue(res["success"])
                self.assertEqual(0, res["jobs_added"])
                self.assertEqual(1, res["counts"]["known"])
                self.assertEqual("already_known", res["zero_result_outcome"]["classification"])
                if unrelated_failure:
                    self.assertEqual("partial_results", res["outcome"])
                else:
                    self.assertEqual("no_new_matches", res["outcome"])
                from search_run_repository import minimized_search_result

                minimized = minimized_search_result(res)
                self.assertEqual("already_known", minimized["zero_result_outcome"]["classification"])
                self.assertEqual(1, minimized["zero_result_outcome"]["metrics"]["known"])

    def test_plain_text_suppresses_multi_escaped_script_tags(self) -> None:
        raw = "&amp;amp;lt;script&amp;amp;gt;alert(1)&amp;amp;lt;/script&amp;amp;gt;"
        cleaned = searcher._plain_text(raw)
        self.assertNotIn("<script", cleaned.lower())
        self.assertNotIn("</script", cleaned.lower())
        self.assertNotIn("alert(1)", cleaned)
        self.assertEqual("Data & AI", searcher._plain_text("&lt;p&gt;Data &amp;amp; AI&lt;/p&gt;"))
        self.assertFalse(hasattr(searcher, "get_db_connection"))

    def test_searcher_pipeline_guards_and_cursor_forwarding(self) -> None:
        import ats_detail_extractors as extractors

        # 1. Adzuna snippet guard: is_snippet_only=True must not return status="ok".
        snippet_html = (
            "<html><head>"
            "<meta name='description' content='Short aggregator snippet that happens to exceed eighty characters for testing purposes only.'>"
            "<meta property='og:site_name' content='Acme'>"
            "</head><body><h1>Data Engineer</h1></body></html>"
        )
        with (
            patch.object(socket, "getaddrinfo", side_effect=_fake_public_getaddrinfo),
            patch.object(extractors, "_http_get_bytes", return_value=(snippet_html.encode("utf-8"), "https://www.adzuna.com/land/ad/999")),
            patch.object(searcher, "_scrape_job_details_browser", return_value={}),
        ):
            outcome = searcher.inspect_job_posting("https://www.adzuna.com/land/ad/999")
        self.assertNotEqual("ok", outcome["status"])

        # 2. hybrid_feeds opt-in provider_health includes CAREERTRELLIS_ENABLE_UDAYTON=1.
        profile_repo = Mock()
        profile_repo.get_profile.return_value = {
            "base_resume_text": "Data Engineer with Python and SQL experience.",
            "suggested_keywords": "Data Engineer",
            "ai_provider": "gemini",
            "ai_model": "gemini-2.5-flash",
        }
        job_repo = Mock()
        job_repo.search_catalog_context.return_value = {
            "known_status_by_url": {},
            "suppressed_fingerprints": set(),
        }
        with (
            patch.dict("os.environ", {"CAREERTRELLIS_ENABLE_UDAYTON": "1"}, clear=False),
            patch("additional_sources.collect", return_value=[]) as add_collect,
            patch("public_job_feeds.collect", return_value=[]),
            patch("discovery_sources.collect", return_value=[]) as disc_collect,
            patch.object(searcher, "search_yahoo_jobs", return_value=[]),
            patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
        ):
            hyb_res = searcher.run_job_search_and_matching(
                "Data Engineer",
                "Dayton, OH",
                job_repository=job_repo,
                profile_repository=profile_repo,
                discovery_mode="hybrid_feeds",
                expand_metro=False,
            )
        self.assertTrue(hyb_res["success"])
        self.assertIn("udayton", add_collect.call_args.args[2])
        self.assertNotIn("expand_metro", disc_collect.call_args.kwargs)

        # 3. Workday cursor preloading/persisting and expand_metro forwarding in expanded mode.
        preloaded_seen: list[str] = []
        persisted_updates: dict[str, tuple[int, str]] = {}

        class _CursorJobRepo:
            def search_catalog_context(self):
                return {"known_status_by_url": {}, "suppressed_fingerprints": set()}

            def get_cursor(self, key: str):
                preloaded_seen.append(key)
                if key == "workday:leidos:External":
                    return {"last_cursor_page": 1, "last_seen_published_at": ""}
                return None

            def set_cursor(self, key: str, page: int, last_seen: str = ""):
                persisted_updates[key] = (page, last_seen)

        def _fake_expanded_cursors(keywords, locations, health, check_cancelled, **kwargs):
            store = kwargs["cursor_store"]
            store["workday:leidos:External"] = {"last_cursor_page": 2, "last_seen_published_at": "2026-12-17"}
            store["themuse"] = {"last_cursor_page": 1, "last_seen_published_at": ""}
            return []

        with (
            patch("additional_sources.collect", return_value=[]),
            patch("public_job_feeds.collect", return_value=[]),
            patch("discovery_sources.collect", return_value=[]) as disc_collect_exp,
            patch("expanded_sources.collect_expanded_sources", side_effect=_fake_expanded_cursors) as exp_collect,
            patch.object(searcher, "search_yahoo_jobs", return_value=[]),
            patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
        ):
            exp_res = searcher.run_job_search_and_matching(
                "Data Engineer",
                "Dayton, OH",
                job_repository=_CursorJobRepo(),
                profile_repository=profile_repo,
                discovery_mode="expanded",
                expand_metro=True,
            )
        self.assertTrue(exp_res["success"])
        self.assertIn("themuse", preloaded_seen)
        self.assertIn("usajobs", preloaded_seen)
        self.assertIn("adzuna", preloaded_seen)
        self.assertIn("workday:leidos:External", preloaded_seen)
        self.assertEqual((2, "2026-12-17"), persisted_updates["workday:leidos:External"])
        self.assertEqual((1, ""), persisted_updates["themuse"])
        self.assertTrue(exp_collect.call_args.kwargs["expand_metro"])
        self.assertTrue(disc_collect_exp.call_args.kwargs["expand_metro"])

    def test_end_to_end_title_and_duties_keyless_awards_role_fit_in_fit_breakdown(self) -> None:
        duties_url = "https://boards.greenhouse.io/acme/jobs/777"
        duties_cand = {
            "title": "Member of Technical Staff",
            "url": duties_url,
            "company": "Acme",
            "source": "greenhouse",
            "verify_query": True,
            "inline_details": {
                "title": "Member of Technical Staff",
                "company": "Acme",
                "url": duties_url,
                "location": "Dayton, OH",
                "description": (
                    "About the role:\n"
                    "This position is a Data Engineer role, responsible for daily operations and quality control in Dayton, OH."
                ),
            },
        }

        class _DutiesProfileRepo:
            def get_profile(self):
                return {
                    "base_resume_text": "Experienced Operations Specialist based in Dayton, OH.",
                    "suggested_keywords": "Data Engineer",
                    "ai_provider": "gemini",
                    "ai_model": "gemini-2.5-flash",
                }

            def cache_suggested_keywords_if_empty(self, kw):
                pass

        class _DutiesJobRepo:
            def __init__(self):
                self.created = []
                self.provenance_records = []

            def search_catalog_context(self):
                return {"known_status_by_url": {}, "suppressed_fingerprints": set()}

            def create_job_if_available(self, **kwargs):
                self.created.append(kwargs)
                return {"outcome": "created", "job": {"id": len(self.created), **kwargs}}

            def upsert_job_provenance(self, payload):
                self.provenance_records.append(payload)

        job_repo = _DutiesJobRepo()
        with (
            patch.object(socket, "getaddrinfo", side_effect=_fake_public_getaddrinfo),
            patch("additional_sources.collect", return_value=[]),
            patch("public_job_feeds.collect", return_value=[]),
            patch("discovery_sources.collect", return_value=[]),
            patch("expanded_sources.collect_expanded_sources", return_value=[duties_cand]),
            patch.object(searcher, "search_yahoo_jobs", return_value=[]),
            patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
        ):
            res = searcher.run_job_search_and_matching(
                "Data Engineer",
                "Dayton, OH",
                job_repository=job_repo,
                profile_repository=_DutiesProfileRepo(),
                search_scope="title_and_duties",
                discovery_mode="expanded",
            )

        self.assertTrue(res["success"])
        self.assertEqual(1, res["jobs_added"])
        self.assertEqual(1, len(job_repo.provenance_records))
        fit_breakdown = job_repo.provenance_records[0]["fit_breakdown"]
        self.assertGreaterEqual(fit_breakdown["sub_scores"]["role_fit"], 22)
        self.assertEqual("deterministic_only", fit_breakdown["score_source"])


if __name__ == "__main__":
    unittest.main()
