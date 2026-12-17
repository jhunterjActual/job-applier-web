"""Explicit backlog verification suite mapped 1:1 to COV-01 through COV-15."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.request

from fastapi.testclient import TestClient

import additional_sources
import app as app_module
import ats_detail_extractors as extractors
import candidate_filters as cf
import config
import database
import discovery_repository
import discovery_sources
import employer_registry
import expanded_sources as es
import profile_matcher as pm
import role_queries as rq
import search_benchmark
from search_run_repository import minimized_search_result
import searcher
import source_diagnostics


BACKEND_DIR = Path(__file__).resolve().parent
DOCS_QUALITY_DIR = BACKEND_DIR.parent / "docs" / "search-quality"
SCRIPTS_DIR = BACKEND_DIR.parent / "scripts"


def _fake_public_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))]


class _FakeResponse:
    def __init__(self, body: bytes | str, *, url: str = "https://example.com/", status: int = 200):
        self._raw = body.encode("utf-8") if isinstance(body, str) else body
        self._stream = io.BytesIO(self._raw)
        self._url = url
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._stream.read(n)

    def read1(self, n: int = -1) -> bytes:
        return self._stream.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class CovBacklogVerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._stack = ExitStack()
        self.addCleanup(self._stack.close)
        self.temp_dir = self._stack.enter_context(tempfile.TemporaryDirectory())
        self.data_path = Path(self.temp_dir)
        self.db_path = self.data_path / "jobapplier.db"
        self._stack.enter_context(patch.object(config, "DATA_DIR", self.data_path))
        self._stack.enter_context(patch.object(config, "DB_PATH", self.db_path))
        self._stack.enter_context(patch.object(config, "UPLOAD_DIR", self.data_path / "uploads"))
        self._stack.enter_context(patch.object(config, "OUTPUT_DIR", self.data_path / "output"))
        self._stack.enter_context(patch.object(database, "DB_PATH", self.db_path))
        self._stack.enter_context(patch.object(socket, "getaddrinfo", side_effect=_fake_public_getaddrinfo))
        es.clear_circuit_breakers()
        database.init_db()

    def test_cov_01_udayton_pageup_detail_dedup_and_opt_in(self) -> None:
        self.assertEqual((), additional_sources.ENABLED)
        self.assertIn("udayton", source_diagnostics.ALLOWED_PROVIDERS)
        self.assertEqual((), additional_sources.enabled_providers())

        # Opt-in via env activates udayton while default stays ().
        with patch.dict(os.environ, {"CAREERTRELLIS_ENABLE_UDAYTON": "1"}, clear=False):
            self.assertEqual(("udayton",), additional_sources.enabled_providers())

            page1 = (
                '<a class="job-link" href="/en-us/job/501122/data-engineer">Data Engineer</a>'
                '<a class="more-link" href="/en-us/listing/?page=2">More</a>'
            )
            page2 = (
                '<a class="job-link" href="/en-us/job/501122/data-engineer">Data Engineer</a>'
                '<a class="job-link" href="/en-us/job/501123/ai-architect">AI Architect</a>'
            )

            def fake_open(req, timeout=None):
                return _FakeResponse(page1 if "page=1" in req.full_url else page2, url=req.full_url)

            health = {"udayton": {"partial_results": {}}}
            with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
                rows = additional_sources.collect(["Data Engineer", "AI Architect"], ["Dayton, OH"], health, lambda: None)
            # Requisition 501122 appeared on both pages -> deduplicated to 1 entry + 501123 = 2 total.
            self.assertEqual(2, len(rows))
            self.assertEqual(["501122", "501123"], [r["requisition_id"] for r in rows])

        # PageUp detail parser preserves work_location, closing date, clearance, citizenship.
        ud_html = """
        <html><body>
          <h1>Data Engineer</h1>
          <span class="work-location">Dayton, OH (Main Campus)</span>
          <div class="job-details">
            <p>Build data pipelines for university research. Closing Date: December 31, 2026.</p>
            <p>Requires Secret security clearance and U.S. citizenship is required due to ITAR controls.</p>
          </div>
        </body></html>
        """
        outcome = extractors.extract_udayton_detail(
            "https://employment.udayton.edu/en-us/job/501122/data-engineer",
            html_text=ud_html,
        )
        self.assertEqual("ok", outcome["status"])
        self.assertEqual("Dayton, OH (Main Campus)", outcome["details"]["work_location"])
        self.assertEqual("501122", outcome["details"]["requisition_id"])
        self.assertIn("Security clearance", outcome["details"]["clearance"])
        self.assertIn("US citizenship", outcome["details"]["citizenship"])
        self.assertIn("December 31, 2026", outcome["details"]["closing_date"])

    def test_cov_02_ziprecruiter_mcp_detail_vs_card_and_opt_in(self) -> None:
        self.assertEqual((), additional_sources.ENABLED)
        self.assertIn("ziprecruiter", source_diagnostics.ALLOWED_PROVIDERS)
        with patch.dict(os.environ, {"CAREERTRELLIS_ENABLE_ZIPRECRUITER": "1"}, clear=False):
            self.assertEqual(("ziprecruiter",), additional_sources.enabled_providers())

        mcp_json = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "isError": False,
                "structuredContent": {
                    "status": "OK",
                    "meta": {"count": 1, "total": 10, "limit": 5},
                    "results": [
                        {
                            "title": "Software Engineer",
                            "company": "Buckeye Systems",
                            "location": "Dayton, OH",
                            "is_remote": False,
                            "job_redirect_url": "https://www.ziprecruiter.com/c/Buckeye/Job/SWE?jid=zr-9876",
                        }
                    ],
                },
            },
        })
        cands, limited = additional_sources.parse_zip_response(mcp_json, 1)
        self.assertTrue(limited)
        self.assertEqual(1, len(cands))
        self.assertTrue(cands[0]["needs_detail_inspection"])
        self.assertEqual("zr-9876", cands[0]["requisition_id"])

        # Card snippet only MUST NOT pass as full validated detail:
        snippet_html = '<html><head><meta name="description" content="Short snippet only"></head><body><h1>Software Engineer</h1><span class="hiring_company">Buckeye Systems</span></body></html>'
        snippet_outcome = extractors.extract_ziprecruiter_detail(cands[0]["url"], html_text=snippet_html)
        self.assertEqual("api_unavailable", snippet_outcome["status"])
        self.assertTrue(snippet_outcome["details"]["is_snippet_only"])

        # Full JSON-LD posting passes cleanly:
        full_html = """
        <html><head><script type="application/ld+json">
          {"@type": "JobPosting", "title": "Software Engineer",
           "hiringOrganization": {"name": "Buckeye Systems"},
           "jobLocation": {"address": {"addressLocality": "Dayton", "addressRegion": "OH"}},
           "description": "Design and maintain Python and PostgreSQL microservices for regional logistics systems."}
        </script></head></html>
        """
        full_outcome = extractors.extract_ziprecruiter_detail(cands[0]["url"], html_text=full_html)
        self.assertEqual("ok", full_outcome["status"])
        self.assertFalse(full_outcome["details"]["is_snippet_only"])
        self.assertEqual("json_ld", full_outcome["details"]["detail_source"])

    def test_cov_03_client_filtering_roles_and_duty_scope(self) -> None:
        self.assertTrue(cf.role_matches("Software Engineer - Data", ["Data Engineer"]))
        self.assertFalse(cf.role_matches("Forward Deployed Engineer, Internal Data Products", ["Data Engineer"]))
        self.assertFalse(cf.role_matches("Enterprise Solutions Architect", ["Enterprise Architect"]))
        self.assertTrue(cf.detail_location_matches({"description": "Remote - U.S. eligible."}, ["US remote"]))
        self.assertTrue(cf.detail_location_matches({"description": "Remote (OH) position."}, ["OH remote"]))

        details = {
            "title": "Technical Specialist",
            "description": "About the role:\nYou will serve as a Data Engineer.\nEqual Opportunity Employer: Data Engineer.",
        }
        self.assertFalse(cf.matches_role_scope(details, ["Data Engineer"], search_scope="title"))
        self.assertTrue(cf.matches_role_scope(details, ["Data Engineer"], search_scope="title_and_duties"))

    def test_cov_04_audience_driven_employer_registry_and_workday(self) -> None:
        self.assertEqual(15, len(discovery_sources.CATALOG))
        boards = employer_registry.load_employer_boards()
        regions = {b["region"] for b in boards}
        providers = {b["provider"] for b in boards}
        self.assertIn("us_ohio", regions)
        self.assertIn("workday", providers)
        self.assertIn("greenhouse", providers)
        self.assertIn("ashby", providers)

        workday_boards = [b for b in boards if b["provider"] == "workday"][:1]
        cxs_resp = json.dumps({
            "total": 1,
            "jobPostings": [{
                "title": "Data Engineer",
                "externalPath": "/job/Dayton-OH/Data-Engineer_R-112233",
                "locationsText": "Dayton, OH",
                "bulletFields": ["R-112233"],
            }],
        }).encode("utf-8")

        with patch.object(urllib.request.OpenerDirector, "open", return_value=_FakeResponse(cxs_resp)):
            cands = es._collect_workday_boards(workday_boards, ["Data Engineer"], ["Dayton, OH"], es.ThreadSafeBudget(), {}, {})
        self.assertEqual(1, len(cands))
        self.assertEqual("workday", cands[0]["source"])

    def test_cov_05_jobaps_dayton_openings_and_class_spec_rejection(self) -> None:
        self.assertEqual((("Dayton", "https://jobapscloud.com/Dayton/"),), es.JOBAPS_TENANTS)
        html = """
        <table>
          <tr><td><a href="/Dayton/sup/BulPreview.asp?R1=26&R2=0100&R3=002">Systems Analyst</a></td><td>Dayton, OH</td><td>$78,000/yr</td><td>Open Until Filled</td></tr>
          <tr><td><a href="/Dayton/ClassSpecs.asp?R1=26&R2=0100&R3=002">Systems Analyst Class Spec</a></td><td>Dayton, OH</td><td>$78,000</td><td>Continuous</td></tr>
        </table>
        """
        with patch.object(urllib.request.OpenerDirector, "open", return_value=_FakeResponse(html, url="https://jobapscloud.com/Dayton/")):
            health: dict = {}
            cands = es.JobApsConnector().collect(["Systems Analyst"], ["Dayton, OH"], es.ThreadSafeBudget(), health)
        self.assertEqual(1, len(cands))
        self.assertEqual("26-0100-002", cands[0]["requisition_id"])
        self.assertEqual("jobaps", cands[0]["source"])
        self.assertIn("R1=26", cands[0]["url"])
        self.assertIn("R2=0100", cands[0]["url"])
        self.assertIn("R3=002", cands[0]["url"])

    def test_cov_06_usajobs_search_api_and_federal_metadata(self) -> None:
        payload = json.dumps({
            "SearchResult": {
                "SearchResultCountAll": 1,
                "SearchResultItems": [{
                    "MatchedObjectId": "9001",
                    "MatchedObjectDescriptor": {
                        "PositionID": "WP-26-9001",
                        "PositionTitle": "Systems Engineer",
                        "OrganizationName": "Air Force Research Laboratory",
                        "DepartmentName": "Department of the Air Force",
                        "PositionURI": "https://www.usajobs.gov/job/9001000",
                        "PositionLocationDisplay": "Wright-Patterson AFB, OH",
                        "PositionRemuneration": [{"MinimumRange": "115000", "MaximumRange": "149000", "RateIntervalCode": "PA"}],
                        "PositionSchedule": [{"Name": "Full-time"}],
                        "QualificationSummary": "Systems engineering and defense acquisition experience.",
                        "ApplicationCloseDate": "2026-12-30T23:59:59Z",
                        "UserArea": {"Details": {
                            "LowGrade": "13", "HighGrade": "13",
                            "HiringPath": ["public"],
                            "SecurityClearance": "Top Secret",
                            "CitizenshipRequired": "US Citizenship Required",
                            "RemoteIndicator": False, "TeleworkEligible": True,
                            "JobSummary": "Support AFRL avionics systems engineering at Wright-Patterson AFB.",
                        }},
                    },
                }],
            }
        }).encode("utf-8")
        with patch.object(urllib.request.OpenerDirector, "open", return_value=_FakeResponse(payload)):
            cands = es.USAJOBSAdapter().collect(
                ["Systems Engineer"], ["Wright-Patterson AFB, OH"], es.ThreadSafeBudget(), {},
                api_key="usa-key", user_agent="dev@example.com",
            )
        self.assertEqual(1, len(cands))
        details = cands[0]["inline_details"]
        self.assertEqual("Top Secret", details["clearance"])
        self.assertIn("US Citizenship", details["citizenship"])
        self.assertEqual("hybrid", details["work_arrangement"])  # TeleworkEligible=True, RemoteIndicator=False
        self.assertEqual("2026-12-30T23:59:59Z", details["expires_at"])

    def test_cov_07_adzuna_attribution_and_snippet_detail_guard(self) -> None:
        payload = json.dumps({
            "count": 1,
            "results": [{
                "id": "adz-77",
                "title": "Data Engineer",
                "company": {"display_name": "Ohio Tech"},
                "location": {"display_name": "Dayton, OH"},
                "redirect_url": "https://www.adzuna.com/land/ad/77",
                "description": "Short aggregator snippet only.",
                "salary_min": 100000, "salary_max": 120000,
                "contract_time": "full_time",
            }],
        }).encode("utf-8")
        with patch.object(urllib.request.OpenerDirector, "open", return_value=_FakeResponse(payload)):
            cands = es.AdzunaAdapter().collect(
                ["Data Engineer"], ["Dayton, OH"], es.ThreadSafeBudget(), {},
                app_id="aid", app_key="akey",
            )
        self.assertEqual(1, len(cands))
        self.assertEqual("adzuna", cands[0]["source"])
        self.assertIsNone(cands[0]["inline_details"])
        self.assertTrue(cands[0]["needs_detail_inspection"])

        # inspect_job_posting on snippet-only Adzuna target never returns ok without full details.
        with (
            patch.object(extractors, "_http_get_bytes", return_value=(b"<html><meta name='description' content='short snippet'></html>", "https://www.adzuna.com/land/ad/77")),
            patch.object(searcher, "_scrape_job_details_browser", return_value={}),
        ):
            outcome = searcher.inspect_job_posting("https://www.adzuna.com/land/ad/77")
        self.assertNotEqual("ok", outcome["status"])

    def test_cov_08_partner_matrix_and_open_public_feeds(self) -> None:
        for partner in ("indeed", "linkedin", "handshake", "ihire"):
            info = es.PARTNER_CAPABILITY_MATRIX[partner]
            self.assertFalse(info["outbound_search_supported"])
            self.assertFalse(info["employer_publishing_api_grants_search"])
            self.assertTrue(info["manual_url_import_supported"])
            self.assertEqual(partner, searcher.provider_for_url(f"https://www.{partner}.com/jobs/123"))

        remotive = es.parse_remotive_payload(json.dumps({
            "jobs": [{
                "id": 1, "title": "Data Engineer", "company_name": "OpenCo",
                "url": "https://remotive.com/remote-jobs/data-engineer-1",
                "candidate_required_location": "USA",
                "description": "<p>Build distributed Python and SQL data pipelines for cloud analytics workloads and enterprise platforms.</p>",
            }]
        }))
        self.assertEqual(1, len(remotive))
        self.assertEqual("remotive", remotive[0]["source"])

    def test_cov_09_managed_web_discovery_serper_serpapi_brave(self) -> None:
        # Serper worker isolation preserved alongside SerpAPI and Brave under strict per-run caps.
        self.assertEqual("", config.get_serper_api_key())
        self.assertEqual(4, es.MAX_SERPAPI_REQUESTS)
        self.assertEqual(6, es.MAX_BRAVE_REQUESTS)

        serp_json = json.dumps({"jobs_results": [{
            "job_id": "s1", "title": "Data Engineer", "company_name": "Acme",
            "location": "Remote", "apply_options": [{"link": "https://boards.greenhouse.io/acme/jobs/1"}],
        }]}).encode("utf-8")
        brave_json = json.dumps({"web": {"results": [{
            "title": "Data Engineer", "url": "https://jobs.ashbyhq.com/acme/11111111-1111-1111-1111-111111111111",
        }]}}).encode("utf-8")

        def fake_open(req, timeout=None):
            return _FakeResponse(serp_json if "serpapi.com" in req.full_url else brave_json, url=req.full_url)

        budget = es.ThreadSafeBudget()
        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            sh: dict = {}
            bh: dict = {}
            s_rows = es.SerpAPIAdapter().collect(["Data Engineer"], ["Remote"], budget, sh, api_key="serp-k")
            b_rows = es.BraveSearchAdapter().collect(["Data Engineer"], ["Remote"], budget, bh, api_key="brave-k")
        self.assertEqual(1, len(s_rows))
        self.assertEqual(1, len(b_rows))
        self.assertEqual(1, sh["coverage_metadata_matches"])
        self.assertEqual(1, bh["coverage_metadata_matches"])

    def test_cov_10_truncation_diagnostics_cursors_and_scoring_counters(self) -> None:
        repo = discovery_repository.SQLiteDiscoveryRepository(database.get_db_connection)
        repo.set_cursor("themuse", 2, "2026-12-12T00:00:00Z")
        self.assertEqual(2, repo.get_cursor("themuse")["last_cursor_page"])

        minimized = minimized_search_result({
            "success": True,
            "outcome": "matches_saved",
            "jobs_added": 2,
            "counts": {
                "discovered": 20, "inspected": 15, "accepted": 8, "known": 2, "filtered": 10, "saved": 2,
                "hard_filtered": 7, "below_minimum": 3, "scoring_errors": 0,
                "deterministic_scored": 5, "dedup_merged": 4, "uncertain_duplicates": 1,
            },
            "provider_health": {
                "workday": {
                    "source_attempts": 2, "coverage_pages_read": 2, "coverage_rows_read": 25,
                    "coverage_advertised_rows": 40, "coverage_role_excluded": 10,
                    "coverage_location_excluded": 5, "accepted": 3, "candidate_budget_exhausted": True,
                }
            },
            "provider_alerts": [],
        })
        self.assertIn("source_coverage", minimized)
        self.assertTrue(minimized["source_coverage"]["providers"]["workday"]["capped"])
        self.assertEqual(7, minimized["counts"]["hard_filtered"])
        self.assertEqual(4, minimized["counts"]["dedup_merged"])
        self.assertLess(len(json.dumps(minimized).encode("utf-8")), 16 * 1024)

    def test_cov_11_posting_identity_cross_source_dedup_and_provenance(self) -> None:
        cands = [
            {
                "title": "AI Architect", "company": "Acme Inc.", "requisition_id": "REQ-500",
                "url": "https://www.adzuna.com/land/ad/500", "source": "adzuna", "location": "Remote",
                "posted_at": "2026-12-10T00:00:00Z",
            },
            {
                "title": "AI Architect", "company": "Acme", "requisition_id": "REQ-500",
                "url": "https://boards.greenhouse.io/acme/jobs/500", "source": "greenhouse", "location": "Remote",
                "description": "Design production AI systems and enterprise RAG platforms.",
                "posted_at": "2026-12-08T00:00:00Z",
            },
        ]
        consolidated, stats = pm.consolidate_cross_source_duplicates(cands)
        self.assertEqual(1, len(consolidated))
        self.assertEqual(1, stats["dedup_merged"])
        prov = consolidated[0]["provenance"]
        self.assertEqual("greenhouse", prov["primary_source"])
        self.assertEqual(["adzuna"], prov["also_seen_on"])

        repo = discovery_repository.SQLiteDiscoveryRepository(database.get_db_connection)
        repo.upsert_job_provenance({
            "url": consolidated[0]["url"],
            "requisition_id": "REQ-500",
            "primary_source": "greenhouse",
            "also_seen_on": ["adzuna"],
            "first_seen_at": prov["first_seen_at"],
            "last_seen_at": prov["last_seen_at"],
            "uncertain_duplicate": False,
            "fit_breakdown": {"deterministic_score": 88, "score_source": "deterministic_only"},
            "freshness": {"label": "Recent (<7d)"},
        })
        loaded = repo.get_job_provenance_map([consolidated[0]["url"]])
        self.assertIn(consolidated[0]["url"], loaded)
        self.assertEqual(["adzuna"], loaded[consolidated[0]["url"]]["also_seen_on"])

    def test_cov_12_independent_reference_benchmark_metrics(self) -> None:
        sq_path = SCRIPTS_DIR / "search_quality.py"
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        spec = importlib.util.spec_from_file_location("search_quality", sq_path)
        sq = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sq)

        reference = json.loads((DOCS_QUALITY_DIR / "reference-v1.json").read_text(encoding="utf-8"))
        obs_title = sq.replay(reference, BACKEND_DIR / "candidate_filters.py", role_scope="title")
        obs_aff = sq.replay(reference, BACKEND_DIR / "candidate_filters.py", role_scope="title_or_affirmative_description")
        rep_title = sq.evaluate(reference, obs_title)
        rep_aff = sq.evaluate(reference, obs_aff)
        comparison = sq.compare(rep_title, rep_aff, reference["thresholds"])
        self.assertTrue(comparison["non_regression_pass"])
        self.assertTrue(comparison["improvement_pass"])
        # Verify narrow Software Engineer - Data gain on reference-v1:
        self.assertEqual(1.0, rep_title["cells"]["data-engineer-us-remote"]["known_set_recall"])

        # Full observation metrics check (precision_at_10, duplicate_rate, detail_success_rate, latency_ms, cost):
        def _dedup_open_relevant_ids(cell: dict) -> list[str]:
            seen_identities: set[str] = set()
            ids: list[str] = []
            for j in cell["jobs"]:
                if not (j["relevant"] and j["status"] == "open"):
                    continue
                ident = j.get("identity") or j["id"]
                if ident in seen_identities:
                    continue
                seen_identities.add(ident)
                ids.append(j["id"])
            return ids

        sample_obs = {
            "reference_version": reference["version"],
            "kind": "end_to_end_test",
            "cells": [
                {
                    "id": cell["id"],
                    "ranked_ids": _dedup_open_relevant_ids(cell),
                    "http_attempts": 10,
                    "detail_attempts": 4,
                    "detail_successes": 4,
                    "latency_ms": 120.5,
                }
                for cell in reference["cells"]
            ],
        }
        eval_report = sq.evaluate(reference, sample_obs)
        for cell_rep in eval_report["cells"].values():
            self.assertEqual(0.0, cell_rep["duplicate_rate"])
            self.assertEqual(0.0, cell_rep["stale_rate"])
            self.assertEqual(1.0, cell_rep["detail_success_rate"])
            self.assertGreater(cell_rep["precision_at_10"], 0.0)

        # Verify search_quality.evaluate() detects duplicate identities when un-deduplicated:
        undup_obs = {
            "reference_version": reference["version"],
            "kind": "end_to_end_test",
            "cells": [
                {
                    "id": cell["id"],
                    "ranked_ids": [j["id"] for j in cell["jobs"] if j["relevant"] and j["status"] == "open"],
                    "http_attempts": 10,
                    "detail_attempts": 4,
                    "detail_successes": 4,
                    "latency_ms": 120.5,
                }
                for cell in reference["cells"]
            ],
        }
        undup_report = sq.evaluate(reference, undup_obs)
        for cell_rep in undup_report["cells"].values():
            self.assertAlmostEqual(1 / 3, cell_rep["duplicate_rate"])

        # Verify full end-to-end v1 observations & expanded v2 benchmark + dealbreakers.
        v2_path = DOCS_QUALITY_DIR / "reference-expanded-v2.json"
        if v2_path.exists():
            v2_ref = json.loads(v2_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(v2_ref.get("cells", [])), 3)

        v1_obs = search_benchmark.run_v1_observations_comparison()
        self.assertTrue(v1_obs["comparison"]["accepted"])
        after_cells = v1_obs["after_report"]["cells"]
        self.assertEqual(6, len(after_cells))
        for cell_id, cell_rep in after_cells.items():
            self.assertEqual(1.0, cell_rep["known_set_recall"], msg=cell_id)
            self.assertEqual(0.0, cell_rep["duplicate_rate"], msg=cell_id)

        v2_bench = search_benchmark.run_expanded_v2_benchmark()
        self.assertTrue(v2_bench["comparison"]["accepted"])
        self.assertTrue(v2_bench["updated"]["dealbreakers_verified"])
        self.assertEqual([], v2_bench["updated"]["dealbreaker_mismatches"])
        prof_d = next(
            p
            for p in v2_bench["updated"]["profiles"]
            if p["profile_id"] == "profile-d-healthcare-nursing-ops-ohio"
        )
        self.assertGreaterEqual(prof_d["dealbreaker_detection_count"], 1)
        self.assertTrue(prof_d["dealbreakers_verified"])

    def test_cov_13_geography_metro_expansion_and_sparse_market(self) -> None:
        # Strict default vs opt-in metro expansion:
        self.assertFalse(cf.location_matches({"location": "Beavercreek, OH"}, ["Dayton, OH"], expand_metro=False))
        self.assertTrue(cf.location_matches({"location": "Beavercreek, OH"}, ["Dayton, OH"], expand_metro=True))

        with TestClient(app_module.app, base_url="http://localhost") as client:
            plan_default = client.post("/api/jobs/search/plan", json={
                "keywords": "Data Engineer", "location": "Dayton, OH",
            }).json()
            self.assertFalse(plan_default.get("expand_metro", False))
            self.assertEqual([], plan_default.get("expanded_locations", []))

            plan_metro = client.post("/api/jobs/search/plan", json={
                "keywords": "Data Engineer", "location": "Dayton, OH", "expand_metro": True,
            }).json()
            self.assertTrue(plan_metro["expand_metro"])
            self.assertIn("Beavercreek, OH", plan_metro["expanded_locations"])
            self.assertIn("Wright-Patterson AFB, OH", plan_metro["expanded_locations"])

        # Sparse market vs filter_excluded distinction:
        sparse = pm.classify_zero_result_outcome({"workday": {"source_empty": 4}}, discovered=0, locations=["Dayton, OH"])
        excluded = pm.classify_zero_result_outcome({"workday": {"coverage_location_excluded": 6}}, discovered=6, locations=["Dayton, OH"])
        self.assertEqual("sparse_market", sparse["classification"])
        self.assertEqual("filter_excluded", excluded["classification"])

    def test_cov_14_api_first_detail_extractors_and_zero_result_recovery(self) -> None:
        gh_json = json.dumps({
            "id": 98765,
            "title": "Data Engineer",
            "company_name": "Acme Cloud",
            "location": {"name": "Remote, US"},
            "content": "&lt;p&gt;Design Python, SQL, and AWS data platforms with strong governance and distributed cloud engineering.&lt;/p&gt;",
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/98765",
        }).encode("utf-8")

        def fake_open(req, timeout=None):
            self.assertIn("boards-api.greenhouse.io/v1/boards/acme/jobs/98765", req.full_url)
            return _FakeResponse(gh_json, url=req.full_url)

        with (
            patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open),
            patch.object(searcher, "_scrape_job_details_browser", side_effect=AssertionError("Playwright must not run when API-first succeeds")),
        ):
            outcome = searcher.inspect_job_posting("https://boards.greenhouse.io/acme/jobs/98765")
        self.assertEqual("ok", outcome["status"])
        self.assertNotIn("<p>", outcome["details"]["description"])
        self.assertIn("Design Python, SQL, and AWS", outcome["details"]["description"])

        # Zero-result recovery hints preserved in minimized_search_result:
        zro = pm.classify_zero_result_outcome({"greenhouse": {"source_empty": 2}}, locations=["Dayton, OH"])
        minimized = minimized_search_result({
            "success": True, "outcome": "no_results", "jobs_added": 0,
            "zero_result_outcome": zro, "provider_alerts": [],
        })
        self.assertEqual("sparse_market", minimized["zero_result_outcome"]["classification"])
        self.assertGreaterEqual(len(minimized["zero_result_outcome"]["recovery_hints"]), 3)

    def test_cov_15_end_to_end_expanded_pipeline_and_keyless_acceptance(self) -> None:
        profile_repo = Mock()
        profile_repo.get_profile.return_value = {
            "base_resume_text": "Senior Data Architect & Data Engineer experienced in Python, SQL, AWS, Snowflake, and Terraform.",
            "suggested_keywords": "",
            "ai_provider": "gemini",
            "ai_model": "gemini-2.5-flash",
            "gemini_api_key": "",
        }
        job_repo = discovery_repository.SQLiteDiscoveryRepository(database.get_db_connection)

        # Two duplicates across Remotive + Greenhouse (same req_id) + 1 Workday Dayton metro posting
        remotive_cand = es.make_candidate(
            title="Data Engineer",
            company="Acme",
            url="https://remotive.com/remote-jobs/acme-data-engineer",
            source="remotive",
            requisition_id="ACME-42",
            location="USA",
            work_arrangement="remote",
            inline_details={
                "title": "Data Engineer",
                "company": "Acme",
                "url": "https://remotive.com/remote-jobs/acme-data-engineer",
                "location": "Remote, US",
                "work_arrangement": "remote",
                "description": "Build Python, SQL, AWS, and Snowflake pipelines for enterprise analytics and distributed cloud data engineering.",
            },
            needs_detail_inspection=False,
        )
        gh_dup = es.make_candidate(
            title="Data Engineer",
            company="Acme Inc.",
            url="https://boards.greenhouse.io/acme/jobs/4242",
            source="greenhouse",
            requisition_id="ACME-42",
            location="Remote, US",
            work_arrangement="remote",
            inline_details={
                "title": "Data Engineer",
                "company": "Acme Inc.",
                "url": "https://boards.greenhouse.io/acme/jobs/4242",
                "location": "Remote, US",
                "work_arrangement": "remote",
                "compensation": "$145,000 - $175,000",
                "description": "Build Python, SQL, AWS, and Snowflake pipelines for enterprise analytics and data governance across cloud environments.",
            },
            needs_detail_inspection=False,
        )
        beavercreek_cand = es.make_candidate(
            title="Data Architect",
            company="Dayton Aerospace",
            url="https://leidos.wd5.myworkdayjobs.com/en-US/External/job/Beavercreek-OH/Data-Architect_R-700",
            source="workday",
            requisition_id="R-700",
            location="Beavercreek, OH",
            inline_details={
                "title": "Data Architect",
                "company": "Dayton Aerospace",
                "url": "https://leidos.wd5.myworkdayjobs.com/en-US/External/job/Beavercreek-OH/Data-Architect_R-700",
                "location": "Beavercreek, OH",
                "description": "Architect AWS and Snowflake data platforms supporting defense programs, governance, and scalable cloud systems.",
            },
            needs_detail_inspection=False,
        )

        with (
            patch("additional_sources.collect", return_value=[]),
            patch("public_job_feeds.collect", return_value=[]),
            patch("discovery_sources.collect", return_value=[]),
            patch("expanded_sources.collect_expanded_sources", return_value=[remotive_cand, gh_dup, beavercreek_cand]),
            patch.object(searcher, "search_yahoo_jobs", return_value=[]),
            patch.object(searcher, "settings_from_profile", return_value=Mock(api_key="", provider="gemini", model="gemini-2.5-flash")),
        ):
            result = searcher.run_job_search_and_matching(
                "",
                "Dayton, OH; Remote",
                job_repository=job_repo,
                profile_repository=profile_repo,
                expand_metro=True,
                discovery_mode="expanded",
            )

        self.assertTrue(result["success"])
        self.assertEqual(2, result["jobs_added"])
        self.assertEqual(1, result["counts"]["dedup_merged"])
        self.assertEqual(2, result["counts"]["deterministic_scored"])

        with TestClient(app_module.app, base_url="http://localhost") as client:
            jobs_resp = client.get("/api/jobs")
            self.assertEqual(200, jobs_resp.status_code)
            jobs = jobs_resp.json()
            self.assertEqual(2, len(jobs))
            for row in jobs:
                self.assertIn("fit_breakdown", row)
                self.assertIn("freshness", row)
                self.assertIn("provenance", row)
                self.assertEqual("deterministic_only", row["fit_breakdown"]["score_source"])


if __name__ == "__main__":
    unittest.main()
