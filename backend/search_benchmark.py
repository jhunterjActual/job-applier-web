"""Offline reproducible search quality benchmark runner (COV-12, COV-15).

Executes the real search pipeline (`run_job_search_and_matching`, filters,
cross-source requisition deduplication, API-first detail extraction, and
deterministic fit scoring) against mocked HTTP transport and isolated
temporary SQLite databases. Never performs live network calls or touches
production/user data directories.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import html
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
from typing import Any, Iterator
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request

BACKEND_DIR = Path(__file__).resolve().parent
APP_ROOT = BACKEND_DIR.parent
SCRIPTS_DIR = APP_ROOT / "scripts"
DOCS_QUALITY_DIR = APP_ROOT / "docs" / "search-quality"
DEFAULT_V1_REFERENCE = DOCS_QUALITY_DIR / "reference-v1.json"
DEFAULT_V2_REFERENCE = DOCS_QUALITY_DIR / "reference-expanded-v2.json"
BASELINE_FILTERS_PATH = DOCS_QUALITY_DIR / "fixtures" / "candidate_filters_baseline.py"
CANDIDATE_FILTERS_PATH = BACKEND_DIR / "candidate_filters.py"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import candidate_filters
import config
import database
import discovery_repository
import discovery_sources
import expanded_sources
import profile_matcher
import profile_repository
import public_job_feeds
import role_queries
import search_quality
import searcher


_SENSITIVE_OR_SEARCH_ENV_KEYS = (
    "CAREERTRELLIS_DATA_DIR",
    "CAREERTRELLIS_ENVIRONMENT",
    "CAREERTRELLIS_DISCOVERY_MODE",
    "CAREERTRELLIS_EXPANDED_SOURCES",
    "CAREERTRELLIS_ENABLE_UDAYTON",
    "CAREERTRELLIS_ENABLE_ZIPRECRUITER",
    "CAREERTRELLIS_EMPLOYER_BOARDS_JSON",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "USAJOBS_API_KEY",
    "USAJOBS_USER_AGENT",
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "ADZUNA_COUNTRY",
    "SERPAPI_API_KEY",
    "BRAVE_SEARCH_API_KEY",
    "THEMUSE_API_KEY",
)

_BENCHMARK_PUBLIC_HOSTS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "smartrecruiters.com",
    "myworkdayjobs.com",
    "jobapscloud.com",
    "usajobs.gov",
    "adzuna.com",
    "serpapi.com",
    "search.brave.com",
    "remotive.com",
    "arbeitnow.com",
    "himalayas.app",
    "themuse.com",
    "weworkremotely.com",
    "jobicy.com",
    "google.serper.dev",
    "example.com",
    "databricks.example",
    "miamivalley.example",
    "nimbus.example",
    "federalcareers.example",
)


def _is_benchmark_public_host(hostname: str) -> bool:
    host = (hostname or "").lower().rstrip(".")
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in _BENCHMARK_PUBLIC_HOSTS)


def materialize_cell_jobs(
    jobs: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Resolve relative age_days / expires_offset_days into UTC timestamps."""
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    materialized: list[dict[str, Any]] = []
    for raw in jobs:
        item = dict(raw)
        age_days = item.get("age_days")
        if isinstance(age_days, (int, float)) and not isinstance(age_days, bool) and not item.get("posted_at"):
            posted_dt = ref_now - timedelta(days=float(age_days))
            item["posted_at"] = posted_dt.isoformat()
            item["posted_ts"] = int(posted_dt.timestamp())
        exp_offset = item.get("expires_offset_days")
        if isinstance(exp_offset, (int, float)) and not isinstance(exp_offset, bool) and not item.get("expires_at"):
            exp_dt = ref_now + timedelta(days=float(exp_offset))
            item["expires_at"] = exp_dt.isoformat()
            item["expires_ts"] = int(exp_dt.timestamp())
        materialized.append(item)
    return materialized


