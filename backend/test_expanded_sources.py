"""Offline acceptance & reliability tests for expanded job sources (M5b)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from fastapi.testclient import TestClient

import app as app_module
import ats_detail_extractors as extractors
import candidate_filters as cf
import config
import database
import discovery_repository
import discovery_sources
import employer_registry
import expanded_sources as es
import provider_secrets
import source_diagnostics


def _fake_public_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))]


class _FakeHTTPResponse:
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


class ExpandedSourcesIsolationMixin:
    """Provide isolated temp DATA_DIR/SQLite DB and offline DNS mock."""

    def _setup_isolated_env(self) -> None:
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


class ExpandedSourceFixtureTests(ExpandedSourcesIsolationMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._setup_isolated_env()

    def test_remotive_arbeitnow_himalayas_themuse_fixtures(self) -> None:
        remotive_payload = json.dumps({
            "jobs": [
                {
                    "id": 101,
                    "title": "Senior Data Engineer",
                    "company_name": "Acme Cloud",
                    "url": "https://remotive.com/remote-jobs/software-dev/senior-data-engineer-101?utm_source=test",
                    "candidate_required_location": "USA Only",
                    "salary": "$140,000 - $175,000",
                    "job_type": "full_time",
                    "publication_date": "2026-12-10T12:00:00Z",
                    "description": "&lt;p&gt;Build scalable Python and SQL pipelines in AWS and Snowflake across distributed teams.&lt;/p&gt;",
                },
                {
                    "id": 102,
                    "title": "Short Desc Role",
                    "company_name": "Acme",
                    "url": "https://remotive.com/remote-jobs/102",
                    "description": "Too short",
                },
            ]
        })
        remotive_rows = es.parse_remotive_payload(remotive_payload)
        self.assertEqual(1, len(remotive_rows))
        r0 = remotive_rows[0]
        self.assertEqual("remotive", r0["source"])
        self.assertEqual("https://remotive.com/remote-jobs/software-dev/senior-data-engineer-101", r0["url"])
        self.assertFalse(r0["needs_detail_inspection"])
        self.assertEqual("remote", r0["feed_metadata"]["work_arrangement"])
        self.assertEqual("$140,000 - $175,000", r0["feed_metadata"]["compensation"])
        self.assertNotIn("<p>", r0["inline_details"]["description"])
        self.assertIn("Build scalable Python and SQL pipelines", r0["inline_details"]["description"])

        arbeitnow_payload = json.dumps({
            "data": [
                {
                    "slug": "platform-eng-42",
                    "title": "Platform Engineer",
                    "company_name": "Vector Systems",
                    "url": "https://www.arbeitnow.com/jobs/companies/vector-platform-eng-42",
                    "location": "Remote, US",
                    "remote": True,
                    "job_types": ["full time"],
                    "created_at": 1765324800,
                    "description": "<p>Operate Kubernetes clusters, Terraform modules, and CI/CD pipelines for production SaaS.</p>",
                }
            ]
        })
        arb_rows = es.parse_arbeitnow_payload(arbeitnow_payload)
        self.assertEqual(1, len(arb_rows))
        self.assertEqual("arbeitnow", arb_rows[0]["source"])
        self.assertEqual("platform-eng-42", arb_rows[0]["requisition_id"])
        self.assertEqual("full_time", arb_rows[0]["feed_metadata"]["employment_type"])
        self.assertFalse(arb_rows[0]["needs_detail_inspection"])

        himalayas_payload = json.dumps({
            "jobs": [
                {
                    "id": "him-99",
                    "title": "AI Architect",
                    "companyName": "Neural Works",
                    "guid": "https://himalayas.app/companies/neural-works/jobs/ai-architect",
                    "locationRestrictions": ["United States"],
                    "minSalary": 180000,
                    "maxSalary": 220000,
                    "currency": "USD",
                    "employmentType": "Full Time",
                    "pubDate": 1765324800,
                    "expiryDate": 1768003200,
                    "description": "<p>Design enterprise GenAI and RAG platforms using Python, FastAPI, and Kubernetes.</p>",
                }
            ]
        })
        him_rows = es.parse_himalayas_payload(himalayas_payload)
        self.assertEqual(1, len(him_rows))
        self.assertEqual("himalayas", him_rows[0]["source"])
        self.assertEqual("USD 180,000–220,000", him_rows[0]["feed_metadata"]["compensation"])
        self.assertTrue(him_rows[0]["expires_at"])

        themuse_payload = json.dumps({
            "page": 0,
            "page_count": 3,
            "results": [
                {
                    "id": 777,
                    "name": "Backend Engineer",
                    "company": {"name": "Muse Tech"},
                    "locations": [{"name": "Flexible / Remote"}, {"name": "Dayton, OH"}],
                    "refs": {"landing_page": "https://www.themuse.com/jobs/musetech/backend-engineer"},
                    "publication_date": "2026-12-09T10:00:00Z",
                    "contents": "<p>Build resilient REST APIs in Python and PostgreSQL for our core platform engineering team and distributed cloud infrastructure.</p>",
                }
            ],
        })
        muse_rows, has_more = es.parse_themuse_payload(themuse_payload)
        self.assertTrue(has_more)
        self.assertEqual(1, len(muse_rows))
        self.assertEqual("themuse", muse_rows[0]["source"])
        self.assertEqual("remote", muse_rows[0]["feed_metadata"]["work_arrangement"])

    def test_employer_registry_validation_and_overrides(self) -> None:
        # Existing 15-board CATALOG must remain untouched.
        self.assertEqual(15, len(discovery_sources.CATALOG))
        self.assertGreater(len(employer_registry.EXTENDED_EMPLOYER_BOARDS), 20)
        workday_entries = [b for b in employer_registry.EXTENDED_EMPLOYER_BOARDS if b["provider"] == "workday"]
        self.assertGreaterEqual(len(workday_entries), 5)
        self.assertTrue(all(employer_registry.workday_cxs_url(b).startswith("https://") for b in workday_entries))

        # Reject invalid overrides: arbitrary URLs, path traversal, mismatched Workday tenant, non-Workday host override.
        invalid_entries = [
            {"provider": "greenhouse", "board": "https://evil.example/jobs"},
            {"provider": "lever", "board": "../secret"},
            {"provider": "unknown_ats", "board": "acme"},
            {"provider": "workday", "board": "acme", "host": "other.wd1.myworkdayjobs.com", "site": "External"},
            {"provider": "workday", "board": "acme", "host": "acme.evil.com", "site": "External"},
            {"provider": "greenhouse", "board": "acme", "host": "acme.wd1.myworkdayjobs.com"},
        ]
        valid_override = {"provider": "ashby", "board": "custom-co", "label": "Custom Co"}
        override_json = json.dumps([*invalid_entries, valid_override])
        valid, rejected = employer_registry.parse_employer_boards_override(override_json)
        self.assertEqual(1, len(valid))
        self.assertEqual("custom-co", valid[0]["board"])
        self.assertEqual(len(invalid_entries), rejected)

        # File path override works & rejects malformed JSON gracefully.
        override_file = self.data_path / "boards.json"
        override_file.write_text(json.dumps({"boards": [valid_override]}), encoding="utf-8")
        file_valid, file_rejected = employer_registry.parse_employer_boards_override(str(override_file))
        self.assertEqual(1, len(file_valid))
        self.assertEqual(0, file_rejected)

        bad_valid, bad_rejected = employer_registry.parse_employer_boards_override("{not valid json")
        self.assertEqual([], bad_valid)
        self.assertEqual(1, bad_rejected)

    def test_workday_cxs_list_and_detail(self) -> None:
        board = {
            "provider": "workday",
            "board": "leidos",
            "host": "leidos.wd5.myworkdayjobs.com",
            "site": "External",
            "label": "Leidos (Workday)",
        }
        cxs_doc = {
            "total": 45,
            "jobPostings": [
                {
                    "title": "Senior Systems Engineer",
                    "externalPath": "/job/Beavercreek-OH/Senior-Systems-Engineer_R-00123456",
                    "locationsText": "Beavercreek, OH",
                    "postedOn": "Posted Today",
                    "bulletFields": ["R-00123456", "Full time"],
                },
                {
                    "title": "Traversal Attempt",
                    "externalPath": "/job/../../admin",
                    "locationsText": "Dayton, OH",
                },
            ],
        }
        rows, total = es.parse_workday_cxs_response(cxs_doc, board)
        self.assertEqual(45, total)
        self.assertEqual(1, len(rows))
        self.assertEqual("workday", rows[0]["source"])
        self.assertEqual("R-00123456", rows[0]["requisition_id"])
        self.assertTrue(rows[0]["needs_detail_inspection"])
        self.assertEqual(
            "https://leidos.wd5.myworkdayjobs.com/en-US/External/job/Beavercreek-OH/Senior-Systems-Engineer_R-00123456",
            rows[0]["url"],
        )

        # Test Workday detail extractor via API-first endpoint
        detail_json = json.dumps({
            "hiringOrganization": {"name": "Leidos"},
            "jobPostingInfo": {
                "title": "Senior Systems Engineer",
                "jobDescription": "<p>Lead systems architecture and MBSE modeling for aerospace defense programs near Wright-Patterson AFB.</p>",
                "location": "Beavercreek, OH",
                "remoteType": "Hybrid",
                "timeType": "Full time",
                "jobReqId": "R-00123456",
                "startDate": "2026-12-01",
            },
        }).encode("utf-8")

        def fake_open(req, timeout=None):
            self.assertEqual(
                "https://leidos.wd5.myworkdayjobs.com/wday/cxs/leidos/External/job/Beavercreek-OH/Senior-Systems-Engineer_R-00123456",
                req.full_url,
            )
            return _FakeHTTPResponse(detail_json, url=req.full_url)

        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            outcome = extractors.extract_workday_detail(rows[0]["url"])
        self.assertEqual("ok", outcome["status"])
        self.assertEqual("Leidos", outcome["details"]["company"])
        self.assertEqual("hybrid", outcome["details"]["work_arrangement"])
        self.assertEqual("R-00123456", outcome["details"]["requisition_id"])

    def test_jobaps_openings_vs_class_specs_rejection_and_r_params(self) -> None:
        listing_html = """
        <html><body><table>
          <tr>
            <td><a href="/Dayton/sup/BulPreview.asp?R1=26&R2=0042&R3=001&extra=ignore">Software Engineer</a></td>
            <td>Dayton, OH</td>
            <td>$82,000 - $105,000/yr</td>
            <td>12/31/2026</td>
          </tr>
          <tr>
            <td><a href="/Dayton/ClassSpecs.asp?R1=26&R2=0042&R3=001">Software Engineer Class Spec</a></td>
            <td>Dayton, OH</td>
            <td>$82,000</td>
            <td>Continuous</td>
          </tr>
          <tr>
            <td><a href="/Dayton/sup/ClassSpec/123">Civil Engineer</a></td>
            <td>Dayton, OH</td>
            <td>$75,000</td>
            <td>12/31/2026</td>
          </tr>
        </table></body></html>
        """
        rows = extractors.parse_jobaps_listing(listing_html, "https://jobapscloud.com/Dayton/")
        self.assertEqual(1, len(rows))
        self.assertEqual(
            "https://jobapscloud.com/Dayton/sup/BulPreview.asp?R1=26&R2=0042&R3=001",
            rows[0]["url"],
        )
        self.assertEqual("26-0042-001", rows[0]["requisition_id"])
        self.assertEqual("12/31/2026", rows[0]["closing_date"])
        self.assertIn("$82,000", rows[0]["compensation"])
        self.assertIsNone(extractors.canonicalize_jobaps_url("https://jobapscloud.com/Dayton/ClassSpecs.asp?R1=26&R2=1&R3=1"))

        detail_html = """
        <html><body>
          <h1>Software Engineer</h1>
          <table>
            <tr><th>Department</th><td>Information Technology</td></tr>
            <tr><th>Work Location</th><td>Dayton, OH</td></tr>
            <tr><th>Salary</th><td>$82,000 - $105,000/yr</td></tr>
            <tr><th>Closing Date</th><td>12/31/2026</td></tr>
          </table>
          <div>Develop and maintain municipal Python, SQL, and GIS software applications for City of Dayton operations.</div>
        </body></html>
        """
        outcome = extractors.extract_jobaps_detail(rows[0]["url"], html_text=detail_html)
        self.assertEqual("ok", outcome["status"])
        self.assertIn("Dayton", outcome["details"]["company"])
        self.assertEqual("26-0042-001", outcome["details"]["requisition_id"])

        stale_outcome = extractors.extract_jobaps_detail("https://jobapscloud.com/Dayton/ClassSpecs.asp?R1=26&R2=1&R3=1")
        self.assertEqual("stale", stale_outcome["status"])

    def test_usajobs_metadata_and_remote_vs_telework(self) -> None:
        remote_item = {
            "MatchedObjectId": "800111",
            "MatchedObjectDescriptor": {
                "PositionID": "AFMC-26-001",
                "PositionTitle": "Cybersecurity Engineer",
                "OrganizationName": "Air Force Materiel Command",
                "DepartmentName": "Department of the Air Force",
                "PositionURI": "https://www.usajobs.gov/job/800111000",
                "PositionLocationDisplay": "Anywhere in the U.S. (remote job)",
                "PositionRemuneration": [{"MinimumRange": "122000", "MaximumRange": "158000", "RateIntervalCode": "PA"}],
                "PositionSchedule": [{"Name": "Full-time"}],
                "QualificationSummary": "Experience with NIST 800-53, Zero Trust, and RMF authorization packages.",
                "PublicationStartDate": "2026-12-08T00:00:00Z",
                "ApplicationCloseDate": "2026-12-28T23:59:59Z",
                "UserArea": {
                    "Details": {
                        "LowGrade": "13",
                        "HighGrade": "14",
                        "HiringPath": ["public", "vet"],
                        "SecurityClearance": "Secret",
                        "CitizenshipRequired": "United States Citizenship Required",
                        "RemoteIndicator": True,
                        "TeleworkEligible": True,
                        "JobSummary": "Lead federal cybersecurity engineering and cloud security architecture.",
                        "MajorDuties": ["Design Zero Trust controls and RMF security baselines for enterprise systems."],
                    }
                },
            },
        }
        telework_item = {
            "MatchedObjectId": "800222",
            "MatchedObjectDescriptor": {
                "PositionID": "AFMC-26-002",
                "PositionTitle": "Systems Engineer",
                "OrganizationName": "Air Force Life Cycle Management Center",
                "DepartmentName": "Department of the Air Force",
                "PositionURI": "https://www.usajobs.gov/job/800222000",
                "PositionLocationDisplay": "Wright-Patterson AFB, OH",
                "PositionRemuneration": [{"MinimumRange": "110000", "MaximumRange": "142000", "RateIntervalCode": "PA"}],
                "PositionSchedule": [{"Name": "Full-time"}],
                "QualificationSummary": "Systems engineering lifecycle experience.",
                "PublicationStartDate": "2026-12-09T00:00:00Z",
                "ApplicationCloseDate": "2026-12-29T23:59:59Z",
                "UserArea": {
                    "Details": {
                        "LowGrade": "12",
                        "HighGrade": "13",
                        "HiringPath": ["fed"],
                        "SecurityClearance": "Top Secret",
                        "CitizenshipRequired": "United States Citizenship Required",
                        "RemoteIndicator": False,
                        "TeleworkEligible": True,
                        "JobSummary": "Support Wright-Patterson AFB avionics systems engineering.",
                        "MajorDuties": ["Perform requirements engineering and verification on site with occasional telework."],
                    }
                },
            },
        }
        remote_details = extractors.parse_usajobs_search_item(remote_item)
        self.assertEqual("remote", remote_details["work_arrangement"])
        self.assertTrue(remote_details["remote_indicator"])
        self.assertEqual("GS-13/14", remote_details["grade"])
        self.assertEqual(["public", "vet"], remote_details["hiring_paths"])
        self.assertEqual("Secret", remote_details["clearance"])
        self.assertIn("United States Citizenship", remote_details["citizenship"])
        self.assertEqual("2026-12-28T23:59:59Z", remote_details["expires_at"])

        telework_details = extractors.parse_usajobs_search_item(telework_item)
        self.assertEqual("hybrid", telework_details["work_arrangement"])
        self.assertFalse(telework_details["remote_indicator"])
        self.assertTrue(telework_details["telework_eligible"])
        self.assertIn("Telework eligible", telework_details["description"])

        # Adapter verifies headers and query parameters.
        seen_headers = {}
        payload = json.dumps({"SearchResult": {"SearchResultCountAll": 2, "SearchResultItems": [remote_item]}}).encode("utf-8")

        def fake_open(req, timeout=None):
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            return _FakeHTTPResponse(payload, url=req.full_url)

        health: dict = {}
        budget = es.ThreadSafeBudget()
        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            cands = es.USAJOBSAdapter().collect(
                ["Cybersecurity Engineer"],
                ["Remote"],
                budget,
                health,
                api_key="test-usajobs-key",
                user_agent="tester@example.com",
            )
        self.assertEqual(1, len(cands))
        self.assertEqual("test-usajobs-key", seen_headers.get("authorization-key"))
        self.assertEqual("tester@example.com", seen_headers.get("user-agent"))
        self.assertFalse(cands[0]["needs_detail_inspection"])

    def test_adzuna_snippet_guard_and_safe_redirects(self) -> None:
        adzuna_payload = json.dumps({
            "count": 1,
            "results": [
                {
                    "id": "adz-555",
                    "title": "Data Engineer",
                    "company": {"display_name": "Midwest Data Co"},
                    "location": {"display_name": "Dayton, OH"},
                    "redirect_url": "https://www.adzuna.com/land/ad/555",
                    "description": "Short aggregator snippet that must never pass as full validated details.",
                    "salary_min": 115000,
                    "salary_max": 135000,
                    "contract_time": "full_time",
                    "created": "2026-12-10T08:00:00Z",
                }
            ],
        }).encode("utf-8")

        seen_urls = []

        def fake_open(req, timeout=None):
            seen_urls.append(req.full_url)
            if "api.adzuna.com" in req.full_url:
                return _FakeHTTPResponse(adzuna_payload, url=req.full_url)
            return _FakeHTTPResponse(b"<html></html>", url="https://boards.greenhouse.io/midwestdata/jobs/999")

        health: dict = {}
        budget = es.ThreadSafeBudget()
        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            cands = es.AdzunaAdapter().collect(
                ["Data Engineer"],
                ["Dayton, OH"],
                budget,
                health,
                app_id="my-app-id",
                app_key="my-app-key",
                resolve_redirects=True,
            )
        self.assertEqual(1, len(cands))
        c = cands[0]
        self.assertEqual("adzuna", c["source"])
        self.assertIsNone(c["inline_details"])
        self.assertTrue(c["needs_detail_inspection"])
        self.assertEqual("https://boards.greenhouse.io/midwestdata/jobs/999", c["url"])
        self.assertTrue(any("app_id=my-app-id" in u and "app_key=my-app-key" in u for u in seen_urls))

    def test_serpapi_brave_and_partner_matrix(self) -> None:
        serp_payload = json.dumps({
            "jobs_results": [
                {
                    "job_id": "serp-1",
                    "title": "Data Engineer",
                    "company_name": "Serp Corp",
                    "location": "Dayton, OH",
                    "description": "Build ETL pipelines",
                    "apply_options": [{"link": "https://boards.greenhouse.io/serpcorp/jobs/123?utm_source=google"}],
                    "detected_extensions": {"posted_at": "2 days ago", "schedule_type": "Full-time", "work_from_home": True},
                }
            ]
        }).encode("utf-8")
        brave_payload = json.dumps({
            "web": {
                "results": [
                    {
                        "title": "AI Architect - Anthropic",
                        "url": "https://boards.greenhouse.io/anthropic/jobs/456",
                        "description": "Design frontier AI systems.",
                    }
                ]
            }
        }).encode("utf-8")

        captured = []

        def fake_open(req, timeout=None):
            captured.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
            if "serpapi.com" in req.full_url:
                return _FakeHTTPResponse(serp_payload, url=req.full_url)
            return _FakeHTTPResponse(brave_payload, url=req.full_url)

        budget = es.ThreadSafeBudget()
        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            serp_cands = es.SerpAPIAdapter().collect(["Data Engineer"], ["Dayton, OH"], budget, {}, api_key="serp-secret")
            brave_cands = es.BraveSearchAdapter().collect(["AI Architect"], ["Remote"], budget, {}, api_key="brave-secret")

        self.assertEqual(1, len(serp_cands))
        self.assertEqual("https://boards.greenhouse.io/serpcorp/jobs/123", serp_cands[0]["url"])
        self.assertTrue(any("engine=google_jobs" in u and "api_key=serp-secret" in u for u, _ in captured))

        self.assertEqual(1, len(brave_cands))
        self.assertEqual("https://boards.greenhouse.io/anthropic/jobs/456", brave_cands[0]["url"])
        self.assertTrue(any(h.get("x-subscription-token") == "brave-secret" for _, h in captured))

        # Partner Capability Matrix assertions (COV-08)
        for partner in ("linkedin", "indeed", "handshake", "ihire"):
            entry = es.PARTNER_CAPABILITY_MATRIX[partner]
            self.assertFalse(entry["outbound_search_supported"])
            self.assertFalse(entry["employer_publishing_api_grants_search"])
            self.assertTrue(entry["manual_url_import_supported"])

        partner_html = """
        <html><head>
          <meta property="og:site_name" content="LinkedIn">
          <script type="application/ld+json">
            {"@type": "JobPosting", "title": "Principal Data Architect",
             "hiringOrganization": {"name": "Partner Org"},
             "jobLocation": {"address": {"addressLocality": "Dayton", "addressRegion": "OH"}},
             "description": "Lead enterprise data architecture, governance, and lakehouse modernization across cloud teams."}
          </script>
        </head></html>
        """
        parsed_partner = extractors.extract_partner_meta_or_jsonld(partner_html, "https://www.linkedin.com/jobs/view/123456")
        self.assertEqual("ok", parsed_partner["status"])
        self.assertFalse(parsed_partner["details"]["is_snippet_only"])
        self.assertEqual("Principal Data Architect", parsed_partner["details"]["title"])

    def test_partner_meta_snippet_only_returns_format_drift(self) -> None:
        snippet_html = """
        <html><head>
          <meta property="og:site_name" content="Indeed">
          <meta name="description" content="Apply for the Senior Data Engineer position at Regional Tech Corp building cloud data pipelines in Dayton, OH.">
        </head><body><h1>Senior Data Engineer</h1></body></html>
        """
        outcome = extractors.extract_partner_meta_or_jsonld(snippet_html, "https://www.indeed.com/viewjob?jk=abc123")
        self.assertEqual("format_drift", outcome["status"])
        self.assertTrue(outcome["details"]["is_snippet_only"])
        self.assertEqual("Senior Data Engineer", outcome["details"]["title"])
        self.assertGreaterEqual(len(outcome["details"]["description"]), 80)


class CredentialAndSecurityTests(ExpandedSourcesIsolationMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._setup_isolated_env()

    def test_absent_optional_keys_zero_http_calls_and_status(self) -> None:
        clean_env = {
            "USAJOBS_API_KEY": "",
            "USAJOBS_USER_AGENT": "",
            "ADZUNA_APP_ID": "",
            "ADZUNA_APP_KEY": "",
            "SERPAPI_API_KEY": "",
            "BRAVE_SEARCH_API_KEY": "",
            "THEMUSE_API_KEY": "",
            "CAREERTRELLIS_DISCOVERY_MODE": "expanded",
        }
        with patch.dict(os.environ, clean_env, clear=False), patch.object(
            urllib.request.OpenerDirector, "open", side_effect=AssertionError("No HTTP allowed for unconfigured keyed adapters")
        ):
            budget = es.ThreadSafeBudget()
            for adapter_cls in (es.USAJOBSAdapter, es.AdzunaAdapter, es.SerpAPIAdapter, es.BraveSearchAdapter):
                h: dict = {}
                rows = adapter_cls().collect(["Data Engineer"], ["Dayton, OH"], budget, h)
                self.assertEqual([], rows)
                self.assertEqual("not_configured", h.get("status"))

            with TestClient(app_module.app, base_url="http://localhost") as client:
                resp = client.get("/api/sources/status")
                self.assertEqual(200, resp.status_code)
                by_id = {item["id"]: item for item in resp.json()}
                for keyed_id in ("usajobs", "adzuna", "serpapi", "brave"):
                    self.assertFalse(by_id[keyed_id]["configured"])
                    self.assertTrue(by_id[keyed_id]["requires_credentials"])

    def test_put_sources_secrets_persists_privately_and_never_leaks(self) -> None:
        sentinel_secret = "secret-token-never-echo-98765"
        clean_env = {
            "CAREERTRELLIS_ENVIRONMENT": "local",
            "CAREERTRELLIS_DISCOVERY_MODE": "expanded",
            "USAJOBS_API_KEY": "",
            "USAJOBS_USER_AGENT": "",
            "ADZUNA_APP_ID": "",
            "ADZUNA_APP_KEY": "",
            "SERPAPI_API_KEY": "",
            "BRAVE_SEARCH_API_KEY": "",
            "THEMUSE_API_KEY": "",
        }
        with patch.dict(os.environ, clean_env, clear=False), TestClient(app_module.app, base_url="http://localhost") as client:
            put_resp = client.put("/api/sources/secrets", json={
                "usajobs_api_key": sentinel_secret,
                "usajobs_user_agent": "owner@example.com",
                "serpapi_api_key": sentinel_secret,
                "brave_search_api_key": sentinel_secret,
            })
            self.assertEqual(200, put_resp.status_code, put_resp.text)
            body = put_resp.json()
            self.assertTrue(body["success"])
            self.assertTrue(body["usajobs_api_key_configured"])
            self.assertTrue(body["serpapi_api_key_configured"])
            self.assertNotIn(sentinel_secret, json.dumps(body))

            # Verify /api/sources/status, /api/profile, /api/data-export, and source_diagnostics never echo secrets.
            for path in ("/api/sources/status", "/api/profile", "/api/data-export"):
                r = client.get(path)
                self.assertEqual(200, r.status_code, path)
                self.assertNotIn(sentinel_secret, r.text)

            status_by_id = {item["id"]: item for item in client.get("/api/sources/status").json()}
            self.assertTrue(status_by_id["usajobs"]["configured"])
            self.assertTrue(status_by_id["serpapi"]["configured"])
            self.assertTrue(status_by_id["brave"]["configured"])

            conn = database.get_db_connection()
            try:
                source_diagnostics.persist_source_diagnostics(
                    conn,
                    {
                        "provider_alerts": [{"provider": "usajobs", "code": "provider_error"}],
                        "provider_health": {"usajobs": {"source_failures": 1, "errors": [sentinel_secret]}},
                    },
                    "2026-12-12T00:00:00",
                )
                conn.commit()
                history = source_diagnostics.list_source_diagnostics(conn)
                report = source_diagnostics.build_maintainer_report(history, "test-build", "2026-12-12")
                self.assertNotIn(sentinel_secret, json.dumps(history))
                self.assertNotIn(sentinel_secret, json.dumps(report))
            finally:
                conn.close()

    def test_account_erasure_and_worker_forbidden_env_isolation(self) -> None:
        expected_vars = {
            "USAJOBS_API_KEY",
            "USAJOBS_USER_AGENT",
            "ADZUNA_APP_ID",
            "ADZUNA_APP_KEY",
            "ADZUNA_COUNTRY",
            "SERPAPI_API_KEY",
            "BRAVE_SEARCH_API_KEY",
            "THEMUSE_API_KEY",
        }
        self.assertTrue(expected_vars <= config.ACCOUNT_ERASURE_WORKER_FORBIDDEN_ENVIRONMENT_VARIABLES)
        self.assertTrue(expected_vars.isdisjoint(config.WORKER_FORBIDDEN_ENVIRONMENT_VARIABLES))
        all_search_env = {"CAREERTRELLIS_ENVIRONMENT": "staging", **{v: "sensitive" for v in expected_vars}}
        with patch.dict(os.environ, all_search_env, clear=True):
            worker_cfg = config.validate_worker_runtime_configuration()
            self.assertEqual("staging", worker_cfg["environment"])
            with self.assertRaises(config.RuntimeConfigurationError):
                config.validate_account_erasure_worker_configuration()
        for env_var in expected_vars:
            with patch.dict(os.environ, {"CAREERTRELLIS_ENVIRONMENT": "staging", env_var: "sensitive"}, clear=True):
                config.validate_worker_runtime_configuration()
                with self.assertRaises(config.RuntimeConfigurationError):
                    config.validate_account_erasure_worker_configuration()


class ReliabilityAndConcurrencyTests(ExpandedSourcesIsolationMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._setup_isolated_env()

    def test_circuit_breaker_opens_and_resets(self) -> None:
        cb = es.ProviderCircuitBreaker(max_transient_errors=2, cooldown_seconds=60.0)
        self.assertFalse(cb.is_open("workday"))
        self.assertFalse(cb.record_failure("workday", "http_5xx"))
        self.assertFalse(cb.is_open("workday"))
        self.assertTrue(cb.record_failure("workday", "http_5xx"))
        self.assertTrue(cb.is_open("workday"))
        cb.record_success("workday")
        self.assertFalse(cb.is_open("workday"))

        # Auth or rate_limit opens immediately on 1st failure.
        self.assertTrue(cb.record_failure("usajobs", "authentication"))
        self.assertTrue(cb.is_open("usajobs"))
        self.assertTrue(cb.record_failure("adzuna", "rate_limit"))
        self.assertTrue(cb.is_open("adzuna"))

    def test_rate_limiter_retry_after_and_bounded_transient_retry(self) -> None:
        limiter = es.HostRateLimiter(min_interval=0.0, max_retry_after=5.0)
        self.assertEqual(2.0, limiter.apply_retry_after("api.example.com", "2"))
        with self.assertRaises(es.SourceError) as ctx:
            limiter.apply_retry_after("api.example.com", "30")
        self.assertEqual("rate_limit", ctx.exception.code)

        # Transient 503 retries at most once when remaining budget > 15s.
        attempts = {"count": 0}

        def fake_open_retry_ok(req, timeout=None):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", http.client.HTTPMessage(), None)
            return _FakeHTTPResponse(b'{"ok":true}', url=req.full_url)

        budget = es.ThreadSafeBudget(max_seconds=60.0)
        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open_retry_ok):
            body, _ = es._http_request("https://api.example.com/jobs", budget, provider="workday", rate_limiter=limiter)
        self.assertEqual(b'{"ok":true}', body)
        self.assertEqual(2, attempts["count"])

        # Repeated 503 stops after 1 retry (2 total attempts) -> raises http_5xx.
        attempts["count"] = 0

        def fake_open_always_503(req, timeout=None):
            attempts["count"] += 1
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", http.client.HTTPMessage(), None)

        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open_always_503):
            with self.assertRaises(es.SourceError) as exc_ctx:
                es._http_request("https://api.example.com/jobs", budget, provider="workday", rate_limiter=limiter)
        self.assertEqual("http_5xx", exc_ctx.exception.code)
        self.assertEqual(2, attempts["count"])

    def test_safe_redirect_handler_cross_origin_stripping_hops_and_ssrf(self) -> None:
        handler = extractors.SafeRedirectHandler(max_hops=3)
        headers = {
            "Authorization": "Bearer secret",
            "Authorization-Key": "usa-secret",
            "X-Api-Key": "x-secret",
            "X-Subscription-Token": "brave-secret",
            "Cookie": "sid=abc",
            "Accept": "application/json",
        }
        req = urllib.request.Request("https://api.adzuna.com/land/1", headers=headers)
        # Cross-origin HTTPS redirect strips auth headers.
        hop1 = handler.redirect_request(req, None, 302, "Found", {}, "https://boards.greenhouse.io/acme/jobs/1")
        lowered = {k.lower() for k in hop1.headers.keys()}
        self.assertIn("accept", lowered)
        for sensitive in ("authorization", "authorization-key", "x-api-key", "x-subscription-token", "cookie"):
            self.assertNotIn(sensitive, lowered)

        # Max 3 hops enforced.
        hop2 = handler.redirect_request(hop1, None, 302, "Found", {}, "https://boards.greenhouse.io/acme/jobs/2")
        hop3 = handler.redirect_request(hop2, None, 302, "Found", {}, "https://boards.greenhouse.io/acme/jobs/3")
        with self.assertRaises(extractors.SafeRedirectError):
            handler.redirect_request(hop3, None, 302, "Found", {}, "https://boards.greenhouse.io/acme/jobs/4")

        # HTTP downgrade and private/SSRF IPs rejected.
        for bad_dest in (
            "http://boards.greenhouse.io/acme/jobs/1",
            "https://127.0.0.1/admin",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.5/internal",
        ):
            with self.assertRaises(extractors.SafeRedirectError):
                handler.redirect_request(req, None, 302, "Found", {}, bad_dest)

        # DNS resolving to private IP rejected.
        with patch.object(socket, "getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 443))]):
            handler_dns = extractors.SafeRedirectHandler(max_hops=3)
            with self.assertRaises(extractors.SafeRedirectError):
                handler_dns.redirect_request(req, None, 302, "Found", {}, "https://rebind.example.com/jobs/1")

    def test_thread_safe_budget_and_main_thread_only_checkpoint(self) -> None:
        checkpoint_threads: list[int] = []
        main_ident = threading.main_thread().ident

        def lease_checkpoint():
            checkpoint_threads.append(threading.current_thread().ident)

        budget = es.ThreadSafeBudget(lease_checkpoint, max_requests=10, max_seconds=30.0)
        granted = {"count": 0}
        lock = threading.Lock()

        def worker():
            for _ in range(5):
                try:
                    budget.take("brave", provider_cap=6)
                    with lock:
                        granted["count"] += 1
                except es.SourceError:
                    pass

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(worker) for _ in range(4)]
            for f in futs:
                f.result()
        self.assertEqual(6, granted["count"])

        # collect_expanded_sources invokes check_cancelled strictly on main thread.
        checkpoint_threads.clear()
        with patch.object(es, "_http_request", side_effect=es.SourceError("network")):
            es.collect_expanded_sources(
                ["Data Engineer"],
                ["Dayton, OH"],
                {},
                check_cancelled=lease_checkpoint,
                include_registry=False,
            )
        self.assertTrue(checkpoint_threads)
        self.assertTrue(all(tid == main_ident for tid in checkpoint_threads))

    def test_incremental_discovery_cursors_advance_and_wrap(self) -> None:
        repo = discovery_repository.SQLiteDiscoveryRepository(database.get_db_connection)
        self.assertIsNone(repo.get_cursor("adzuna"))

        # Advance page 0 -> 1 -> ... -> MAX_CURSOR_PAGE -> wrap to 0
        p = 0
        for expected in (1, 2, 3, 4, 5, 0):
            nxt = es._advance_cursor_page(repo, "adzuna", p, has_more=True, last_seen="2026-12-12T00:00:00Z")
            self.assertEqual(expected, nxt)
            stored = repo.get_cursor("adzuna")
            self.assertIsNotNone(stored)
            self.assertEqual(expected, stored["last_cursor_page"])
            p = expected

        # Expired (>24h) cursor resets to page 0.
        old_stamp = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        conn = database.get_db_connection()
        try:
            conn.execute("UPDATE discovery_cursors SET last_cursor_page = 3, updated_at = ? WHERE provider_key = ?", (old_stamp, "adzuna"))
            conn.commit()
        finally:
            conn.close()
        stale_cursor = repo.get_cursor("adzuna")
        self.assertEqual(0, stale_cursor["last_cursor_page"])

    def test_collect_expanded_sources_advances_cursors_across_runs(self) -> None:
        repo = discovery_repository.SQLiteDiscoveryRepository(database.get_db_connection)
        workday_board = {
            "provider": "workday",
            "board": "acmewd",
            "host": "acmewd.wd5.myworkdayjobs.com",
            "site": "External",
            "label": "Acme WD",
        }
        seen_themuse_pages: list[str] = []
        seen_usajobs_pages: list[str] = []
        seen_adzuna_urls: list[str] = []
        seen_workday_offsets: list[int] = []

        def fake_open(req, timeout=None):
            u = req.full_url
            if "remotive.com" in u or "himalayas.app" in u:
                return _FakeHTTPResponse(json.dumps({"jobs": []}), url=u)
            if "arbeitnow.com" in u:
                return _FakeHTTPResponse(json.dumps({"data": []}), url=u)
            if "themuse.com" in u:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
                page = (qs.get("page") or ["0"])[0]
                seen_themuse_pages.append(page)
                return _FakeHTTPResponse(json.dumps({
                    "page": int(page),
                    "page_count": 5,
                    "results": [
                        {
                            "id": 1000 + int(page),
                            "name": "Data Engineer",
                            "company": {"name": "Muse Co"},
                            "locations": [{"name": "Dayton, OH"}],
                            "refs": {"landing_page": f"https://www.themuse.com/jobs/museco/data-engineer-{page}"},
                            "contents": "<p>Build Python and SQL data pipelines for enterprise analytics teams across the Midwest.</p>",
                        }
                    ],
                }), url=u)
            if "data.usajobs.gov" in u:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
                page = (qs.get("Page") or ["1"])[0]
                seen_usajobs_pages.append(page)
                return _FakeHTTPResponse(json.dumps({
                    "SearchResult": {
                        "SearchResultCountAll": 100,
                        "SearchResultItems": [
                            {
                                "MatchedObjectId": f"900{page}",
                                "MatchedObjectDescriptor": {
                                    "PositionID": f"USA-{page}",
                                    "PositionTitle": "Data Engineer",
                                    "OrganizationName": "Air Force",
                                    "PositionURI": f"https://www.usajobs.gov/job/900{page}",
                                    "PositionLocationDisplay": "Dayton, OH",
                                    "QualificationSummary": "Build federal data pipelines using Python and SQL for analytics workloads.",
                                },
                            }
                        ],
                    }
                }), url=u)
            if "api.adzuna.com" in u:
                seen_adzuna_urls.append(u)
                return _FakeHTTPResponse(json.dumps({
                    "count": 100,
                    "results": [
                        {
                            "id": "adz-1",
                            "title": "Data Engineer",
                            "company": {"display_name": "Adz Co"},
                            "location": {"display_name": "Dayton, OH"},
                            "redirect_url": f"https://www.adzuna.com/land/ad/1?p={len(seen_adzuna_urls)}",
                            "description": "Snippet only",
                        }
                    ],
                }), url=u)
            if "myworkdayjobs.com" in u:
                body = json.loads(req.data.decode("utf-8"))
                seen_workday_offsets.append(body["offset"])
                return _FakeHTTPResponse(json.dumps({
                    "total": 100,
                    "jobPostings": [
                        {
                            "title": "Data Engineer",
                            "externalPath": f"/job/Dayton-OH/Data-Engineer_R-{body['offset']}",
                            "locationsText": "Dayton, OH",
                            "bulletFields": [f"R-{body['offset']}"],
                        }
                    ],
                }), url=u)
            return _FakeHTTPResponse(b"{}", url=u)

        creds = {
            "usajobs_api_key": "ukey",
            "usajobs_user_agent": "u@example.com",
            "adzuna_app_id": "aid",
            "adzuna_app_key": "akey",
        }
        with patch.object(employer_registry, "load_employer_boards", return_value=(workday_board,)), \
                patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            es.collect_expanded_sources(
                ["Data Engineer"],
                ["Dayton, OH"],
                {},
                credentials=creds,
                cursor_store=repo,
                include_registry=True,
            )
            es.collect_expanded_sources(
                ["Data Engineer"],
                ["Dayton, OH"],
                {},
                credentials=creds,
                cursor_store=repo,
                include_registry=True,
            )

        self.assertEqual(["0", "1"], seen_themuse_pages)
        self.assertEqual(["1", "2"], seen_usajobs_pages)
        self.assertEqual(2, len(seen_adzuna_urls))
        self.assertIn("/search/1?", seen_adzuna_urls[0])
        self.assertIn("/search/2?", seen_adzuna_urls[1])
        self.assertEqual([0, 20], seen_workday_offsets)
        self.assertEqual(2, repo.get_cursor("themuse")["last_cursor_page"])
        self.assertEqual(2, repo.get_cursor("usajobs")["last_cursor_page"])
        self.assertEqual(2, repo.get_cursor("adzuna")["last_cursor_page"])
        self.assertEqual(2, repo.get_cursor("workday:acmewd:External")["last_cursor_page"])

    def test_collect_expanded_sources_expand_metro_and_duty_guard(self) -> None:
        themuse_payload = json.dumps({
            "page": 0,
            "page_count": 1,
            "results": [
                {
                    "id": 1,
                    "name": "Data Engineer",
                    "company": {"name": "Suburb Co"},
                    "locations": [{"name": "Beavercreek, OH"}],
                    "refs": {"landing_page": "https://www.themuse.com/jobs/suburbco/data-engineer-1"},
                    "contents": "<p>Design and operate scalable Python and SQL data pipelines in Beavercreek, OH for enterprise analytics.</p>",
                },
                {
                    "id": 2,
                    "name": "Operations Specialist",
                    "company": {"name": "Duty Co"},
                    "locations": [{"name": "Beavercreek, OH"}],
                    "refs": {"landing_page": "https://www.themuse.com/jobs/dutyco/ops-spec-2"},
                    "contents": "<p>About the role: You will serve as a Data Engineer building ETL pipelines across cloud warehouses.</p>",
                },
                {
                    "id": 3,
                    "name": "Operations Specialist",
                    "company": {"name": "Trap Co"},
                    "locations": [{"name": "Beavercreek, OH"}],
                    "refs": {"landing_page": "https://www.themuse.com/jobs/trapco/ops-spec-3"},
                    "contents": "<p>We are hiring an Operations Specialist. You will not serve as a Data Engineer building ETL pipelines.</p>",
                },
            ],
        })

        def fake_open(req, timeout=None):
            u = req.full_url
            if "themuse.com" in u:
                return _FakeHTTPResponse(themuse_payload, url=u)
            if "arbeitnow.com" in u:
                return _FakeHTTPResponse(json.dumps({"data": []}), url=u)
            if "remotive.com" in u or "himalayas.app" in u:
                return _FakeHTTPResponse(json.dumps({"jobs": []}), url=u)
            return _FakeHTTPResponse(b"<html></html>", url=u)

        with patch.object(urllib.request.OpenerDirector, "open", side_effect=fake_open):
            strict_rows = es.collect_expanded_sources(
                ["Data Engineer"],
                ["Dayton, OH"],
                {},
                include_registry=False,
                search_scope="title_and_duties",
                expand_metro=False,
            )
            self.assertEqual([], strict_rows)

            metro_rows = es.collect_expanded_sources(
                ["Data Engineer"],
                ["Dayton, OH"],
                {},
                include_registry=False,
                search_scope="title_and_duties",
                expand_metro=True,
            )
        urls = {r["url"] for r in metro_rows}
        self.assertIn("https://www.themuse.com/jobs/suburbco/data-engineer-1", urls)
        self.assertIn("https://www.themuse.com/jobs/dutyco/ops-spec-2", urls)
        self.assertNotIn("https://www.themuse.com/jobs/trapco/ops-spec-3", urls)

    def test_candidate_filters_duty_clause_and_case_sensitive_state_codes(self) -> None:
        self.assertTrue(
            cf.affirmative_role_in_description(
                "You will serve as a Data Engineer building ETL pipelines.",
                "Data Engineer",
            )
        )
        self.assertFalse(
            cf.affirmative_role_in_description(
                "You will not serve as a Data Engineer building ETL pipelines.",
                "Data Engineer",
            )
        )
        self.assertFalse(
            cf.affirmative_role_in_description(
                "If promoted, you will serve as a Data Engineer leading the team.",
                "Data Engineer",
            )
        )
        self.assertFalse(
            cf.detail_location_matches({"description": "Remote - in office"}, ["IN remote"])
        )
        self.assertFalse(
            cf.detail_location_matches({"description": "Remote / or hybrid"}, ["OR remote"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - IN"}, ["IN remote"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - IN"}, ["Indiana"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - IN"}, ["IN"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - Indiana"}, ["IN"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - OR"}, ["Oregon"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote - Ohio"}, ["Ohio remote"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "remote - CA"}, ["CA remote"])
        )
        self.assertTrue(
            cf.detail_location_matches({"description": "Remote (OH)"}, ["OH remote"])
        )
        self.assertEqual(
            "OK",
            extractors.plain_text(
                "&amp;amp;lt;script&amp;amp;gt;alert(1)&amp;amp;lt;/script&amp;amp;gt;&amp;amp;lt;p&amp;amp;gt;OK&amp;amp;lt;/p&amp;amp;gt;"
            ),
        )

        # discovery_sources.collect honors opt-in expand_metro=True while preserving strict default.
        lever_row = {
            "text": "Data Engineer",
            "hostedUrl": "https://jobs.lever.co/tekton/1",
            "categories": {"location": "Beavercreek, OH", "allLocations": ["Beavercreek, OH"]},
        }
        health = {"lever": {"partial_results": {}, "errors": []}}
        with patch.object(discovery_sources, "CATALOG", (("lever", "tekton"),)), \
                patch.object(discovery_sources, "feed_rows", return_value=[lever_row]):
            self.assertEqual(
                [],
                discovery_sources.collect(["Data Engineer"], ["Dayton, OH"], health, lambda: None, feeds_only=True),
            )
            found = discovery_sources.collect(
                ["Data Engineer"], ["Dayton, OH"], health, lambda: None, feeds_only=True, expand_metro=True
            )
            self.assertEqual(["https://jobs.lever.co/tekton/1"], [c["url"] for c in found])


if __name__ == "__main__":
    unittest.main()