class _MockHTTPResponse:
    """Minimal urllib response supporting read, read1, status, headers, and geturl."""

    def __init__(
        self,
        body: bytes,
        url: str,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._buf = io.BytesIO(body)
        self._url = url
        self.status = status
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def read1(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_MockHTTPResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        self._buf.close()


class OfflineBenchmarkTransport:
    """In-process deterministic HTTP/ATS/feed mock transport for offline benchmarks."""

    def __init__(self, jobs: list[dict[str, Any]]) -> None:
        self.jobs = materialize_cell_jobs(jobs)
        self._active_cm: Any = None
        self.http_attempts = 0
        self.detail_attempts = 0
        self.detail_successes = 0
        self.by_url: dict[str, dict[str, Any]] = {}
        self.redirect_targets: dict[str, str] = {}
        for job in self.jobs:
            canon = searcher.canonicalize_job_url(str(job.get("url") or "")) or str(job.get("url") or "")
            if canon:
                self.by_url[canon] = job
            redir = str(job.get("redirect_from") or "").strip()
            if redir and canon:
                self.redirect_targets[redir] = canon
                self.by_url[redir] = job

    def _job_for_url(self, url: str) -> dict[str, Any] | None:
        canon = searcher.canonicalize_job_url(url) or url
        return self.by_url.get(canon) or self.by_url.get(url)

    def _jobs_for_source(self, source: str, board: str = "") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for job in self.jobs:
            if str(job.get("source") or "").lower() != source.lower():
                continue
            if board and str(job.get("board") or "").casefold() != board.casefold():
                continue
            out.append(job)
        return out

    def _json_response(self, payload: Any, url: str) -> _MockHTTPResponse:
        return _MockHTTPResponse(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            url,
            headers={"Content-Type": "application/json"},
        )

    def _html_response(self, text: str, url: str) -> _MockHTTPResponse:
        return _MockHTTPResponse(
            text.encode("utf-8"),
            url,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    def _http_error(self, url: str, code: int, msg: str = "Not Found") -> urllib.error.HTTPError:
        return urllib.error.HTTPError(url, code, msg, {}, None)

    def _greenhouse_board_payload(self, board: str) -> dict[str, Any]:
        items = []
        for job in self._jobs_for_source("greenhouse", board):
            items.append({
                "id": int(job["requisition_id"]) if str(job.get("requisition_id", "")).isdigit() else abs(hash(job["id"])) % 900000 + 1000,
                "title": job["title"],
                "absolute_url": job["url"],
                "location": {"name": job.get("location", "")},
                "updated_at": job.get("posted_at", ""),
            })
        return {"jobs": items, "meta": {"total": len(items)}}

    def _greenhouse_detail_payload(self, board: str, job_id: str, url: str) -> dict[str, Any]:
        for job in self.jobs:
            if str(job.get("board") or "").casefold() == board.casefold() and (
                str(job.get("requisition_id") or "") == job_id
                or f"/jobs/{job_id}" in str(job.get("url") or "")
            ):
                if job.get("status") == "closed":
                    raise self._http_error(url, 404, "Not Found")
                comp = f" {job['compensation']}" if job.get("compensation") else ""
                arr = " Remote position." if job.get("remote") else ""
                content = f"<p>{html.escape(job.get('description', ''))}{html.escape(comp)}{html.escape(arr)}</p>"
                return {
                    "id": job_id,
                    "title": job["title"],
                    "company_name": job["employer"],
                    "location": {"name": job.get("location", "")},
                    "content": content,
                    "absolute_url": job["url"],
                    "updated_at": job.get("posted_at", ""),
                    "requisition_id": job.get("requisition_id", job_id),
                }
        raise self._http_error(url, 404, "Not Found")

    def _lever_board_payload(self, board: str, skip: int, limit: int) -> list[dict[str, Any]]:
        if skip > 0:
            return []
        items = []
        for job in self._jobs_for_source("lever", board):
            loc = job.get("location", "")
            items.append({
                "id": str(job.get("requisition_id") or job["id"]),
                "text": job["title"],
                "hostedUrl": job["url"],
                "categories": {"location": loc, "allLocations": [loc] if loc else []},
                "workplaceType": "remote" if job.get("remote") else "on-site",
            })
        return items[:limit]

    def _lever_detail_payload(self, board: str, posting_id: str, url: str) -> dict[str, Any]:
        for job in self.jobs:
            if str(job.get("board") or "").casefold() == board.casefold() and (
                str(job.get("requisition_id") or "") == posting_id
                or str(job.get("url") or "").rstrip("/").endswith(f"/{posting_id}")
            ):
                if job.get("status") == "closed":
                    raise self._http_error(url, 404, "Not Found")
                loc = job.get("location", "")
                return {
                    "id": posting_id,
                    "text": job["title"],
                    "descriptionPlain": job.get("description", ""),
                    "categories": {
                        "location": loc,
                        "allLocations": [loc] if loc else [],
                        "commitment": "Full-time",
                    },
                    "workplaceType": "remote" if job.get("remote") else "on-site",
                    "salaryDescriptionPlain": job.get("compensation", ""),
                }
        raise self._http_error(url, 404, "Not Found")

    def _ashby_board_payload(self, board: str) -> dict[str, Any]:
        items = []
        for job in self._jobs_for_source("ashby", board):
            items.append({
                "id": str(job.get("requisition_id") or job["id"]),
                "title": job["title"],
                "jobUrl": job["url"],
                "location": job.get("location", ""),
                "isListed": True,
                "isRemote": bool(job.get("remote")),
                "workplaceType": "remote" if job.get("remote") else "onsite",
                "employmentType": "FullTime",
                "descriptionPlain": job.get("description", ""),
                "publishedAt": job.get("posted_at", ""),
                "compensation": {"compensationTierSummary": job.get("compensation", "")},
            })
        return {"jobs": items}

    def _smartrecruiters_list_payload(self, board: str, offset: int, limit: int) -> dict[str, Any]:
        if offset > 0:
            return {"totalFound": 0, "offset": offset, "limit": limit, "content": []}
        items = []
        for job in self._jobs_for_source("smartrecruiters", board):
            pid = str(job.get("requisition_id") or "744000000001")
            loc_parts = [p.strip() for p in str(job.get("location") or "").split(",") if p.strip()]
            city = loc_parts[0] if len(loc_parts) >= 1 else ""
            region = loc_parts[1] if len(loc_parts) >= 2 else ""
            country = loc_parts[2] if len(loc_parts) >= 3 else "US"
            items.append({
                "id": pid,
                "name": job["title"],
                "company": {"identifier": board, "name": job["employer"]},
                "location": {
                    "city": city,
                    "region": region,
                    "country": country,
                    "remote": bool(job.get("remote")),
                },
                "typeOfEmployment": {"label": "Full-time"},
                "postingUrl": job["url"],
                "ref": f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{pid}",
                "releasedDate": job.get("posted_at", ""),
            })
        return {"totalFound": len(items), "offset": 0, "limit": limit, "content": items}

    def _smartrecruiters_detail_payload(self, board: str, posting_id: str, url: str) -> dict[str, Any]:
        for job in self._jobs_for_source("smartrecruiters", board):
            pid = str(job.get("requisition_id") or "")
            if pid == posting_id or f"/{posting_id}" in str(job.get("url") or ""):
                if job.get("status") == "closed":
                    raise self._http_error(url, 404, "Not Found")
                loc_parts = [p.strip() for p in str(job.get("location") or "").split(",") if p.strip()]
                return {
                    "id": posting_id,
                    "name": job["title"],
                    "status": "PUBLISHED",
                    "company": {"name": job["employer"]},
                    "location": {
                        "city": loc_parts[0] if len(loc_parts) >= 1 else "",
                        "region": loc_parts[1] if len(loc_parts) >= 2 else "",
                        "country": loc_parts[2] if len(loc_parts) >= 3 else "US",
                        "remote": bool(job.get("remote")),
                    },
                    "typeOfEmployment": {"label": "Full-time"},
                    "jobAd": {
                        "sections": {
                            "jobDescription": {
                                "title": "Description",
                                "text": f"<p>{html.escape(job.get('description', ''))}</p>",
                            }
                        }
                    },
                    "postingUrl": job["url"],
                    "releasedDate": job.get("posted_at", ""),
                }
        raise self._http_error(url, 404, "Not Found")

    def _workday_list_payload(self, tenant: str) -> dict[str, Any]:
        items = []
        for job in self._jobs_for_source("workday", tenant):
            parsed = urllib.parse.urlsplit(job["url"])
            segments = [s for s in parsed.path.split("/") if s]
            ext_path = "/" + "/".join(segments[segments.index("job"):]) if "job" in segments else "/job/unknown"
            items.append({
                "title": job["title"],
                "externalPath": ext_path,
                "locationsText": job.get("location", ""),
                "postedOn": job.get("posted_at", ""),
                "bulletFields": [str(job.get("requisition_id") or "")],
            })
        return {"total": len(items), "jobPostings": items}

    def _workday_detail_payload(self, tenant: str, ext_path: str, url: str) -> dict[str, Any]:
        for job in self._jobs_for_source("workday", tenant):
            if ext_path in str(job.get("url") or ""):
                if job.get("status") == "closed":
                    raise self._http_error(url, 404, "Not Found")
                return {
                    "hiringOrganization": {"name": job["employer"]},
                    "jobPostingInfo": {
                        "title": job["title"],
                        "jobDescription": f"<p>{html.escape(job.get('description', ''))}</p>",
                        "location": job.get("location", ""),
                        "remoteType": "Remote" if job.get("remote") else "On-Site",
                        "timeType": "Full time",
                        "startDate": job.get("posted_at", ""),
                        "endDate": job.get("expires_at", ""),
                        "jobReqId": str(job.get("requisition_id") or ""),
                        "externalUrl": job["url"],
                    },
                }
        raise self._http_error(url, 404, "Not Found")

    def _partner_html_document(self, job: dict[str, Any]) -> str:
        if job.get("snippet_only"):
            return f"<html><head><title>{html.escape(job['title'])}</title></head><body><h1>{html.escape(job['title'])}</h1><p>Short blurb.</p></body></html>"
        ld: dict[str, Any] = {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": job["title"],
            "hiringOrganization": {"@type": "Organization", "name": job["employer"]},
            "description": job.get("description", ""),
            "url": job["url"],
            "jobLocation": {"@type": "Place", "address": job.get("location", "")},
            "datePosted": job.get("posted_at", ""),
        }
        if job.get("remote"):
            ld["jobLocationType"] = "TELECOMMUTE"
        if job.get("expires_at"):
            ld["validThrough"] = job["expires_at"]
        return (
            "<html><head>"
            f"<title>{html.escape(job['title'])}</title>"
            f'<script type="application/ld+json">{json.dumps(ld)}</script>'
            "</head><body>"
            f"<h1>{html.escape(job['title'])}</h1>"
            f"<p>{html.escape(job.get('description', ''))}</p>"
            "</body></html>"
        )

    def handle_fetch_json(
        self,
        url: str,
        budget: Any,
        *,
        api_key: str | None = None,
        payload: dict | None = None,
        reserve: Any = None,
        max_bytes: int = 1024 * 1024,
    ) -> Any:
        self.http_attempts += 1
        budget.take(api_key is not None or urllib.parse.urlsplit(url).hostname == "google.serper.dev")
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        parts = [p for p in parsed.path.split("/") if p]
        if host == "boards-api.greenhouse.io" and len(parts) >= 4 and parts[0] == "v1" and parts[1] == "boards":
            return self._greenhouse_board_payload(urllib.parse.unquote(parts[2]))
        if host == "api.lever.co" and len(parts) >= 3 and parts[0] == "v0" and parts[1] == "postings":
            qs = urllib.parse.parse_qs(parsed.query)
            skip = int((qs.get("skip") or ["0"])[0])
            limit = int((qs.get("limit") or ["20"])[0])
            return self._lever_board_payload(urllib.parse.unquote(parts[2]), skip, limit)
        if host == "api.ashbyhq.com" and len(parts) >= 3:
            return self._ashby_board_payload(urllib.parse.unquote(parts[2]))
        if host == "api.smartrecruiters.com" and len(parts) >= 4 and parts[1] == "companies":
            qs = urllib.parse.parse_qs(parsed.query)
            offset = int((qs.get("offset") or ["0"])[0])
            limit = int((qs.get("limit") or ["100"])[0])
            return self._smartrecruiters_list_payload(urllib.parse.unquote(parts[2]), offset, limit)
        if host == "google.serper.dev":
            return {"organic": []}
        raise discovery_sources.SourceError("invalid_endpoint")

    def handle_public_feed_fetch(self, provider: str, check_cancelled: Any) -> str:
        check_cancelled()
        self.http_attempts += 1
        if provider == "weworkremotely":
            items_xml = []
            for job in self._jobs_for_source("weworkremotely"):
                title = html.escape(f"{job['employer']}: {job['title']}")
                link = html.escape(job["url"])
                desc = html.escape(job.get("description", ""))
                loc = html.escape(job.get("location", "Remote"))
                items_xml.append(
                    f"<item><title>{title}</title><link>{link}</link>"
                    f"<description>{desc}</description><region>{loc}</region></item>"
                )
            return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>{"".join(items_xml)}</channel></rss>'
        if provider == "jobicy":
            rows = []
            for job in self._jobs_for_source("jobicy"):
                rows.append({
                    "jobTitle": job["title"],
                    "url": job["url"],
                    "companyName": job["employer"],
                    "jobGeo": job.get("location", "USA"),
                    "jobDescription": job.get("description", ""),
                    "jobType": ["Full-Time"],
                })
            return json.dumps({"jobs": rows})
        raise discovery_sources.SourceError("invalid_endpoint")

    def handle_url_request(self, req_or_url: Any, timeout: float = 12) -> _MockHTTPResponse:
        url = req_or_url.full_url if hasattr(req_or_url, "full_url") else str(req_or_url)
        self.http_attempts += 1
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        parts = [p for p in parsed.path.split("/") if p]
        qs = urllib.parse.parse_qs(parsed.query)

        if host == "remotive.com":
            rows = [
                {
                    "id": job.get("requisition_id") or job["id"],
                    "title": job["title"],
                    "company_name": job["employer"],
                    "url": job["url"],
                    "description": f"<p>{html.escape(job.get('description', ''))}</p>",
                    "candidate_required_location": job.get("location", "United States"),
                    "salary": job.get("compensation", ""),
                    "job_type": "full_time",
                    "publication_date": job.get("posted_at", ""),
                }
                for job in self._jobs_for_source("remotive")
            ]
            return self._json_response({"jobs": rows}, url)

        if host == "www.arbeitnow.com":
            rows = [
                {
                    "slug": job.get("requisition_id") or job["id"],
                    "title": job["title"],
                    "company_name": job["employer"],
                    "url": job["url"],
                    "description": f"<p>{html.escape(job.get('description', ''))}</p>",
                    "location": job.get("location", "United States"),
                    "remote": bool(job.get("remote")),
                    "job_types": ["full time"],
                    "created_at": job.get("posted_ts", int(time.time())),
                }
                for job in self._jobs_for_source("arbeitnow")
            ]
            return self._json_response({"data": rows}, url)

        if host == "himalayas.app" and parsed.path.startswith("/jobs/api"):
            rows = [
                {
                    "id": job.get("requisition_id") or job["id"],
                    "title": job["title"],
                    "companyName": job["employer"],
                    "guid": job["url"],
                    "applicationLink": job["url"],
                    "description": f"<p>{html.escape(job.get('description', ''))}</p>",
                    "locationRestrictions": [job["location"]] if job.get("location") else [],
                    "minSalary": 150000,
                    "maxSalary": 175000,
                    "currency": "USD",
                    "employmentType": "Full Time",
                    "pubDate": job.get("posted_ts", int(time.time())),
                    "expiryDate": job.get("expires_ts", 0) or None,
                }
                for job in self._jobs_for_source("himalayas")
            ]
            return self._json_response({"jobs": rows}, url)

        if host == "www.themuse.com":
            rows = [
                {
                    "id": job.get("requisition_id") or job["id"],
                    "name": job["title"],
                    "refs": {"landing_page": job["url"]},
                    "company": {"name": job["employer"]},
                    "contents": f"<p>{html.escape(job.get('description', ''))}</p>",
                    "locations": [{"name": job["location"]}] if job.get("location") else [],
                    "publication_date": job.get("posted_at", ""),
                }
                for job in self._jobs_for_source("themuse")
            ]
            return self._json_response({"page": 0, "page_count": 1, "results": rows}, url)

        if host.endswith(".myworkdayjobs.com") and len(parts) >= 4 and parts[0] == "wday" and parts[1] == "cxs":
            tenant = parts[2]
            if parts[-1] == "jobs":
                return self._json_response(self._workday_list_payload(tenant), url)
            if "job" in parts:
                ext_path = "/" + "/".join(parts[parts.index("job"):])
                return self._json_response(self._workday_detail_payload(tenant, ext_path, url), url)

        if host == "boards-api.greenhouse.io" and len(parts) >= 4 and parts[0] == "v1" and parts[1] == "boards":
            board = urllib.parse.unquote(parts[2])
            if len(parts) == 4:
                return self._json_response(self._greenhouse_board_payload(board), url)
            if len(parts) >= 5:
                return self._json_response(self._greenhouse_detail_payload(board, urllib.parse.unquote(parts[4]), url), url)

        if host == "api.lever.co" and len(parts) >= 3 and parts[0] == "v0" and parts[1] == "postings":
            board = urllib.parse.unquote(parts[2])
            if len(parts) == 3:
                skip = int((qs.get("skip") or ["0"])[0])
                limit = int((qs.get("limit") or ["40"])[0])
                return self._json_response(self._lever_board_payload(board, skip, limit), url)
            return self._json_response(self._lever_detail_payload(board, urllib.parse.unquote(parts[3]), url), url)

        if host == "api.ashbyhq.com" and len(parts) >= 3:
            return self._json_response(self._ashby_board_payload(urllib.parse.unquote(parts[2])), url)

        if host == "api.smartrecruiters.com" and len(parts) >= 4 and parts[1] == "companies":
            board = urllib.parse.unquote(parts[2])
            if len(parts) == 4:
                offset = int((qs.get("offset") or ["0"])[0])
                limit = int((qs.get("limit") or ["100"])[0])
                return self._json_response(self._smartrecruiters_list_payload(board, offset, limit), url)
            return self._json_response(self._smartrecruiters_detail_payload(board, urllib.parse.unquote(parts[4]), url), url)

        if host == "jobapscloud.com":
            if parsed.path.rstrip("/") == "/Dayton":
                tr_rows = []
                for job in self._jobs_for_source("jobaps"):
                    tr_rows.append(
                        f"<tr><td><a href=\"{html.escape(job['url'])}\">{html.escape(job['title'])}</a></td>"
                        f"<td>{html.escape(job.get('location', 'Dayton, OH'))}</td>"
                        f"<td>{html.escape(job.get('compensation', ''))}</td>"
                        f"<td>12/31/2026</td></tr>"
                    )
                # Explicit ClassSpecs trap row (COV-05 must exclude this)
                tr_rows.append(
                    "<tr><td><a href=\"https://jobapscloud.com/Dayton/ClassSpecs/999\">"
                    "Data Architect Class Spec</a></td><td>Dayton, OH</td><td></td><td>Continuous</td></tr>"
                )
                return self._html_response(f"<html><body><table>{''.join(tr_rows)}</table></body></html>", url)
            job = self._job_for_url(url)
            if job and job.get("status") != "closed":
                detail_html = (
                    "<html><body>"
                    f"<h1>{html.escape(job['title'])}</h1>"
                    "<table>"
                    f"<tr><th>Department</th><td>{html.escape(job['employer'])}</td></tr>"
                    f"<tr><th>Location</th><td>{html.escape(job.get('location', 'Dayton, OH'))}</td></tr>"
                    f"<tr><th>Salary</th><td>{html.escape(job.get('compensation', '$100,000 - $130,000'))}</td></tr>"
                    "<tr><th>Closing Date</th><td>12/31/2026</td></tr>"
                    "</table>"
                    f"<div id=\"duties\">{html.escape(job.get('description', ''))}</div>"
                    "</body></html>"
                )
                return self._html_response(detail_html, url)
            raise self._http_error(url, 404, "Not Found")

        if host == "data.usajobs.gov":
            kw_filter = (qs.get("Keyword") or [""])[0].strip()
            items = []
            for job in self._jobs_for_source("usajobs"):
                req_id = str(job.get("requisition_id") or "")
                if kw_filter.isdigit() and kw_filter != req_id:
                    continue
                employer_str = str(job.get("employer") or "").strip()
                if " - " in employer_str:
                    dept_name, org_name = (part.strip() for part in employer_str.split(" - ", 1))
                else:
                    dept_name, org_name = "Department of Defense", employer_str
                items.append({
                    "MatchedObjectId": req_id,
                    "MatchedObjectDescriptor": {
                        "PositionID": req_id,
                        "PositionTitle": job["title"],
                        "OrganizationName": org_name,
                        "DepartmentName": dept_name,
                        "PositionURI": job["url"],
                        "PositionLocationDisplay": job.get("location", "Dayton, OH"),
                        "PublicationStartDate": job.get("posted_at", ""),
                        "ApplicationCloseDate": job.get("expires_at", "2027-06-30T23:59:59Z"),
                        "PositionSchedule": [{"Name": "Full-time"}],
                        "PositionRemuneration": [{"MinimumRange": "130000", "MaximumRange": "165000", "RateIntervalCode": "PA"}],
                        "QualificationSummary": job.get("description", ""),
                        "UserArea": {
                            "Details": {
                                "JobSummary": job.get("description", ""),
                                "MajorDuties": job.get("description", ""),
                                "RemoteIndicator": bool(job.get("remote")),
                                "TeleworkEligible": bool(job.get("telework_eligible")),
                                "SecurityClearance": job.get("clearance", ""),
                                "LowGrade": "13",
                                "HighGrade": "14",
                            }
                        },
                    },
                })
            return self._json_response(
                {"SearchResult": {"SearchResultCountAll": len(items), "SearchResultItems": items}},
                url,
            )

        if host == "api.adzuna.com":
            rows = [
                {
                    "id": str(job.get("requisition_id") or job["id"]),
                    "title": job["title"],
                    "redirect_url": job.get("redirect_from") or job["url"],
                    "company": {"display_name": job["employer"]},
                    "location": {"display_name": job.get("location", "")},
                    "description": job.get("description", "")[:220],
                    "salary_min": 150000,
                    "salary_max": 175000,
                    "created": job.get("posted_at", ""),
                    "contract_time": "full_time",
                }
                for job in self._jobs_for_source("adzuna")
            ]
            return self._json_response({"count": len(rows), "results": rows}, url)

        if host == "serpapi.com":
            rows = [
                {
                    "job_id": str(job.get("requisition_id") or job["id"]),
                    "title": job["title"],
                    "company_name": job["employer"],
                    "location": job.get("location", ""),
                    "description": job.get("description", "")[:240],
                    "apply_options": [{"title": "Apply", "link": job["url"]}],
                    "detected_extensions": {
                        "posted_at": job.get("posted_at", ""),
                        "work_from_home": bool(job.get("remote")),
                        "schedule_type": "Full-time",
                    },
                }
                for job in self._jobs_for_source("serpapi")
            ]
            return self._json_response({"jobs_results": rows}, url)

        if host == "api.search.brave.com":
            rows = [
                {
                    "url": job["url"],
                    "title": job["title"],
                    "description": job.get("description", "")[:240],
                }
                for job in self._jobs_for_source("brave")
            ]
            return self._json_response({"web": {"results": rows}}, url)

        # Adzuna redirect or partner/custom career landing page
        target_url = self.redirect_targets.get(url, url)
        job = self._job_for_url(target_url) or self._job_for_url(url)
        if job:
            if job.get("status") == "closed":
                raise self._http_error(target_url, 404, "Not Found")
            return self._html_response(self._partner_html_document(job), target_url)

        raise self._http_error(url, 404, "Not Found")

    @contextmanager
    def activate(self) -> Iterator["OfflineBenchmarkTransport"]:
        orig_getaddrinfo = socket.getaddrinfo
        orig_min_interval = expanded_sources._GLOBAL_RATE_LIMITER.min_interval
        discovery_sources.clear_feed_cache()
        expanded_sources.clear_circuit_breakers()
        expanded_sources._GLOBAL_RATE_LIMITER.min_interval = 0.0

        def fake_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
            if isinstance(host, str) and _is_benchmark_public_host(host):
                p = int(port) if port else 443
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))]
            return orig_getaddrinfo(host, port, *args, **kwargs)

        transport = self

        class FakeOpener:
            def open(self, req: Any, timeout: float = 12) -> _MockHTTPResponse:
                return transport.handle_url_request(req, timeout=timeout)

        orig_inspect = searcher.inspect_job_posting

        def tracked_inspect(url: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
            transport.detail_attempts += 1
            outcome = orig_inspect(url, *args, **kwargs)
            if outcome.get("status") == "ok":
                transport.detail_successes += 1
            return outcome

        def fake_browser_scrape(url: str, allow_partial: bool = False, diagnostic: dict | None = None) -> dict[str, Any]:
            job = transport._job_for_url(url)
            if not job or job.get("status") == "closed":
                if diagnostic is not None:
                    diagnostic.update({"status": "stale", "reason": "Posting closed in offline fixture."})
                return {}
            details = {
                "title": job["title"],
                "company": job["employer"],
                "description": job.get("description", ""),
                "url": job["url"],
                "location": job.get("location", ""),
                "work_arrangement": job.get("work_arrangement") or ("remote" if job.get("remote") else ""),
                "employment_type": job.get("employment_type", ""),
                "compensation": job.get("compensation", ""),
                "source": job.get("source", "unknown"),
            }
            if diagnostic is not None:
                diagnostic.update({"status": "ok", "reason": ""})
            return details

        with (
            unittest.mock.patch("socket.getaddrinfo", side_effect=fake_getaddrinfo),
            unittest.mock.patch.object(discovery_sources, "fetch_json", side_effect=self.handle_fetch_json),
            unittest.mock.patch.object(public_job_feeds, "_fetch", side_effect=self.handle_public_feed_fetch),
            unittest.mock.patch.object(searcher, "search_yahoo_jobs", return_value=[]),
            unittest.mock.patch("urllib.request.build_opener", return_value=FakeOpener()),
            unittest.mock.patch("urllib.request.urlopen", side_effect=self.handle_url_request),
            unittest.mock.patch.object(searcher, "_scrape_job_details_browser", side_effect=fake_browser_scrape),
            unittest.mock.patch.object(searcher, "inspect_job_posting", side_effect=tracked_inspect),
        ):
            try:
                yield self
            finally:
                expanded_sources._GLOBAL_RATE_LIMITER.min_interval = orig_min_interval
                discovery_sources.clear_feed_cache()
                expanded_sources.clear_circuit_breakers()

    def __enter__(self) -> "OfflineBenchmarkTransport":
        self._active_cm = self.activate()
        return self._active_cm.__enter__()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> Any:
        cm = self._active_cm
        self._active_cm = None
        if cm is not None:
            return cm.__exit__(exc_type, exc_val, exc_tb)
        return False


@contextmanager
def _isolated_sqlite_env() -> Iterator[tuple[profile_repository.SQLiteProfileRepository, discovery_repository.SQLiteDiscoveryRepository, Path]]:
    saved_env = {k: os.environ.get(k) for k in _SENSITIVE_OR_SEARCH_ENV_KEYS}
    orig_data_dir = config.DATA_DIR
    orig_upload_dir = config.UPLOAD_DIR
    orig_output_dir = config.OUTPUT_DIR
    orig_db_path = config.DB_PATH
    orig_db_module_path = database.DB_PATH

    with tempfile.TemporaryDirectory(prefix="ct_bench_") as tmp:
        tmp_path = Path(tmp).resolve()
        (tmp_path / "uploads").mkdir(parents=True, exist_ok=True)
        (tmp_path / "output").mkdir(parents=True, exist_ok=True)
        (tmp_path / "public-job-feeds").mkdir(parents=True, exist_ok=True)
        db_path = tmp_path / "jobapplier.db"

        for k in _SENSITIVE_OR_SEARCH_ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["CAREERTRELLIS_DATA_DIR"] = str(tmp_path)
        os.environ["CAREERTRELLIS_ENVIRONMENT"] = "local"
        os.environ["CAREERTRELLIS_DISCOVERY_MODE"] = "legacy"

        config.DATA_DIR = tmp_path
        config.UPLOAD_DIR = tmp_path / "uploads"
        config.OUTPUT_DIR = tmp_path / "output"
        config.DB_PATH = db_path
        database.DB_PATH = db_path
        database.init_db()

        prof_repo = profile_repository.SQLiteProfileRepository()
        disc_repo = discovery_repository.SQLiteDiscoveryRepository()
        try:
            yield prof_repo, disc_repo, tmp_path
        finally:
            config.DATA_DIR = orig_data_dir
            config.UPLOAD_DIR = orig_upload_dir
            config.OUTPUT_DIR = orig_output_dir
            config.DB_PATH = orig_db_path
            database.DB_PATH = orig_db_module_path
            for k, old_val in saved_env.items():
                if old_val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old_val


@contextmanager
def _baseline_filters_context() -> Iterator[None]:
    """Patch candidate_filters with the retained v1 baseline filter module."""
    spec = importlib.util.spec_from_file_location("ct_v1_baseline_filters", BASELINE_FILTERS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load baseline filters at {BASELINE_FILTERS_PATH}")
    v1_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v1_mod)

    def v1_location_matches(row: dict, locations: Any, *, expand_metro: bool = False) -> bool:
        return v1_mod.location_matches(row, locations)

    def v1_needs_location_details(row: dict, locations: Any, *, expand_metro: bool = False) -> bool:
        return v1_mod.needs_location_details(row, locations)

    def v1_detail_location_matches(details: dict, locations: Any, *, expand_metro: bool = False) -> bool:
        return v1_mod.detail_location_matches(details, locations)

    def v1_matches_role_scope(details: dict | None, keywords: Any, search_scope: str = "title") -> bool:
        if not isinstance(details, dict):
            return False
        return v1_mod.role_matches(details.get("title", ""), keywords)

    with unittest.mock.patch.multiple(
        candidate_filters,
        role_matches=v1_mod.role_matches,
        location_matches=v1_location_matches,
        needs_location_details=v1_needs_location_details,
        detail_location_matches=v1_detail_location_matches,
        matches_role_scope=v1_matches_role_scope,
    ):
        yield


def _extract_allowed_diagnostics(provider_health: dict[str, Any]) -> dict[str, int]:
    """Aggregate only counters accepted by scripts/search_quality.py."""
    agg: dict[str, int] = {}
    for health in (provider_health or {}).values():
        if not isinstance(health, dict):
            continue
        for key in search_quality.DIAGNOSTIC_COUNTERS:
            val = health.get(key)
            if type(val) is int and val >= 0:
                agg[key] = agg.get(key, 0) + val
        reasons = health.get("rejection_reasons")
        if isinstance(reasons, dict):
            for key in ("query_mismatch", "eligibility_unknown", "stale", "provider_error"):
                val = reasons.get(key)
                if type(val) is int and val >= 0:
                    agg[key] = agg.get(key, 0) + val
        partial = health.get("partial_results")
        if isinstance(partial, dict):
            for key in ("timeouts", "catalog_page_limits"):
                val = partial.get(key)
                if type(val) is int and val >= 0:
                    agg[key] = agg.get(key, 0) + val
    return agg


def _build_url_to_job_id_map(jobs: list[dict[str, Any]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for job in jobs:
        job_id = str(job["id"])
        for candidate_url in (job.get("url"), job.get("redirect_from")):
            if not candidate_url:
                continue
            canon = searcher.canonicalize_job_url(str(candidate_url)) or str(candidate_url)
            mapping[canon] = job_id
            mapping[str(candidate_url)] = job_id
    return mapping


def _setup_profile_in_db(
    prof_repo: profile_repository.SQLiteProfileRepository,
    profile: dict[str, Any],
    *,
    with_dummy_ai_key: bool = False,
) -> None:
    prof_repo.update_profile({
        "name": "Benchmark Candidate",
        "email": "benchmark@careertrellis.example",
        "phone": "",
        "github": "",
        "linkedin": "",
        "website": "",
        "base_resume_text": profile["base_resume_text"],
        "base_resume_name": "Benchmark Resume",
        "resume_mode": profile.get("resume_mode", "general_professional"),
        "professional_evidence": profile.get("professional_evidence") or {},
        "ai_provider": "gemini",
        "ai_model": "gemini-2.5-flash",
        "maps_provider": "openstreetmap",
        "prefer_us_headquarters": True,
        "interface_language": "en",
    })
    if with_dummy_ai_key:
        prof_repo._run(
            lambda conn: conn.execute(
                "UPDATE profile SET gemini_api_key = ? WHERE id = 1",
                ("offline-baseline-ai-key",),
            ),
            write=True,
        )


def _flat_baseline_ai_batch(
    resume_text: str,
    jobs_batch: list[dict[str, Any]],
    api_key: str,
    ai_provider: str = "gemini",
    ai_model: str | None = None,
) -> dict[str, Any]:
    return {
        "success": True,
        "matches": [
            {
                "index": idx,
                "match_score": 75,
                "match_analysis": "Baseline AI match.",
            }
            for idx in range(len(jobs_batch))
        ],
    }


def run_profile_simulation(
    profile: dict[str, Any],
    cell: dict[str, Any],
    *,
    mode: str,
    keyless: bool = False,
    reference_now: datetime | None = None,
    use_v1_baseline_filters: bool = True,
) -> dict[str, Any]:
    """Execute one profile cell end-to-end in `baseline` or `updated` mode."""
    if mode not in {"baseline", "updated"}:
        raise ValueError(f"Unsupported benchmark mode: {mode!r}")

    cell_jobs = cell["jobs"]
    url_to_id = _build_url_to_job_id_map(cell_jobs)
    target_roles = list(profile.get("target_roles") or [])
    location_str = str(profile.get("location") or "")

    with _isolated_sqlite_env() as (prof_repo, disc_repo, _tmp_dir):
        _setup_profile_in_db(
            prof_repo,
            profile,
            with_dummy_ai_key=(mode == "baseline" and not keyless),
        )

        if keyless:
            keywords_arg = ""
        elif mode == "baseline":
            keywords_arg = role_queries.encode_titles("; ".join(target_roles[:3]), alternatives=True) if target_roles else ""
        else:
            encoded_titles = role_queries.encode_titles("; ".join(target_roles[:3]), alternatives=True) if target_roles else ""
            keywords_arg = role_queries.encode_search_options(
                encoded_titles,
                search_scope=str(profile.get("search_scope") or "title_and_duties"),
                expand_metro=bool(profile.get("expand_metro", True)),
                remote_only=bool(profile.get("remote_only", False)),
            )

        with OfflineBenchmarkTransport(cell_jobs) as transport:
            started = time.perf_counter()
            if mode == "baseline":
                filter_ctx = _baseline_filters_context() if use_v1_baseline_filters else contextmanager(lambda: (yield))()
                ai_patch = (
                    unittest.mock.patch.object(searcher, "analyze_job_matches_batch", side_effect=_flat_baseline_ai_batch)
                    if not keyless
                    else contextmanager(lambda: (yield))()
                )
                with filter_ctx, ai_patch:
                    result = searcher.run_job_search_and_matching(
                        keywords_arg,
                        location_str,
                        job_repository=disc_repo,
                        profile_repository=prof_repo,
                        discovery_mode="hybrid_feeds",
                    )
            else:
                result = searcher.run_job_search_and_matching(
                    keywords_arg,
                    location_str,
                    job_repository=disc_repo,
                    profile_repository=prof_repo,
                    search_scope=str(profile.get("search_scope") or "title_and_duties"),
                    expand_metro=bool(profile.get("expand_metro", True)),
                    remote_only=bool(profile.get("remote_only", False)),
                    search_credentials=profile.get("credentials"),
                    discovery_mode="expanded",
                )
            wall_clock_ms = round((time.perf_counter() - started) * 1000.0, 2)

        saved_jobs = disc_repo.list_jobs(include_archived=False)
        prov_map = disc_repo.get_job_provenance_map([j["url"] for j in saved_jobs]) if mode == "updated" else {}

    # Rank saved jobs by match_score DESC (matching production UI ordering) while preserving insertion tie-order.
    ranked_jobs = sorted(saved_jobs, key=lambda j: int(j.get("match_score") or 0), reverse=True)
    ranked_ids: list[str] = []
    for job in ranked_jobs:
        canon = searcher.canonicalize_job_url(job["url"]) or job["url"]
        jid = url_to_id.get(canon) or url_to_id.get(job["url"])
        if jid:
            ranked_ids.append(jid)

    counts = result.get("counts") or {}
    provider_health = result.get("provider_health") or {}
    stale_filtered_count = sum(
        int((h.get("rejection_reasons") or {}).get("stale", 0))
        for h in provider_health.values()
        if isinstance(h, dict)
    )

    # Compute explanation, dealbreaker, freshness, and source diversity metrics from persisted records.
    explained_jobs = 0
    dealbreaker_jobs = 0
    dealbreaker_total = 0
    freshness_badges = 0
    contributing_sources: set[str] = set()
    uncertain_dup_saved = 0
    dealbreakers_by_id: dict[str, list[str]] = {}

    for job in ranked_jobs:
        canon = searcher.canonicalize_job_url(job["url"]) or job["url"]
        jid = url_to_id.get(canon) or url_to_id.get(job["url"])
        prov = prov_map.get(canon) or {}
        fit = prov.get("fit_breakdown") or {}
        fresh = prov.get("freshness") or {}
        src = str(prov.get("primary_source") or job.get("source") or "").strip().lower()
        if src:
            contributing_sources.add(src)
        for extra_src in prov.get("also_seen_on") or []:
            if isinstance(extra_src, str) and extra_src.strip():
                contributing_sources.add(extra_src.strip().lower())
        if prov.get("uncertain_duplicate"):
            uncertain_dup_saved += 1

        if (
            isinstance(fit, dict)
            and isinstance(fit.get("sub_scores"), dict)
            and "deterministic_score" in fit
            and bool(job.get("match_analysis"))
        ):
            explained_jobs += 1
        actual_dbs: list[str] = []
        if isinstance(fit.get("dealbreakers"), list):
            actual_dbs = [str(d) for d in fit["dealbreakers"] if isinstance(d, str)]
            if actual_dbs:
                dealbreaker_jobs += 1
                dealbreaker_total += len(actual_dbs)
        if jid:
            dealbreakers_by_id[jid] = actual_dbs
        if isinstance(fresh, dict) and fresh.get("label"):
            freshness_badges += 1

    dealbreaker_mismatches: list[str] = []
    if mode == "updated":
        for fixture_job in cell_jobs:
            if "expected_dealbreakers" not in fixture_job:
                continue
            expected_dbs = sorted(str(d) for d in (fixture_job.get("expected_dealbreakers") or []))
            fid = str(fixture_job["id"])
            if fid not in dealbreakers_by_id:
                dealbreaker_mismatches.append(
                    f"{cell['id']}:{fid}: not saved (expected {expected_dbs})"
                )
                continue
            actual_dbs = sorted(dealbreakers_by_id[fid])
            if actual_dbs != expected_dbs:
                dealbreaker_mismatches.append(
                    f"{cell['id']}:{fid}: expected {expected_dbs}, got {actual_dbs}"
                )
    dealbreakers_verified = mode == "updated" and not dealbreaker_mismatches

    discovered_sources = {
        prov_name
        for prov_name, h in provider_health.items()
        if isinstance(h, dict) and int(h.get("valid_discovered") or 0) > 0
    }

    obs_cell = {
        "id": cell["id"],
        "ranked_ids": ranked_ids,
        "http_attempts": transport.http_attempts,
        "detail_attempts": transport.detail_attempts,
        "detail_successes": transport.detail_successes,
        "latency_ms": wall_clock_ms,
        "diagnostics": _extract_allowed_diagnostics(provider_health),
        "unmeasured_stages": [],
    }
    single_ref = {"version": "eval", "cells": [cell]}
    single_obs = {"reference_version": "eval", "kind": "offline_pipeline_simulation", "cells": [obs_cell]}
    sq_metrics = search_quality.evaluate(single_ref, single_obs)["cells"][cell["id"]]

    dup_rate = sq_metrics["duplicate_rate"] if sq_metrics["duplicate_rate"] is not None else 0.0
    duplicate_count = round(dup_rate * len(ranked_ids)) if ranked_ids else 0

    return {
        "profile_id": profile["id"],
        "label": profile["label"],
        "mode": mode,
        "keyless": keyless,
        "success": bool(result.get("success")),
        "outcome": result.get("outcome"),
        "failure_code": result.get("failure_code"),
        "discovered_count": int(counts.get("discovered") or 0),
        "inspected_count": int(counts.get("inspected") or 0),
        "saved_count": len(ranked_jobs),
        "unique_eligible_count": int(sq_metrics["unique_eligible_jobs"]),
        "employer_diversity": int(sq_metrics["unique_eligible_employers"]),
        "duplicate_count": int(duplicate_count),
        "duplicate_rate": round(float(dup_rate), 6),
        "dedup_merged_count": int(counts.get("dedup_merged") or 0),
        "uncertain_duplicates_count": max(int(counts.get("uncertain_duplicates") or 0), uncertain_dup_saved),
        "stale_filtered_count": int(stale_filtered_count),
        "precision_at_10": float(sq_metrics["precision_at_10"]),
        "precision_all_returned": float(sq_metrics["precision_all_returned"]) if sq_metrics["precision_all_returned"] is not None else 0.0,
        "known_set_recall": float(sq_metrics["known_set_recall"]) if sq_metrics["known_set_recall"] is not None else 0.0,
        "missed_positive_identities": sq_metrics["missed_positive_identities"],
        "keyless_scored_count": int(counts.get("deterministic_scored") or 0),
        "match_explanation_coverage": round(explained_jobs / len(ranked_jobs), 4) if ranked_jobs else 0.0,
        "dealbreaker_detection_count": int(dealbreaker_total),
        "dealbreaker_jobs_count": int(dealbreaker_jobs),
        "dealbreaker_mismatches": dealbreaker_mismatches,
        "dealbreakers_verified": bool(dealbreakers_verified),
        "freshness_badge_count": int(freshness_badges),
        "source_count": len(contributing_sources | discovered_sources),
        "sources_contributing": sorted(contributing_sources | discovered_sources),
        "http_attempts": int(transport.http_attempts),
        "detail_attempts": int(transport.detail_attempts),
        "detail_successes": int(transport.detail_successes),
        "detail_success_rate": sq_metrics["detail_success_rate"],
        "requests_per_usable_result": sq_metrics["requests_per_usable_result"],
        "latency_ms": wall_clock_ms,
        "observation_cell": obs_cell,
        "sq_metrics": sq_metrics,
    }


def _aggregate_mode_metrics(profile_runs: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(profile_runs)
    total_unique = sum(r["unique_eligible_count"] for r in profile_runs)
    total_http = sum(r["http_attempts"] for r in profile_runs)
    total_detail_att = sum(r["detail_attempts"] for r in profile_runs)
    total_detail_ok = sum(r["detail_successes"] for r in profile_runs)
    total_saved = sum(r["saved_count"] for r in profile_runs)
    total_dups = sum(r["duplicate_count"] for r in profile_runs)
    all_sources = sorted({s for r in profile_runs for s in r["sources_contributing"]})

    return {
        "profile_count": count,
        "discovered_count": sum(r["discovered_count"] for r in profile_runs),
        "unique_eligible_count": total_unique,
        "employer_diversity": sum(r["employer_diversity"] for r in profile_runs),
        "duplicate_count": total_dups,
        "duplicate_rate": round(total_dups / total_saved, 6) if total_saved else 0.0,
        "dedup_merged_count": sum(r["dedup_merged_count"] for r in profile_runs),
        "uncertain_duplicates_count": sum(r["uncertain_duplicates_count"] for r in profile_runs),
        "stale_filtered_count": sum(r["stale_filtered_count"] for r in profile_runs),
        "avg_precision_at_10": round(sum(r["precision_at_10"] for r in profile_runs) / count, 6) if count else 0.0,
        "known_set_recall": round(sum(r["known_set_recall"] for r in profile_runs) / count, 6) if count else 0.0,
        "keyless_scored_count": sum(r["keyless_scored_count"] for r in profile_runs),
        "match_explanation_coverage": round(sum(r["match_explanation_coverage"] for r in profile_runs) / count, 4) if count else 0.0,
        "dealbreaker_detection_count": sum(r["dealbreaker_detection_count"] for r in profile_runs),
        "freshness_badge_count": sum(r["freshness_badge_count"] for r in profile_runs),
        "source_count": len(all_sources),
        "sources_contributing": all_sources,
        "http_attempts": total_http,
        "detail_attempts": total_detail_att,
        "detail_successes": total_detail_ok,
        "detail_success_rate": round(total_detail_ok / total_detail_att, 4) if total_detail_att else None,
        "requests_per_usable_result": round(total_http / total_unique, 4) if total_unique else None,
        "latency_ms": round(sum(r["latency_ms"] for r in profile_runs), 2),
    }


def run_v1_filter_check(
    v1_reference_path: Path = DEFAULT_V1_REFERENCE,
    *,
    candidate_filters_path: Path = CANDIDATE_FILTERS_PATH,
    baseline_filters_path: Path = BASELINE_FILTERS_PATH,
) -> dict[str, Any]:
    """Run scripts/search_quality.py --filters comparison on reference-v1.json."""
    ref = json.loads(Path(v1_reference_path).read_text(encoding="utf-8"))
    before_obs = search_quality.replay(ref, baseline_filters_path, role_scope="title")
    after_obs = search_quality.replay(ref, candidate_filters_path, role_scope="title")
    before_report = search_quality.evaluate(ref, before_obs)
    after_report = search_quality.evaluate(ref, after_obs)
    comparison = search_quality.compare(before_report, after_report, ref["thresholds"])
    return {
        "reference_version": ref["version"],
        "before_cells": before_report["cells"],
        "after_cells": after_report["cells"],
        "comparison": comparison,
    }


def _v1_cell_to_fixture_jobs(cell: dict[str, Any], *, updated: bool) -> list[dict[str, Any]]:
    """Map reference-v1.json controls into deterministic offline ATS/feed postings."""
    cell_id = cell["id"]
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(cell["jobs"]):
        jid = row["id"]
        slug = re.sub(r"[^a-z0-9]+", "-", f"{cell_id}-{jid}").strip("-")
        req_id = f"900{idx + 1}"
        employer = row["employer"]
        if jid == "duplicate":
            source = "serpapi" if updated else "lever"
            board = "" if updated else "tekton"
            url = (
                f"https://careers.example.com/apply/{cell_id}/{req_id}"
                if updated
                else f"https://jobs.lever.co/tekton/11111111-1111-1111-1111-1111111190{idx + 1}"
            )
            req = "9001" if updated else f"TEK-{req_id}"
            if updated:
                employer = "Databricks"
        elif jid == "duties":
            source = "remotive" if (updated and row.get("remote")) else ("themuse" if updated else "greenhouse")
            board = "" if updated else "clear"
            url = (
                f"https://remotive.com/remote-jobs/eng/{slug}"
                if (updated and row.get("remote"))
                else (
                    f"https://www.themuse.com/jobs/exampleduties/{slug}"
                    if updated
                    else f"https://boards.greenhouse.io/clear/jobs/{req_id}"
                )
            )
            req = req_id
        else:
            source = "greenhouse"
            board = "databricks" if updated else "clear"
            url = f"https://boards.greenhouse.io/{board}/jobs/{req_id}"
            req = "9001" if jid == "exact" else req_id
            if updated and jid == "exact":
                employer = "Databricks"

        out.append({
            "id": jid,
            "identity": row["identity"],
            "employer": employer,
            "source": source,
            "board": board,
            "url": url,
            "requisition_id": req,
            "title": row["title"],
            "location": row.get("location", ""),
            "remote": bool(row.get("remote")),
            "work_arrangement": "remote" if row.get("remote") else ("on_site" if row.get("location") else ""),
            "age_days": 2,
            "status": row["status"],
            "relevant": row["relevant"],
            "description": f"{row.get('description', '')} Relevant systems engineering and software delivery.",
            "judgment": row.get("judgment", ""),
        })
    return out


def run_v1_observations_comparison(
    v1_reference_path: Path = DEFAULT_V1_REFERENCE,
) -> dict[str, Any]:
    """Run reference-v1.json --observations end-to-end baseline vs updated comparison."""
    ref = json.loads(Path(v1_reference_path).read_text(encoding="utf-8"))
    before_cells_obs: list[dict[str, Any]] = []
    after_cells_obs: list[dict[str, Any]] = []

    for cell in ref["cells"]:
        role_title = cell["role"].title()
        loc = cell["location"]
        profile = {
            "id": cell["id"],
            "label": cell["id"],
            "role": role_title,
            "location": loc,
            "target_roles": [role_title],
            "search_scope": "title_and_duties",
            "expand_metro": False,
            "remote_only": False,
            "base_resume_text": (
                f"Experienced {role_title} building production systems, "
                f"systems engineering, and software delivery in {loc}."
            ),
            "credentials": {"serpapi_api_key": "offline-bench-serpapi-key"},
        }

        before_cell = {**cell, "jobs": _v1_cell_to_fixture_jobs(cell, updated=False)}
        after_cell = {**cell, "jobs": _v1_cell_to_fixture_jobs(cell, updated=True)}

        before_res = run_profile_simulation(
            profile,
            before_cell,
            mode="baseline",
            keyless=False,
            use_v1_baseline_filters=True,
        )
        after_res = run_profile_simulation(
            profile,
            after_cell,
            mode="updated",
            keyless=False,
        )
        before_cells_obs.append(before_res["observation_cell"])
        after_cells_obs.append(after_res["observation_cell"])

    before_observations = {
        "reference_version": ref["version"],
        "kind": "offline_pipeline_simulation",
        "cells": before_cells_obs,
    }
    after_observations = {
        "reference_version": ref["version"],
        "kind": "offline_pipeline_simulation",
        "cells": after_cells_obs,
    }
    before_eval = search_quality.evaluate(ref, before_observations)
    after_eval = search_quality.evaluate(ref, after_observations)
    comparison = search_quality.compare(before_eval, after_eval, ref["thresholds"])
    return {
        "reference_version": ref["version"],
        "before_observations": before_observations,
        "after_observations": after_observations,
        "before_report": before_eval,
        "after_report": after_eval,
        "comparison": comparison,
    }


def run_expanded_v2_benchmark(
    v2_reference_path: Path = DEFAULT_V2_REFERENCE,
) -> dict[str, Any]:
    """Run multi-profile before/after + keyless offline pipeline benchmark on v2 reference."""
    ref = json.loads(Path(v2_reference_path).read_text(encoding="utf-8"))
    cells_by_id = {cell["id"]: cell for cell in ref["cells"]}
    reference_now = datetime.now(timezone.utc)

    baseline_runs: list[dict[str, Any]] = []
    updated_runs: list[dict[str, Any]] = []
    keyless_baseline_runs: list[dict[str, Any]] = []
    keyless_updated_runs: list[dict[str, Any]] = []

    for profile in ref["profiles"]:
        cell = cells_by_id[profile["id"]]
        baseline_runs.append(
            run_profile_simulation(
                profile,
                cell,
                mode="baseline",
                keyless=False,
                reference_now=reference_now,
                use_v1_baseline_filters=True,
            )
        )
        updated_runs.append(
            run_profile_simulation(
                profile,
                cell,
                mode="updated",
                keyless=False,
                reference_now=reference_now,
            )
        )
        keyless_baseline_runs.append(
            run_profile_simulation(
                profile,
                cell,
                mode="baseline",
                keyless=True,
                reference_now=reference_now,
                use_v1_baseline_filters=True,
            )
        )
        keyless_updated_runs.append(
            run_profile_simulation(
                profile,
                cell,
                mode="updated",
                keyless=True,
                reference_now=reference_now,
            )
        )

    baseline_obs = {
        "reference_version": ref["version"],
        "kind": "offline_pipeline_simulation",
        "cells": [r["observation_cell"] for r in baseline_runs],
    }
    updated_obs = {
        "reference_version": ref["version"],
        "kind": "offline_pipeline_simulation",
        "cells": [r["observation_cell"] for r in updated_runs],
    }
    baseline_eval = search_quality.evaluate(ref, baseline_obs)
    updated_eval = search_quality.evaluate(ref, updated_obs)
    comparison = search_quality.compare(baseline_eval, updated_eval, ref["thresholds"])

    baseline_agg = _aggregate_mode_metrics(baseline_runs)
    updated_agg = _aggregate_mode_metrics(updated_runs)

    deltas = {
        "discovered_count_delta": updated_agg["discovered_count"] - baseline_agg["discovered_count"],
        "unique_eligible_count_delta": updated_agg["unique_eligible_count"] - baseline_agg["unique_eligible_count"],
        "employer_diversity_delta": updated_agg["employer_diversity"] - baseline_agg["employer_diversity"],
        "duplicate_rate_delta": round(updated_agg["duplicate_rate"] - baseline_agg["duplicate_rate"], 6),
        "avg_precision_at_10_delta": round(updated_agg["avg_precision_at_10"] - baseline_agg["avg_precision_at_10"], 6),
        "known_set_recall_delta": round(updated_agg["known_set_recall"] - baseline_agg["known_set_recall"], 6),
        "keyless_scored_count_delta": updated_agg["keyless_scored_count"] - baseline_agg["keyless_scored_count"],
        "match_explanation_coverage_delta": round(
            updated_agg["match_explanation_coverage"] - baseline_agg["match_explanation_coverage"], 4
        ),
        "dealbreaker_detection_count_delta": (
            updated_agg["dealbreaker_detection_count"] - baseline_agg["dealbreaker_detection_count"]
        ),
        "freshness_badge_count_delta": updated_agg["freshness_badge_count"] - baseline_agg["freshness_badge_count"],
        "source_count_delta": updated_agg["source_count"] - baseline_agg["source_count"],
    }

    def _strip_obs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{k: v for k, v in r.items() if k not in {"observation_cell", "sq_metrics"}} for r in runs]

    updated_dealbreaker_mismatches = [
        mismatch
        for r in updated_runs
        for mismatch in (r.get("dealbreaker_mismatches") or [])
    ]
    updated_dealbreakers_verified = bool(
        updated_runs
        and all(r.get("dealbreakers_verified") for r in updated_runs)
        and not updated_dealbreaker_mismatches
    )

    return {
        "reference_version": ref["version"],
        "dated": ref.get("dated", ""),
        "baseline": {
            "aggregate": baseline_agg,
            "profiles": _strip_obs(baseline_runs),
            "evaluation": baseline_eval,
        },
        "updated": {
            "aggregate": updated_agg,
            "profiles": _strip_obs(updated_runs),
            "evaluation": updated_eval,
            "dealbreaker_mismatches": updated_dealbreaker_mismatches,
            "dealbreakers_verified": updated_dealbreakers_verified,
        },
        "deltas": deltas,
        "comparison": comparison,
        "keyless_comparison": {
            "baseline_profiles": _strip_obs(keyless_baseline_runs),
            "updated_profiles": _strip_obs(keyless_updated_runs),
            "baseline_aggregate": _aggregate_mode_metrics(keyless_baseline_runs),
            "updated_aggregate": _aggregate_mode_metrics(keyless_updated_runs),
        },
    }
