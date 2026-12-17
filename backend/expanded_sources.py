"""Expanded job-discovery sources, reliability primitives, and status metadata.

Implements:
- COV-04: Extended employer ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workday CXS)
- COV-05: JobAps public-sector connector (City of Dayton default)
- COV-06: USAJOBS Search API adapter
- COV-07: Adzuna Search API adapter (snippets never promoted to validated details)
- COV-08: Zero-key public job feeds (Remotive, Arbeitnow, Himalayas, The Muse) + PARTNER_CAPABILITY_MATRIX
- COV-09: SerpAPI & Brave Search API adapters under strict per-run request caps
- COV-10: Incremental cursors and rich per-provider coverage counters
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import contextlib
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

import ats_detail_extractors as extractors
import config
from discovery_sources import Budget, NoRedirect, SourceError, bounded_terms
import employer_registry
from operations import OperationCancelled

MAX_BYTES = 4 * 1024 * 1024
MAX_CACHE_BYTES = 16 * 1024 * 1024
HTTP_TIMEOUT = 15
REFRESH_SECONDS = 6 * 60 * 60
FAILURE_RETRY_SECONDS = 60 * 60
MAX_CURSOR_PAGE = 5
MAX_WORKERS = 4
MAX_GLOBAL_REQUESTS = 90
MAX_RUN_SECONDS = 90
MAX_SERPAPI_REQUESTS = 4
MAX_BRAVE_REQUESTS = 6
MAX_USAJOBS_REQUESTS = 4
MAX_ADZUNA_REQUESTS = 4
MAX_THEMUSE_REQUESTS = 3
MAX_WORKDAY_BOARDS_PER_RUN = 8
MAX_REGISTRY_ATS_BOARDS_PER_RUN = 16
HOSTED_CACHE_DIRECTORY = Path("/var/lib/careertrellis/public-job-feeds")

PUBLIC_FEED_ENDPOINTS: dict[str, str] = {
    "remotive": "https://remotive.com/api/remote-jobs",
    "arbeitnow": "https://www.arbeitnow.com/api/job-board-api",
    "himalayas": "https://himalayas.app/jobs/api?limit=100",
    "themuse": "https://www.themuse.com/api/public/jobs",
}

JOBAPS_TENANTS: tuple[tuple[str, str], ...] = (
    ("Dayton", "https://jobapscloud.com/Dayton/"),
)

EXPANDED_PROVIDER_ORDER: tuple[str, ...] = (
    "remotive",
    "arbeitnow",
    "himalayas",
    "themuse",
    "workday",
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "jobaps",
    "usajobs",
    "adzuna",
    "serpapi",
    "brave",
)

# COV-08: Explicit capability assessment for major partner job portals.
# Employer-publishing / partner-apply APIs do NOT establish outbound candidate search access.
PARTNER_CAPABILITY_MATRIX: dict[str, dict[str, Any]] = {
    "linkedin": {
        "id": "linkedin",
        "label": "LinkedIn",
        "outbound_search_supported": False,
        "employer_publishing_api_grants_search": False,
        "manual_url_import_supported": True,
        "access_model": "employer_publishing_and_authenticated_member_only",
        "reason": (
            "LinkedIn Job Posting / Partner APIs only support employer publishing and ATS sync; "
            "they do not provide unauthenticated outbound candidate job search. Manual URL import "
            "uses Schema.org/OpenGraph extraction when the user pastes a specific posting link."
        ),
    },
    "indeed": {
        "id": "indeed",
        "label": "Indeed",
        "outbound_search_supported": False,
        "employer_publishing_api_grants_search": False,
        "manual_url_import_supported": True,
        "access_model": "partner_publisher_approval_required",
        "reason": (
            "Indeed retired its legacy open Publisher Search API; Employer Job Sync / Apply APIs "
            "serve employers publishing jobs and do not grant general outbound job search access. "
            "Manual URL import extracts available metadata from user-supplied links."
        ),
    },
    "handshake": {
        "id": "handshake",
        "label": "Handshake",
        "outbound_search_supported": False,
        "employer_publishing_api_grants_search": False,
        "manual_url_import_supported": True,
        "access_model": "institution_and_employer_authenticated",
        "reason": (
            "Handshake exposes campus-authenticated portals and employer posting integrations rather "
            "than a public outbound search API. Manual URL import supports user-supplied links."
        ),
    },
    "ihire": {
        "id": "ihire",
        "label": "iHire",
        "outbound_search_supported": False,
        "employer_publishing_api_grants_search": False,
        "manual_url_import_supported": True,
        "access_model": "commercial_feed_agreement_required",
        "reason": (
            "iHire requires commercial partner agreements and does not offer an open public search API. "
            "Manual URL import supports user-supplied posting URLs."
        ),
    },
}


def canonicalize_expanded_url(url: str) -> str:
    """Canonicalize an expanded-source posting URL while preserving identity query params."""
    if not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw or len(raw) > 2048 or re.search(r"[\s\\\x00-\x1f]", raw):
        return ""
    ok, _ = extractors.is_public_http_url(raw, require_https=True)
    if not ok:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
        host = (parsed.hostname or "").lower()
        if host == "jobapscloud.com" or host.endswith(".jobapscloud.com"):
            return extractors.canonicalize_jobaps_url(raw) or ""
        retained = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_")
            and k.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "referrer", "source"}
        ]
        query = urllib.parse.urlencode(sorted(retained))
        path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(("https", host, path, query, ""))
    except ValueError:
        return ""


def make_candidate(
    *,
    title: str,
    url: str,
    source: str,
    company: str = "",
    snippet: str = "",
    verify_query: bool = True,
    posted_at: str = "",
    expires_at: str = "",
    requisition_id: str = "",
    location: str = "",
    work_arrangement: str = "",
    employment_type: str = "",
    compensation: str = "",
    inline_details: dict[str, Any] | None = None,
    needs_detail_inspection: bool | None = None,
) -> dict[str, Any] | None:
    """Build a bounded CandidateItem matching SPEC.md §3.1."""
    canonical = canonicalize_expanded_url(url)
    clean_title = " ".join(str(title or "").split())[:180]
    if not canonical or not clean_title:
        return None
    clean_company = " ".join(str(company or "").split())[:180]
    clean_snippet = " ".join(str(snippet or "").split())[:240]
    clean_location = " ".join(str(location or "").split())[:240]
    clean_comp = " ".join(str(compensation or "").split())[:160]
    clean_arr = work_arrangement if work_arrangement in {"remote", "hybrid", "on_site"} else ""
    clean_emp = employment_type if employment_type in {"full_time", "part_time", "contract", "temporary", "internship"} else ""
    inspect_needed = (inline_details is None) if needs_detail_inspection is None else bool(needs_detail_inspection)

    item: dict[str, Any] = {
        "title": clean_title,
        "url": canonical,
        "company": clean_company,
        "snippet": clean_snippet,
        "source": str(source or "unknown").strip().lower(),
        "verify_query": bool(verify_query),
        "posted_at": str(posted_at or "").strip()[:64],
        "expires_at": str(expires_at or "").strip()[:64],
        "requisition_id": str(requisition_id or "").strip()[:80],
        "feed_metadata": {
            "url": canonical,
            "location": clean_location,
            "work_arrangement": clean_arr,
            "employment_type": clean_emp,
            "compensation": clean_comp,
        },
        "inline_details": inline_details,
        "needs_detail_inspection": inspect_needed,
    }
    return item


# ---------------------------------------------------------------------------
# Thread-safe Budget, Rate Limiter, Circuit Breaker & Incremental Cursors
# ---------------------------------------------------------------------------

class ThreadSafeBudget:
    """Thread-safe wall-clock and request budget shared across worker threads."""

    def __init__(
        self,
        check_cancelled: Callable[[], None] | None = None,
        *,
        max_requests: int = MAX_GLOBAL_REQUESTS,
        max_seconds: float = MAX_RUN_SECONDS,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.check_cancelled = check_cancelled or (lambda: None)
        self.max_requests = max_requests
        self.max_seconds = max_seconds
        self.deadline = time.monotonic() + max_seconds
        self.requests = 0
        self.provider_requests: dict[str, int] = {}
        self.cancel_event = cancel_event or threading.Event()
        self._lock = threading.Lock()

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelled("Search stopped.")
        # Only call external checkpoint on main thread unless safe callable passed
        if threading.current_thread() is threading.main_thread():
            self.check_cancelled()

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def take(self, provider: str = "", *, provider_cap: int | None = None) -> float:
        self._check_cancel()
        with self._lock:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or self.requests >= self.max_requests:
                raise SourceError("request_limit")
            if provider and provider_cap is not None:
                used = self.provider_requests.get(provider, 0)
                if used >= provider_cap:
                    raise SourceError("request_limit")
                self.provider_requests[provider] = used + 1
            self.requests += 1
            return min(float(HTTP_TIMEOUT), remaining)


class ProviderCircuitBreaker:
    """Per-run and cross-run cooldown breaker preventing slow/broken sources from stalling runs."""

    def __init__(self, *, max_transient_errors: int = 2, cooldown_seconds: float = 300.0) -> None:
        self.max_transient_errors = max_transient_errors
        self.cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def is_open(self, provider: str) -> bool:
        now = time.monotonic()
        with self._lock:
            until = self._open_until.get(provider, 0.0)
            if until > now:
                return True
            if until and until <= now:
                self._open_until.pop(provider, None)
                self._failures.pop(provider, None)
            return False

    def record_success(self, provider: str) -> None:
        with self._lock:
            self._failures.pop(provider, None)
            self._open_until.pop(provider, None)

    def record_failure(self, provider: str, code: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if code in {"authentication", "rate_limit"}:
                self._failures[provider] = self.max_transient_errors
                self._open_until[provider] = now + self.cooldown_seconds
                return True
            count = self._failures.get(provider, 0) + 1
            self._failures[provider] = count
            if count >= self.max_transient_errors:
                self._open_until[provider] = now + self.cooldown_seconds
                return True
            return False

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until.clear()


_GLOBAL_CIRCUIT_BREAKER = ProviderCircuitBreaker()


def clear_circuit_breakers() -> None:
    _GLOBAL_CIRCUIT_BREAKER.clear()


class HostRateLimiter:
    """Thread-safe per-host min-interval spacing and bounded Retry-After enforcement."""

    def __init__(self, min_interval: float = 0.15, max_retry_after: float = 5.0) -> None:
        self.min_interval = min_interval
        self.max_retry_after = max_retry_after
        self._lock = threading.Lock()
        self._next_allowed: dict[str, float] = {}

    def wait_slot(self, host: str, cancel_event: threading.Event, deadline: float) -> None:
        while True:
            if cancel_event.is_set():
                raise OperationCancelled("Search stopped.")
            now = time.monotonic()
            if now >= deadline:
                raise SourceError("request_limit")
            with self._lock:
                target = self._next_allowed.get(host, 0.0)
                if now >= target:
                    self._next_allowed[host] = now + self.min_interval
                    return
                delay = target - now
            if now + delay >= deadline:
                raise SourceError("request_limit")
            cancel_event.wait(min(0.25, delay))

    def apply_retry_after(self, host: str, retry_after_header: str | None) -> float:
        if not retry_after_header:
            return 0.0
        try:
            seconds = float(str(retry_after_header).strip())
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(seconds) or seconds <= 0:
            return 0.0
        if seconds > self.max_retry_after:
            raise SourceError("rate_limit")
        with self._lock:
            self._next_allowed[host] = max(self._next_allowed.get(host, 0.0), time.monotonic() + seconds)
        return seconds


_GLOBAL_RATE_LIMITER = HostRateLimiter()


def _resolve_cursor_page(cursor_store: Any, provider_key: str) -> int:
    if cursor_store is None:
        return 0
    raw = None
    if hasattr(cursor_store, "get_cursor"):
        raw = cursor_store.get_cursor(provider_key)
    elif isinstance(cursor_store, dict):
        raw = cursor_store.get(provider_key)
    if isinstance(raw, dict):
        page = raw.get("last_cursor_page", 0)
    elif isinstance(raw, int) and not isinstance(raw, bool):
        page = raw
    else:
        page = 0
    return max(0, min(MAX_CURSOR_PAGE, int(page)))


def _advance_cursor_page(
    cursor_store: Any,
    provider_key: str,
    current_page: int,
    *,
    has_more: bool,
    last_seen: str = "",
) -> int:
    next_page = (current_page + 1) if (has_more and current_page < MAX_CURSOR_PAGE) else 0
    if cursor_store is None:
        return next_page
    if hasattr(cursor_store, "set_cursor"):
        cursor_store.set_cursor(provider_key, next_page, last_seen)
    elif isinstance(cursor_store, dict):
        cursor_store[provider_key] = {
            "last_cursor_page": next_page,
            "last_seen_published_at": last_seen,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    return next_page


# ---------------------------------------------------------------------------
# Hardened HTTP Transport (NoRedirect / SafeRedirectHandler + max 1 transient retry)
# ---------------------------------------------------------------------------

def _http_request(
    url: str,
    budget: ThreadSafeBudget,
    *,
    provider: str = "",
    provider_cap: int | None = None,
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    follow_redirects: bool = False,
    max_bytes: int = MAX_BYTES,
    rate_limiter: HostRateLimiter | None = None,
) -> tuple[bytes, str]:
    ok, _ = extractors.is_public_http_url(url, require_https=True)
    if not ok:
        raise SourceError("invalid_endpoint")
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    limiter = rate_limiter or _GLOBAL_RATE_LIMITER
    req_headers = {"User-Agent": "CareerTrellis/1.0", "Accept": "application/json", **(headers or {})}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    handler = extractors.SafeRedirectHandler(max_hops=extractors.MAX_REDIRECT_HOPS) if follow_redirects else NoRedirect()

    for attempt in range(2):
        timeout = budget.take(provider, provider_cap=provider_cap)
        limiter.wait_slot(host, budget.cancel_event, budget.deadline)
        req = urllib.request.Request(url, data=data, headers=req_headers)
        try:
            with urllib.request.build_opener(handler).open(req, timeout=timeout) as response:
                final_url = getattr(response, "geturl", lambda: url)() or url
                chunks: list[bytes] = []
                size = 0
                while size <= max_bytes:
                    if budget.cancel_event.is_set():
                        raise OperationCancelled("Search stopped.")
                    if time.monotonic() >= budget.deadline:
                        raise SourceError("request_limit")
                    chunk = getattr(response, "read1", response.read)(min(65536, max_bytes + 1 - size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                if size > max_bytes:
                    raise SourceError("oversized_response")
                return b"".join(chunks), final_url
        except (OperationCancelled, SourceError):
            raise
        except extractors.SafeRedirectError:
            raise SourceError("redirect") from None
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                retry_hdr = exc.headers.get("Retry-After") if exc.headers else None
                limiter.apply_retry_after(host, retry_hdr)
                raise SourceError("rate_limit") from None
            if exc.code in {401, 403}:
                raise SourceError("authentication") from None
            if exc.code in {502, 503, 504} and attempt == 0 and budget.remaining() > 15.0 and not budget.cancel_event.is_set():
                continue
            raise SourceError("http_5xx" if 500 <= exc.code <= 599 else "http_error") from None
        except TimeoutError:
            if attempt == 0 and budget.remaining() > 15.0 and not budget.cancel_event.is_set():
                continue
            raise SourceError("network") from None
        except (OSError, urllib.error.URLError) as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError) and attempt == 0 and budget.remaining() > 15.0 and not budget.cancel_event.is_set():
                continue
            raise SourceError("network") from None
    raise SourceError("network")


# ---------------------------------------------------------------------------
# Atomic Public Feed Snapshot Cache (Remotive, Arbeitnow, Himalayas, The Muse)
# ---------------------------------------------------------------------------

def _cache_directory() -> Path:
    hosted = config.get_runtime_environment() != "local"
    directory = HOSTED_CACHE_DIRECTORY if hosted else Path(config.DATA_DIR) / "public-job-feeds"
    if directory.is_symlink():
        raise SourceError("cache_unavailable")
    if hosted:
        if not directory.is_dir():
            raise SourceError("cache_unavailable")
    else:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


@contextlib.contextmanager
def _cache_lock(directory: Path, cache_key: str):
    path = directory / f"{cache_key}.lock"
    if path.is_symlink():
        raise SourceError("cache_unavailable")
    stream = open(path, "a+b")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt
            if stream.tell() == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        acquired = True
        yield
    except OSError:
        raise SourceError("cache_unavailable") from None
    finally:
        if acquired:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
        stream.close()


def _read_cache_record(path: Path, provider: str, now: float) -> dict[str, Any] | None:
    if path.is_symlink():
        raise SourceError("cache_unavailable")
    if not path.exists():
        return None
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_CACHE_BYTES + 1)
        if len(raw) > MAX_CACHE_BYTES:
            raise ValueError()
        record = json.loads(raw)
        stamp = record["attempted_at"]
        succeeded = record["succeeded_at"]
        if (
            record.get("version") != 1
            or record.get("provider") != provider
            or isinstance(stamp, bool)
            or not isinstance(stamp, (int, float))
            or not math.isfinite(stamp)
            or stamp < 0
            or stamp > now
            or (succeeded is not None and (succeeded != stamp or not isinstance(record["payload"], str)))
            or (succeeded is None and record["payload"] is not None)
        ):
            raise ValueError()
        return record
    except (OSError, ValueError, KeyError, TypeError):
        raise SourceError("cache_unavailable") from None


def _write_cache_record(path: Path, record: dict[str, Any]) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            json.dump(record, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt" and path.parent == HOSTED_CACHE_DIRECTORY:
            os.chmod(temporary, 0o640)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _cached_public_feed(
    provider: str,
    cache_key: str,
    url: str,
    budget: ThreadSafeBudget,
    parser_fn: Callable[[str], list[dict[str, Any]]],
    *,
    headers: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Return (parsed_rows, from_cache) using atomic snapshot cache."""
    if budget.cancel_event.is_set():
        raise OperationCancelled("Search stopped.")
    try:
        directory = _cache_directory()
        with _cache_lock(directory, cache_key):
            now = time.time()
            path = directory / f"{cache_key}.json"
            record = _read_cache_record(path, cache_key, now)
            if record and now - record["attempted_at"] < (REFRESH_SECONDS if record["succeeded_at"] is not None else FAILURE_RETRY_SECONDS):
                if record["succeeded_at"] is None:
                    raise SourceError("refresh_cooldown")
                return parser_fn(record["payload"]), True

            record = {
                "version": 1,
                "provider": cache_key,
                "attempted_at": now,
                "succeeded_at": None,
                "payload": None,
            }
            _write_cache_record(path, record)
            raw_bytes, _ = _http_request(url, budget, provider=provider, headers=headers)
            try:
                payload = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise SourceError("invalid_response") from None
            rows = parser_fn(payload)
            record.update(succeeded_at=now, payload=payload)
            _write_cache_record(path, record)
            return rows, False
    except OSError:
        raise SourceError("cache_unavailable") from None


# ---------------------------------------------------------------------------
# Zero-Key Public Feed Parsers (Remotive, Arbeitnow, Himalayas, The Muse)
# ---------------------------------------------------------------------------

def _normalize_emp_type(raw: object) -> str:
    val = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "full_time": "full_time",
        "fulltime": "full_time",
        "part_time": "part_time",
        "parttime": "part_time",
        "contract": "contract",
        "contractor": "contract",
        "freelance": "contract",
        "temporary": "temporary",
        "intern": "internship",
        "internship": "internship",
    }
    return mapping.get(val, "")


def parse_remotive_payload(payload: str) -> list[dict[str, Any]]:
    try:
        doc = json.loads(payload)
        jobs = doc.get("jobs") if isinstance(doc, dict) else None
        if not isinstance(jobs, list):
            raise ValueError()
    except (ValueError, TypeError):
        raise SourceError("invalid_response") from None

    rows: list[dict[str, Any]] = []
    for item in jobs[:1500]:
        if not isinstance(item, dict):
            continue
        title = extractors.compact_text(item.get("title"), 180)
        url = canonicalize_expanded_url(str(item.get("url") or ""))
        company = extractors.compact_text(item.get("company_name"), 180)
        description = extractors.plain_text(item.get("description"))[:extractors.MAX_JOB_DESCRIPTION_CHARS]
        if not title or not url or not company or len(description) < 80:
            continue
        location = extractors.compact_text(item.get("candidate_required_location"), 240) or "Remote"
        comp = extractors.compact_text(item.get("salary"), 160)
        emp_type = _normalize_emp_type(item.get("job_type"))
        posted_at = extractors.compact_text(item.get("publication_date"), 64)
        req_id = str(item.get("id") or "")
        inline = {
            "title": title,
            "company": company,
            "description": description,
            "url": url,
            "location": location,
            "work_arrangement": "remote",
            "employment_type": emp_type,
            "compensation": comp,
            "posted_at": posted_at,
            "requisition_id": req_id,
            "source": "remotive",
        }
        cand = make_candidate(
            title=title,
            url=url,
            source="remotive",
            company=company,
            snippet=f"{company} | {location}",
            posted_at=posted_at,
            requisition_id=req_id,
            location=location,
            work_arrangement="remote",
            employment_type=emp_type,
            compensation=comp,
            inline_details=inline,
            needs_detail_inspection=False,
        )
        if cand:
            rows.append(cand)
    return rows


def parse_arbeitnow_payload(payload: str) -> list[dict[str, Any]]:
    try:
        doc = json.loads(payload)
        jobs = doc.get("data") if isinstance(doc, dict) else None
        if not isinstance(jobs, list):
            raise ValueError()
    except (ValueError, TypeError):
        raise SourceError("invalid_response") from None

    rows: list[dict[str, Any]] = []
    for item in jobs[:1500]:
        if not isinstance(item, dict):
            continue
        title = extractors.compact_text(item.get("title"), 180)
        url = canonicalize_expanded_url(str(item.get("url") or ""))
        company = extractors.compact_text(item.get("company_name"), 180)
        description = extractors.plain_text(item.get("description"))[:extractors.MAX_JOB_DESCRIPTION_CHARS]
        if not title or not url or not company or len(description) < 80:
            continue
        location = extractors.compact_text(item.get("location"), 240)
        is_remote = item.get("remote") is True
        arrangement = "remote" if is_remote else ""
        if is_remote and not location:
            location = "Remote"
        job_types = item.get("job_types")
        emp_type = _normalize_emp_type(job_types[0] if isinstance(job_types, list) and job_types else "")
        created_val = item.get("created_at")
        posted_at = ""
        if isinstance(created_val, (int, float)) and not isinstance(created_val, bool) and created_val > 0:
            posted_at = datetime.fromtimestamp(created_val, timezone.utc).isoformat()
        elif isinstance(created_val, str):
            posted_at = extractors.compact_text(created_val, 64)
        req_id = extractors.compact_text(item.get("slug"), 80)
        inline = {
            "title": title,
            "company": company,
            "description": description,
            "url": url,
            "location": location,
            "work_arrangement": arrangement,
            "employment_type": emp_type,
            "compensation": "",
            "posted_at": posted_at,
            "requisition_id": req_id,
            "source": "arbeitnow",
        }
        cand = make_candidate(
            title=title,
            url=url,
            source="arbeitnow",
            company=company,
            snippet=f"{company} | {location}",
            posted_at=posted_at,
            requisition_id=req_id,
            location=location,
            work_arrangement=arrangement,
            employment_type=emp_type,
            inline_details=inline,
            needs_detail_inspection=False,
        )
        if cand:
            rows.append(cand)
    return rows


def parse_himalayas_payload(payload: str) -> list[dict[str, Any]]:
    try:
        doc = json.loads(payload)
        jobs = doc.get("jobs") if isinstance(doc, dict) else None
        if not isinstance(jobs, list):
            raise ValueError()
    except (ValueError, TypeError):
        raise SourceError("invalid_response") from None

    rows: list[dict[str, Any]] = []
    for item in jobs[:1500]:
        if not isinstance(item, dict):
            continue
        title = extractors.compact_text(item.get("title"), 180)
        url = canonicalize_expanded_url(str(item.get("guid") or item.get("applicationLink") or ""))
        company = extractors.compact_text(item.get("companyName"), 180)
        description = extractors.plain_text(item.get("description") or item.get("excerpt"))[:extractors.MAX_JOB_DESCRIPTION_CHARS]
        if not title or not url or not company or len(description) < 80:
            continue
        locs = item.get("locationRestrictions")
        if isinstance(locs, list) and locs:
            location = "; ".join(extractors.compact_text(loc, 80) for loc in locs[:8] if extractors.compact_text(loc, 80))
        else:
            location = "Remote"
        min_sal = item.get("minSalary")
        max_sal = item.get("maxSalary")
        curr = extractors.compact_text(item.get("currency"), 12) or "USD"
        comp = ""
        if isinstance(min_sal, (int, float)) or isinstance(max_sal, (int, float)):
            lo = f"{int(min_sal):,}" if isinstance(min_sal, (int, float)) and not isinstance(min_sal, bool) and min_sal > 0 else ""
            hi = f"{int(max_sal):,}" if isinstance(max_sal, (int, float)) and not isinstance(max_sal, bool) and max_sal > 0 else ""
            if lo and hi and lo != hi:
                comp = f"{curr} {lo}–{hi}"
            elif lo or hi:
                comp = f"{curr} {lo or hi}"
        emp_type = _normalize_emp_type(item.get("employmentType"))
        pub = item.get("pubDate")
        posted_at = (
            datetime.fromtimestamp(pub, timezone.utc).isoformat()
            if isinstance(pub, (int, float)) and not isinstance(pub, bool) and pub > 0
            else extractors.compact_text(pub, 64)
        )
        exp = item.get("expiryDate")
        expires_at = (
            datetime.fromtimestamp(exp, timezone.utc).isoformat()
            if isinstance(exp, (int, float)) and not isinstance(exp, bool) and exp > 0
            else extractors.compact_text(exp, 64)
        )
        req_id = extractors.compact_text(item.get("id") or item.get("guid"), 80)
        inline = {
            "title": title,
            "company": company,
            "description": description,
            "url": url,
            "location": location,
            "work_arrangement": "remote",
            "employment_type": emp_type,
            "compensation": comp,
            "posted_at": posted_at,
            "expires_at": expires_at,
            "requisition_id": req_id,
            "source": "himalayas",
        }
        cand = make_candidate(
            title=title,
            url=url,
            source="himalayas",
            company=company,
            snippet=f"{company} | {location}",
            posted_at=posted_at,
            expires_at=expires_at,
            requisition_id=req_id,
            location=location,
            work_arrangement="remote",
            employment_type=emp_type,
            compensation=comp,
            inline_details=inline,
            needs_detail_inspection=False,
        )
        if cand:
            rows.append(cand)
    return rows


def parse_themuse_payload(payload: str) -> tuple[list[dict[str, Any]], bool]:
    try:
        doc = json.loads(payload)
        results = doc.get("results") if isinstance(doc, dict) else None
        if not isinstance(results, list):
            raise ValueError()
        page = doc.get("page", 0)
        page_count = doc.get("page_count", 1)
        has_more = isinstance(page, int) and isinstance(page_count, int) and (page + 1) < page_count
    except (ValueError, TypeError):
        raise SourceError("invalid_response") from None

    rows: list[dict[str, Any]] = []
    for item in results[:200]:
        if not isinstance(item, dict):
            continue
        title = extractors.compact_text(item.get("name"), 180)
        refs = item.get("refs") if isinstance(item.get("refs"), dict) else {}
        url = canonicalize_expanded_url(str(refs.get("landing_page") or ""))
        comp_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
        company = extractors.compact_text(comp_obj.get("name"), 180)
        description = extractors.plain_text(item.get("contents"))[:extractors.MAX_JOB_DESCRIPTION_CHARS]
        if not title or not url or not company or len(description) < 80:
            continue
        locs = item.get("locations")
        loc_names = [
            extractors.compact_text(loc.get("name") if isinstance(loc, dict) else loc, 80)
            for loc in (locs if isinstance(locs, list) else [])[:6]
        ]
        location = "; ".join(loc for loc in loc_names if loc)
        arrangement = "remote" if "remote" in location.lower() else ""
        posted_at = extractors.compact_text(item.get("publication_date"), 64)
        req_id = str(item.get("id") or "")
        inline = {
            "title": title,
            "company": company,
            "description": description,
            "url": url,
            "location": location,
            "work_arrangement": arrangement,
            "employment_type": "",
            "compensation": "",
            "posted_at": posted_at,
            "requisition_id": req_id,
            "source": "themuse",
        }
        cand = make_candidate(
            title=title,
            url=url,
            source="themuse",
            company=company,
            snippet=f"{company} | {location}",
            posted_at=posted_at,
            requisition_id=req_id,
            location=location,
            work_arrangement=arrangement,
            inline_details=inline,
            needs_detail_inspection=False,
        )
        if cand:
            rows.append(cand)
    return rows, has_more


# ---------------------------------------------------------------------------
# Workday CXS + Extended Employer Registry Collectors (COV-04)
# ---------------------------------------------------------------------------

def parse_workday_cxs_response(
    doc: object,
    board_entry: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(doc, dict) or not isinstance(doc.get("jobPostings"), list):
        raise SourceError("invalid_response")
    total = doc.get("total", 0)
    total = int(total) if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else 0
    host = board_entry["host"]
    site = board_entry["site"]
    label = board_entry.get("label") or board_entry["board"]

    rows: list[dict[str, Any]] = []
    for item in doc["jobPostings"][:100]:
        if not isinstance(item, dict):
            continue
        title = extractors.compact_text(item.get("title"), 180)
        ext_path = str(item.get("externalPath") or "").strip()
        if not title or not ext_path.startswith("/job/") or ".." in ext_path:
            continue
        url = f"https://{host}/en-US/{site}{ext_path}"
        location = extractors.compact_text(item.get("locationsText"), 240)
        arrangement = "remote" if "remote" in location.lower() else ""
        bullets = item.get("bulletFields")
        req_id = ""
        if isinstance(bullets, list):
            for b in bullets:
                b_str = extractors.compact_text(b, 40)
                if b_str and re.fullmatch(r"[A-Za-z0-9_-]{3,32}", b_str) and any(ch.isdigit() for ch in b_str):
                    req_id = b_str
                    break
        if not req_id:
            m_req = re.search(r"_([A-Za-z0-9-]{3,32})$", ext_path)
            req_id = m_req.group(1) if m_req else ""
        posted_at = extractors.compact_text(item.get("postedOn"), 64)
        cand = make_candidate(
            title=title,
            url=url,
            source="workday",
            company=label,
            snippet=f"{label} | {location}",
            posted_at=posted_at,
            requisition_id=req_id,
            location=location,
            work_arrangement=arrangement,
            inline_details=None,
            needs_detail_inspection=True,
        )
        if cand:
            rows.append(cand)
    return rows, total


def _collect_workday_boards(
    boards: list[dict[str, str]],
    keywords: list[str],
    locations: list[str],
    budget: ThreadSafeBudget,
    cursor_store: Any,
    health: dict[str, Any],
    *,
    expand_metro: bool = False,
) -> list[dict[str, Any]]:
    from candidate_filters import location_matches, needs_location_details, role_matches

    candidates: list[dict[str, Any]] = []
    query_text = keywords[0] if keywords else ""
    for entry in boards[:MAX_WORKDAY_BOARDS_PER_RUN]:
        if _GLOBAL_CIRCUIT_BREAKER.is_open("workday"):
            break
        health["source_attempts"] = health.get("source_attempts", 0) + 1
        cursor_key = f"workday:{entry['board']}:{entry['site']}"
        page = _resolve_cursor_page(cursor_store, cursor_key)
        cxs_url = employer_registry.workday_cxs_url(entry)
        payload = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": query_text}
        try:
            raw_bytes, _ = _http_request(
                cxs_url,
                budget,
                provider="workday",
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                payload=payload,
            )
            doc = json.loads(raw_bytes.decode("utf-8"))
            rows, total = parse_workday_cxs_response(doc, entry)
            _GLOBAL_CIRCUIT_BREAKER.record_success("workday")
            health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
            health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(rows)
            if total > 0:
                health["coverage_queries_with_total"] = health.get("coverage_queries_with_total", 0) + 1
                health["coverage_advertised_rows"] = health.get("coverage_advertised_rows", 0) + total
            _advance_cursor_page(cursor_store, cursor_key, page, has_more=(page + 1) * 20 < total)

            matched = 0
            for cand in rows:
                meta_row = {
                    "title": cand["title"],
                    "location": cand["feed_metadata"]["location"],
                    "work_arrangement": cand["feed_metadata"]["work_arrangement"],
                    "remote": cand["feed_metadata"]["work_arrangement"] == "remote",
                }
                if not role_matches(cand["title"], keywords):
                    health["coverage_role_excluded"] = health.get("coverage_role_excluded", 0) + 1
                    continue
                if location_matches(meta_row, locations, expand_metro=expand_metro) or needs_location_details(meta_row, locations, expand_metro=expand_metro):
                    health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                    candidates.append(cand)
                    matched += 1
                else:
                    health["coverage_location_excluded"] = health.get("coverage_location_excluded", 0) + 1
            if matched == 0:
                health["source_empty"] = health.get("source_empty", 0) + 1
        except (SourceError, ValueError, UnicodeDecodeError) as exc:
            code = exc.code if isinstance(exc, SourceError) else "invalid_response"
            _GLOBAL_CIRCUIT_BREAKER.record_failure("workday", code)
            health["source_failures"] = health.get("source_failures", 0) + 1
            health["coverage_failed_boards"] = health.get("coverage_failed_boards", 0) + 1
    return candidates


def _collect_extended_ats_provider(
    provider: str,
    boards: list[dict[str, str]],
    keywords: list[str],
    locations: list[str],
    budget: ThreadSafeBudget,
    health: dict[str, Any],
    *,
    expand_metro: bool = False,
) -> list[dict[str, Any]]:
    from candidate_filters import location_matches, needs_location_details, role_matches

    candidates: list[dict[str, Any]] = []
    for entry in boards[:MAX_REGISTRY_ATS_BOARDS_PER_RUN]:
        if _GLOBAL_CIRCUIT_BREAKER.is_open(provider):
            break
        board = entry["board"]
        label = entry.get("label") or board
        health["source_attempts"] = health.get("source_attempts", 0) + 1
        try:
            if provider == "greenhouse":
                url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(board, safe='')}/jobs"
                raw_bytes, _ = _http_request(url, budget, provider=provider)
                doc = json.loads(raw_bytes.decode("utf-8"))
                raw_rows = doc.get("jobs") if isinstance(doc, dict) and isinstance(doc.get("jobs"), list) else None
                if raw_rows is None:
                    raise SourceError("invalid_response")
                parsed_rows = []
                for r in raw_rows[:1000]:
                    if not isinstance(r, dict):
                        continue
                    loc = (r.get("location") or {}).get("name", "") if isinstance(r.get("location"), dict) else ""
                    cand = make_candidate(
                        title=str(r.get("title") or ""),
                        url=str(r.get("absolute_url") or ""),
                        source="greenhouse",
                        company=label,
                        location=str(loc or ""),
                        posted_at=str(r.get("updated_at") or ""),
                        requisition_id=str(r.get("id") or ""),
                        needs_detail_inspection=True,
                    )
                    if cand:
                        parsed_rows.append(cand)
            elif provider == "lever":
                url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(board, safe='')}?mode=json&limit=40"
                raw_bytes, _ = _http_request(url, budget, provider=provider)
                doc = json.loads(raw_bytes.decode("utf-8"))
                if not isinstance(doc, list):
                    raise SourceError("invalid_response")
                parsed_rows = []
                for r in doc[:100]:
                    if not isinstance(r, dict):
                        continue
                    cats = r.get("categories") if isinstance(r.get("categories"), dict) else {}
                    loc_list = cats.get("allLocations") if isinstance(cats.get("allLocations"), list) else []
                    loc = "; ".join(dict.fromkeys([str(cats.get("location") or ""), *(str(x) for x in loc_list if isinstance(x, str))]))
                    arr = "remote" if r.get("workplaceType") == "remote" else ""
                    cand = make_candidate(
                        title=str(r.get("text") or ""),
                        url=str(r.get("hostedUrl") or ""),
                        source="lever",
                        company=label,
                        location=loc,
                        work_arrangement=arr,
                        requisition_id=str(r.get("id") or ""),
                        needs_detail_inspection=True,
                    )
                    if cand:
                        parsed_rows.append(cand)
            elif provider == "ashby":
                url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(board, safe='')}"
                raw_bytes, _ = _http_request(url, budget, provider=provider)
                doc = json.loads(raw_bytes.decode("utf-8"))
                raw_rows = doc.get("jobs") if isinstance(doc, dict) and isinstance(doc.get("jobs"), list) else None
                if raw_rows is None:
                    raise SourceError("invalid_response")
                parsed_rows = []
                for r in raw_rows[:1000]:
                    if not isinstance(r, dict) or r.get("isListed") is False:
                        continue
                    arr = "remote" if r.get("isRemote") is True else ""
                    cand = make_candidate(
                        title=str(r.get("title") or ""),
                        url=str(r.get("jobUrl") or ""),
                        source="ashby",
                        company=label,
                        location=str(r.get("location") or ""),
                        work_arrangement=arr,
                        posted_at=str(r.get("publishedAt") or ""),
                        requisition_id=str(r.get("id") or ""),
                        needs_detail_inspection=True,
                    )
                    if cand:
                        parsed_rows.append(cand)
            elif provider == "smartrecruiters":
                q = urllib.parse.urlencode({"q": keywords[0], "limit": 50, "offset": 0, "destination": "PUBLIC"})
                url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(board, safe='')}/postings?{q}"
                raw_bytes, _ = _http_request(url, budget, provider=provider)
                doc = json.loads(raw_bytes.decode("utf-8"))
                raw_rows = doc.get("content") if isinstance(doc, dict) and isinstance(doc.get("content"), list) else None
                if raw_rows is None:
                    raise SourceError("invalid_response")
                parsed_rows = []
                for r in raw_rows[:100]:
                    if not isinstance(r, dict):
                        continue
                    pid = str(r.get("id") or "")
                    place = r.get("location") if isinstance(r.get("location"), dict) else {}
                    loc = ", ".join(str(place.get(k) or "") for k in ("city", "region", "country") if place.get(k))
                    arr = "remote" if place.get("remote") is True else "hybrid" if place.get("hybrid") is True else ""
                    posting_url = str(r.get("postingUrl") or f"https://jobs.smartrecruiters.com/{board}/{pid}")
                    cand = make_candidate(
                        title=str(r.get("name") or ""),
                        url=posting_url,
                        source="smartrecruiters",
                        company=label,
                        location=loc,
                        work_arrangement=arr,
                        posted_at=str(r.get("releasedDate") or ""),
                        requisition_id=pid,
                        needs_detail_inspection=True,
                    )
                    if cand:
                        parsed_rows.append(cand)
            else:
                continue

            _GLOBAL_CIRCUIT_BREAKER.record_success(provider)
            health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
            health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(parsed_rows)
            matched = 0
            for cand in parsed_rows:
                meta_row = {
                    "title": cand["title"],
                    "location": cand["feed_metadata"]["location"],
                    "work_arrangement": cand["feed_metadata"]["work_arrangement"],
                    "remote": cand["feed_metadata"]["work_arrangement"] == "remote",
                }
                if not role_matches(cand["title"], keywords):
                    health["coverage_role_excluded"] = health.get("coverage_role_excluded", 0) + 1
                    continue
                if location_matches(meta_row, locations, expand_metro=expand_metro) or needs_location_details(meta_row, locations, expand_metro=expand_metro):
                    health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                    candidates.append(cand)
                    matched += 1
                else:
                    health["coverage_location_excluded"] = health.get("coverage_location_excluded", 0) + 1
            if matched == 0:
                health["source_empty"] = health.get("source_empty", 0) + 1
        except (SourceError, ValueError, UnicodeDecodeError) as exc:
            code = exc.code if isinstance(exc, SourceError) else "invalid_response"
            _GLOBAL_CIRCUIT_BREAKER.record_failure(provider, code)
            health["source_failures"] = health.get("source_failures", 0) + 1
            health["coverage_failed_boards"] = health.get("coverage_failed_boards", 0) + 1
    return candidates


# ---------------------------------------------------------------------------
# COV-05: JobApsConnector
# ---------------------------------------------------------------------------

class JobApsConnector:
    """Public-sector JobAps connector defaulting to City of Dayton."""

    def __init__(self, tenants: tuple[tuple[str, str], ...] = JOBAPS_TENANTS) -> None:
        self.tenants = tenants

    def collect(
        self,
        keywords: list[str],
        locations: list[str],
        budget: ThreadSafeBudget,
        health: dict[str, Any],
        *,
        expand_metro: bool = False,
    ) -> list[dict[str, Any]]:
        from candidate_filters import location_matches, role_matches

        if _GLOBAL_CIRCUIT_BREAKER.is_open("jobaps"):
            return []
        candidates: list[dict[str, Any]] = []
        for tenant_name, base_url in self.tenants:
            health["source_attempts"] = health.get("source_attempts", 0) + 1
            company = f"City of {tenant_name}" if tenant_name.lower() == "dayton" else tenant_name
            default_loc = "Dayton, OH" if tenant_name.lower() == "dayton" else ""
            try:
                raw_bytes, final_url = _http_request(
                    base_url,
                    budget,
                    provider="jobaps",
                    headers={"Accept": "text/html,application/xhtml+xml"},
                    follow_redirects=True,
                )
                html_text = raw_bytes.decode("utf-8", errors="replace")
                rows = extractors.parse_jobaps_listing(html_text, final_url or base_url)
                _GLOBAL_CIRCUIT_BREAKER.record_success("jobaps")
                health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
                health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(rows)

                matched = 0
                for row in rows:
                    loc = row.get("location") or default_loc
                    meta_row = {"title": row["title"], "location": loc, "work_arrangement": "", "remote": False}
                    if not role_matches(row["title"], keywords):
                        health["coverage_role_excluded"] = health.get("coverage_role_excluded", 0) + 1
                        continue
                    if loc and not location_matches(meta_row, locations, expand_metro=expand_metro):
                        health["coverage_location_excluded"] = health.get("coverage_location_excluded", 0) + 1
                        continue
                    cand = make_candidate(
                        title=row["title"],
                        url=row["url"],
                        source="jobaps",
                        company=company,
                        snippet=f"{company} | {loc}" if loc else company,
                        expires_at=row.get("closing_date", ""),
                        requisition_id=row.get("requisition_id", ""),
                        location=loc,
                        compensation=row.get("compensation", ""),
                        inline_details=None,
                        needs_detail_inspection=True,
                    )
                    if cand:
                        health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                        candidates.append(cand)
                        matched += 1
                if matched == 0:
                    health["source_empty"] = health.get("source_empty", 0) + 1
            except (SourceError, ValueError) as exc:
                code = exc.code if isinstance(exc, SourceError) else "invalid_response"
                _GLOBAL_CIRCUIT_BREAKER.record_failure("jobaps", code)
                health["source_failures"] = health.get("source_failures", 0) + 1
        return candidates


# ---------------------------------------------------------------------------
# COV-06: USAJOBSAdapter
# ---------------------------------------------------------------------------

class USAJOBSAdapter:
    """Official USAJOBS Search API client (gracefully skipped when unconfigured)."""

    ENDPOINT = "https://data.usajobs.gov/api/search"

    def collect(
        self,
        keywords: list[str],
        locations: list[str],
        budget: ThreadSafeBudget,
        health: dict[str, Any],
        *,
        api_key: str = "",
        user_agent: str = "",
        cursor_store: Any = None,
        expand_metro: bool = False,
    ) -> list[dict[str, Any]]:
        from candidate_filters import location_matches, role_matches

        if not api_key or not user_agent:
            health["status"] = "not_configured"
            return []
        if _GLOBAL_CIRCUIT_BREAKER.is_open("usajobs"):
            return []

        candidates: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        places = [loc for loc in locations if loc] or [""]
        page_idx = _resolve_cursor_page(cursor_store, "usajobs")

        for kw in keywords[:2]:
            for place in places[:2]:
                if _GLOBAL_CIRCUIT_BREAKER.is_open("usajobs"):
                    break
                params: dict[str, str] = {
                    "Keyword": kw,
                    "ResultsPerPage": "25",
                    "Page": str(page_idx + 1),
                }
                if place.casefold() == "remote":
                    params["RemoteIndicator"] = "True"
                elif place:
                    cleaned_place = re.sub(r"\bremote\b", "", place, flags=re.I).strip(" ,;-")
                    if cleaned_place:
                        params["LocationName"] = cleaned_place
                    if "remote" in place.casefold():
                        params["RemoteIndicator"] = "True"

                url = f"{self.ENDPOINT}?{urllib.parse.urlencode(params)}"
                health["source_attempts"] = health.get("source_attempts", 0) + 1
                try:
                    raw_bytes, _ = _http_request(
                        url,
                        budget,
                        provider="usajobs",
                        provider_cap=MAX_USAJOBS_REQUESTS,
                        headers={
                            "Accept": "application/json",
                            "Authorization-Key": api_key,
                            "User-Agent": user_agent,
                        },
                    )
                    doc = json.loads(raw_bytes.decode("utf-8"))
                    search_res = doc.get("SearchResult") if isinstance(doc, dict) else None
                    if not isinstance(search_res, dict) or not isinstance(search_res.get("SearchResultItems"), list):
                        raise SourceError("invalid_response")
                    _GLOBAL_CIRCUIT_BREAKER.record_success("usajobs")

                    items = search_res["SearchResultItems"]
                    total_count = int(search_res.get("SearchResultCountAll") or len(items))
                    health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
                    health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(items)
                    if total_count >= 0:
                        health["coverage_queries_with_total"] = health.get("coverage_queries_with_total", 0) + 1
                        health["coverage_advertised_rows"] = health.get("coverage_advertised_rows", 0) + total_count
                    _advance_cursor_page(cursor_store, "usajobs", page_idx, has_more=(page_idx + 1) * 25 < total_count)

                    for item in items:
                        details = extractors.parse_usajobs_search_item(item)
                        if not details.get("title") or not details.get("url"):
                            continue
                        if not role_matches(details["title"], keywords):
                            health["coverage_role_excluded"] = health.get("coverage_role_excluded", 0) + 1
                            continue
                        meta_row = {
                            "title": details["title"],
                            "location": details.get("location", ""),
                            "work_arrangement": details.get("work_arrangement", ""),
                            "remote": bool(details.get("remote_indicator")),
                        }
                        if locations and any(locations) and not location_matches(meta_row, locations, expand_metro=expand_metro):
                            health["coverage_location_excluded"] = health.get("coverage_location_excluded", 0) + 1
                            continue
                        has_full = extractors.is_useful_job_details(details)
                        cand = make_candidate(
                            title=details["title"],
                            url=details["url"],
                            source="usajobs",
                            company=details.get("company", ""),
                            snippet=f"{details.get('company', '')} | {details.get('location', '')}",
                            posted_at=details.get("posted_at", ""),
                            expires_at=details.get("expires_at", ""),
                            requisition_id=details.get("requisition_id", ""),
                            location=details.get("location", ""),
                            work_arrangement=details.get("work_arrangement", ""),
                            employment_type=details.get("employment_type", ""),
                            compensation=details.get("compensation", ""),
                            inline_details=details if has_full else None,
                            needs_detail_inspection=not has_full,
                        )
                        if cand and cand["url"] not in seen_urls:
                            seen_urls.add(cand["url"])
                            health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                            candidates.append(cand)
                except (SourceError, ValueError, UnicodeDecodeError) as exc:
                    code = exc.code if isinstance(exc, SourceError) else "invalid_response"
                    _GLOBAL_CIRCUIT_BREAKER.record_failure("usajobs", code)
                    health["source_failures"] = health.get("source_failures", 0) + 1
        if not candidates and not health.get("source_failures"):
            health["source_empty"] = health.get("source_empty", 0) + 1
        return candidates


# ---------------------------------------------------------------------------
# COV-07: AdzunaAdapter
# ---------------------------------------------------------------------------

class AdzunaAdapter:
    """Adzuna API adapter; strictly requires canonical detail inspection (never snippet-only)."""

    def collect(
        self,
        keywords: list[str],
        locations: list[str],
        budget: ThreadSafeBudget,
        health: dict[str, Any],
        *,
        app_id: str = "",
        app_key: str = "",
        country: str = "us",
        cursor_store: Any = None,
        resolve_redirects: bool = False,
        expand_metro: bool = False,
    ) -> list[dict[str, Any]]:
        from candidate_filters import location_matches, role_matches

        if not app_id or not app_key:
            health["status"] = "not_configured"
            return []
        if _GLOBAL_CIRCUIT_BREAKER.is_open("adzuna"):
            return []

        safe_country = country if (isinstance(country, str) and len(country) == 2 and country.isalpha()) else "us"
        candidates: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        places = [loc for loc in locations if loc] or [""]
        page_idx = _resolve_cursor_page(cursor_store, "adzuna")

        for kw in keywords[:2]:
            for place in places[:2]:
                if _GLOBAL_CIRCUIT_BREAKER.is_open("adzuna"):
                    break
                params = {
                    "app_id": app_id,
                    "app_key": app_key,
                    "what": kw,
                    "results_per_page": "25",
                }
                if place and place.casefold() != "remote":
                    cleaned_place = re.sub(r"\bremote\b", "", place, flags=re.I).strip(" ,;-")
                    if cleaned_place:
                        params["where"] = cleaned_place
                url = f"https://api.adzuna.com/v1/api/jobs/{safe_country}/search/{page_idx + 1}?{urllib.parse.urlencode(params)}"
                health["source_attempts"] = health.get("source_attempts", 0) + 1
                try:
                    raw_bytes, _ = _http_request(
                        url,
                        budget,
                        provider="adzuna",
                        provider_cap=MAX_ADZUNA_REQUESTS,
                    )
                    doc = json.loads(raw_bytes.decode("utf-8"))
                    results = doc.get("results") if isinstance(doc, dict) and isinstance(doc.get("results"), list) else None
                    if results is None:
                        raise SourceError("invalid_response")
                    _GLOBAL_CIRCUIT_BREAKER.record_success("adzuna")

                    total_count = int(doc.get("count") or len(results))
                    health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
                    health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(results)
                    if total_count >= 0:
                        health["coverage_queries_with_total"] = health.get("coverage_queries_with_total", 0) + 1
                        health["coverage_advertised_rows"] = health.get("coverage_advertised_rows", 0) + total_count
                    _advance_cursor_page(cursor_store, "adzuna", page_idx, has_more=(page_idx + 1) * 25 < total_count)

                    for item in results:
                        if not isinstance(item, dict):
                            continue
                        title = extractors.compact_text(item.get("title"), 180)
                        target_url = str(item.get("redirect_url") or "")
                        if resolve_redirects and target_url:
                            try:
                                _, final_url = _http_request(
                                    target_url,
                                    budget,
                                    provider="adzuna",
                                    follow_redirects=True,
                                    max_bytes=64 * 1024,
                                )
                                target_url = final_url or target_url
                            except SourceError:
                                pass
                        if not title or not target_url:
                            continue
                        if not role_matches(title, keywords):
                            health["coverage_role_excluded"] = health.get("coverage_role_excluded", 0) + 1
                            continue
                        comp_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
                        company = extractors.compact_text(comp_obj.get("display_name"), 180)
                        loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
                        loc_display = extractors.compact_text(loc_obj.get("display_name"), 240)
                        snippet = extractors.compact_text(item.get("description"), 240)
                        arr = "remote" if "remote" in f"{title} {loc_display}".lower() else ""
                        meta_row = {"title": title, "location": loc_display, "work_arrangement": arr, "remote": arr == "remote"}
                        if locations and any(locations) and not location_matches(meta_row, locations, expand_metro=expand_metro):
                            health["coverage_location_excluded"] = health.get("coverage_location_excluded", 0) + 1
                            continue

                        smin = item.get("salary_min")
                        smax = item.get("salary_max")
                        comp = ""
                        if isinstance(smin, (int, float)) or isinstance(smax, (int, float)):
                            lo = f"${int(smin):,}" if isinstance(smin, (int, float)) and not isinstance(smin, bool) and smin > 0 else ""
                            hi = f"${int(smax):,}" if isinstance(smax, (int, float)) and not isinstance(smax, bool) and smax > 0 else ""
                            comp = f"{lo}–{hi}" if lo and hi and lo != hi else (lo or hi)
                        emp_type = _normalize_emp_type(item.get("contract_time") or item.get("contract_type"))

                        # COV-07 invariant: NEVER populate inline_details from Adzuna snippets;
                        # always enforce canonical URL detail inspection.
                        cand = make_candidate(
                            title=title,
                            url=target_url,
                            source="adzuna",
                            company=company,
                            snippet=snippet,
                            posted_at=extractors.compact_text(item.get("created"), 64),
                            requisition_id=str(item.get("id") or ""),
                            location=loc_display,
                            work_arrangement=arr,
                            employment_type=emp_type,
                            compensation=comp,
                            inline_details=None,
                            needs_detail_inspection=True,
                        )
                        if cand and cand["url"] not in seen_urls:
                            seen_urls.add(cand["url"])
                            health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                            candidates.append(cand)
                except (SourceError, ValueError, UnicodeDecodeError) as exc:
                    code = exc.code if isinstance(exc, SourceError) else "invalid_response"
                    _GLOBAL_CIRCUIT_BREAKER.record_failure("adzuna", code)
                    health["source_failures"] = health.get("source_failures", 0) + 1
        if not candidates and not health.get("source_failures"):
            health["source_empty"] = health.get("source_empty", 0) + 1
        return candidates


# ---------------------------------------------------------------------------
# COV-09: SerpAPIAdapter & BraveSearchAdapter
# ---------------------------------------------------------------------------

class SerpAPIAdapter:
    """SerpAPI Google Jobs + ATS site search adapter under strict per-run request cap."""

    ENDPOINT = "https://serpapi.com/search.json"

    def collect(
        self,
        keywords: list[str],
        locations: list[str],
        budget: ThreadSafeBudget,
        health: dict[str, Any],
        *,
        api_key: str = "",
    ) -> list[dict[str, Any]]:
        from candidate_filters import role_matches

        if not api_key:
            health["status"] = "not_configured"
            return []
        if _GLOBAL_CIRCUIT_BREAKER.is_open("serpapi"):
            return []

        candidates: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        places = [loc for loc in locations if loc] or [""]
        for kw in keywords[:2]:
            for place in places[:2]:
                if _GLOBAL_CIRCUIT_BREAKER.is_open("serpapi"):
                    break
                params = {
                    "engine": "google_jobs",
                    "q": f"{kw} {place}".strip(),
                    "api_key": api_key,
                }
                url = f"{self.ENDPOINT}?{urllib.parse.urlencode(params)}"
                health["source_attempts"] = health.get("source_attempts", 0) + 1
                try:
                    raw_bytes, _ = _http_request(
                        url,
                        budget,
                        provider="serpapi",
                        provider_cap=MAX_SERPAPI_REQUESTS,
                    )
                    doc = json.loads(raw_bytes.decode("utf-8"))
                    if not isinstance(doc, dict):
                        raise SourceError("invalid_response")
                    _GLOBAL_CIRCUIT_BREAKER.record_success("serpapi")
                    jobs_results = doc.get("jobs_results") if isinstance(doc.get("jobs_results"), list) else []
                    health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
                    health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(jobs_results)

                    for item in jobs_results[:25]:
                        if not isinstance(item, dict):
                            continue
                        title = extractors.compact_text(item.get("title"), 180)
                        company = extractors.compact_text(item.get("company_name"), 180)
                        loc = extractors.compact_text(item.get("location"), 240)
                        if not title or not role_matches(title, keywords):
                            continue
                        apply_opts = item.get("apply_options") if isinstance(item.get("apply_options"), list) else []
                        target_url = ""
                        for opt in apply_opts:
                            if isinstance(opt, dict) and isinstance(opt.get("link"), str):
                                cand_url = canonicalize_expanded_url(opt["link"])
                                if cand_url:
                                    target_url = cand_url
                                    break
                        if not target_url and isinstance(item.get("share_link"), str):
                            target_url = canonicalize_expanded_url(item["share_link"])
                        if not target_url:
                            continue
                        exts = item.get("detected_extensions") if isinstance(item.get("detected_extensions"), dict) else {}
                        arr = "remote" if exts.get("work_from_home") is True or "remote" in loc.lower() else ""
                        cand = make_candidate(
                            title=title,
                            url=target_url,
                            source="serpapi",
                            company=company,
                            snippet=extractors.compact_text(item.get("description"), 240),
                            posted_at=extractors.compact_text(exts.get("posted_at"), 64),
                            requisition_id=extractors.compact_text(item.get("job_id"), 80),
                            location=loc,
                            work_arrangement=arr,
                            employment_type=_normalize_emp_type(exts.get("schedule_type")),
                            inline_details=None,
                            needs_detail_inspection=True,
                        )
                        if cand and cand["url"] not in seen_urls:
                            seen_urls.add(cand["url"])
                            health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                            candidates.append(cand)
                except (SourceError, ValueError, UnicodeDecodeError) as exc:
                    code = exc.code if isinstance(exc, SourceError) else "invalid_response"
                    _GLOBAL_CIRCUIT_BREAKER.record_failure("serpapi", code)
                    health["source_failures"] = health.get("source_failures", 0) + 1
        if not candidates and not health.get("source_failures"):
            health["source_empty"] = health.get("source_empty", 0) + 1
        return candidates


class BraveSearchAdapter:
    """Brave Search API adapter targeting public ATS domains under strict request cap."""

    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
    ATS_DOMAINS = (
        "site:greenhouse.io OR site:lever.co OR site:ashbyhq.com "
        "OR site:myworkdayjobs.com OR site:usajobs.gov"
    )

    def collect(
        self,
        keywords: list[str],
        locations: list[str],
        budget: ThreadSafeBudget,
        health: dict[str, Any],
        *,
        api_key: str = "",
    ) -> list[dict[str, Any]]:
        if not api_key:
            health["status"] = "not_configured"
            return []
        if _GLOBAL_CIRCUIT_BREAKER.is_open("brave"):
            return []

        candidates: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        places = [loc for loc in locations if loc] or [""]
        for kw in keywords[:3]:
            for place in places[:2]:
                if _GLOBAL_CIRCUIT_BREAKER.is_open("brave"):
                    break
                query = f"({self.ATS_DOMAINS}) {kw} {place}".strip()
                url = f"{self.ENDPOINT}?{urllib.parse.urlencode({'q': query, 'count': '10'})}"
                health["source_attempts"] = health.get("source_attempts", 0) + 1
                try:
                    raw_bytes, _ = _http_request(
                        url,
                        budget,
                        provider="brave",
                        provider_cap=MAX_BRAVE_REQUESTS,
                        headers={"Accept": "application/json", "X-Subscription-Token": api_key},
                    )
                    doc = json.loads(raw_bytes.decode("utf-8"))
                    web_obj = doc.get("web") if isinstance(doc, dict) else None
                    results = web_obj.get("results") if isinstance(web_obj, dict) and isinstance(web_obj.get("results"), list) else None
                    if results is None:
                        raise SourceError("invalid_response")
                    _GLOBAL_CIRCUIT_BREAKER.record_success("brave")
                    health["coverage_pages_read"] = health.get("coverage_pages_read", 0) + 1
                    health["coverage_rows_read"] = health.get("coverage_rows_read", 0) + len(results)

                    for item in results[:10]:
                        if not isinstance(item, dict):
                            continue
                        target_url = canonicalize_expanded_url(str(item.get("url") or ""))
                        title = extractors.compact_text(item.get("title"), 180)
                        if not target_url or not title:
                            continue
                        cand = make_candidate(
                            title=title,
                            url=target_url,
                            source="brave",
                            snippet=extractors.compact_text(item.get("description"), 240),
                            inline_details=None,
                            needs_detail_inspection=True,
                        )
                        if cand and cand["url"] not in seen_urls:
                            seen_urls.add(cand["url"])
                            health["coverage_metadata_matches"] = health.get("coverage_metadata_matches", 0) + 1
                            candidates.append(cand)
                except (SourceError, ValueError, UnicodeDecodeError) as exc:
                    code = exc.code if isinstance(exc, SourceError) else "invalid_response"
                    _GLOBAL_CIRCUIT_BREAKER.record_failure("brave", code)
                    health["source_failures"] = health.get("source_failures", 0) + 1
        if not candidates and not health.get("source_failures"):
            health["source_empty"] = health.get("source_empty", 0) + 1
        return candidates


# ---------------------------------------------------------------------------
# Concurrent Collection Orchestrator
# ---------------------------------------------------------------------------

def _new_local_health() -> dict[str, Any]:
    return {"partial_results": {}, "errors": []}


def _merge_health(target: dict[str, Any], local: dict[str, Any]) -> None:
    for key, value in local.items():
        if key in {"partial_results", "rejection_reasons"} and isinstance(value, dict):
            dest = target.setdefault(key, {})
            for sub_k, sub_v in value.items():
                if isinstance(sub_v, int):
                    dest[sub_k] = dest.get(sub_k, 0) + sub_v
        elif key == "errors" and isinstance(value, list):
            dest_list = target.setdefault("errors", [])
            for err in value:
                if len(dest_list) < 20:
                    dest_list.append(err)
        elif key == "status" and isinstance(value, str):
            target["status"] = value
        elif isinstance(value, int) and not isinstance(value, bool):
            target[key] = target.get(key, 0) + value


def _filter_feed_candidates(
    rows: list[dict[str, Any]],
    keywords: list[str],
    locations: list[str],
    local_health: dict[str, Any],
    *,
    search_scope: str = "title",
    expand_metro: bool = False,
) -> list[dict[str, Any]]:
    from candidate_filters import detail_location_matches, location_matches, matches_role_scope, role_matches

    selected: list[dict[str, Any]] = []
    for cand in rows:
        local_health["coverage_rows_read"] = local_health.get("coverage_rows_read", 0) + 1
        title_ok = role_matches(cand["title"], keywords)
        if not title_ok and search_scope == "title_and_duties" and isinstance(cand.get("inline_details"), dict):
            desc = str(cand["inline_details"].get("description") or "")
            title_ok = matches_role_scope(
                {"title": cand.get("title", ""), "description": desc},
                keywords,
                search_scope=search_scope,
            )
        if not title_ok:
            local_health["coverage_role_excluded"] = local_health.get("coverage_role_excluded", 0) + 1
            continue
        meta = cand.get("feed_metadata") or {}
        row_for_loc = {
            "location": meta.get("location", ""),
            "work_arrangement": meta.get("work_arrangement", ""),
            "remote": meta.get("work_arrangement") == "remote",
            "description": (cand.get("inline_details") or {}).get("description", "") if isinstance(cand.get("inline_details"), dict) else "",
        }
        loc_ok = location_matches(row_for_loc, locations, expand_metro=expand_metro)
        if not loc_ok and row_for_loc["description"]:
            loc_ok = detail_location_matches(row_for_loc, locations, expand_metro=expand_metro)
        if not loc_ok:
            local_health["coverage_location_excluded"] = local_health.get("coverage_location_excluded", 0) + 1
            continue
        local_health["coverage_metadata_matches"] = local_health.get("coverage_metadata_matches", 0) + 1
        selected.append(cand)
    return selected


def _merge_cursor_entry(target_store: Any, provider_key: str, entry: dict[str, Any]) -> None:
    if target_store is None or not isinstance(entry, dict):
        return
    next_page = max(0, min(MAX_CURSOR_PAGE, int(entry.get("last_cursor_page", 0))))
    last_seen = str(entry.get("last_seen_published_at") or "")
    if hasattr(target_store, "set_cursor"):
        target_store.set_cursor(provider_key, next_page, last_seen)
    elif isinstance(target_store, dict):
        target_store[provider_key] = dict(entry)


def collect_expanded_sources(
    keywords: list[str],
    locations: list[str],
    health: dict[str, Any],
    check_cancelled: Callable[[], None] | None = None,
    *,
    credentials: dict[str, str] | None = None,
    cursor_store: Any = None,
    max_workers: int = MAX_WORKERS,
    include_registry: bool = True,
    search_scope: str = "title",
    expand_metro: bool = False,
) -> list[dict[str, Any]]:
    """Collect candidates from zero-key feeds, extended ATS registry, JobAps, and keyed sources."""
    check_fn = check_cancelled or (lambda: None)
    check_fn()

    terms, term_limited = bounded_terms(keywords, 6)
    places, place_limited = bounded_terms(locations, 2)
    places = places or [""]
    if not terms:
        return []

    creds = config.get_search_provider_credentials(credentials)
    cancel_event = threading.Event()
    budget = ThreadSafeBudget(check_fn, cancel_event=cancel_event)

    registry_boards = employer_registry.load_employer_boards() if include_registry else ()
    boards_by_provider: dict[str, list[dict[str, str]]] = {}
    for entry in registry_boards:
        boards_by_provider.setdefault(entry["provider"], []).append(entry)

    # Snapshot cursor pages on coordinating thread to avoid concurrent SQLite/dict writes
    themuse_page = _resolve_cursor_page(cursor_store, "themuse")
    usajobs_snapshot = {"last_cursor_page": _resolve_cursor_page(cursor_store, "usajobs")}
    usajobs_cursors: dict[str, dict[str, Any]] = {"usajobs": usajobs_snapshot}
    adzuna_snapshot = {"last_cursor_page": _resolve_cursor_page(cursor_store, "adzuna")}
    adzuna_cursors: dict[str, dict[str, Any]] = {"adzuna": adzuna_snapshot}
    workday_snapshots: dict[str, dict[str, Any]] = {}
    workday_cursors: dict[str, dict[str, Any]] = {}
    for entry in boards_by_provider.get("workday", []):
        ckey = f"workday:{entry['board']}:{entry['site']}"
        snap = {"last_cursor_page": _resolve_cursor_page(cursor_store, ckey)}
        workday_snapshots[ckey] = snap
        workday_cursors[ckey] = snap

    tasks: list[tuple[str, Callable[[dict[str, Any]], list[dict[str, Any]]]]] = []

    def _run_cached_feed(provider: str, url: str, parser_fn: Callable[[str], list[dict[str, Any]]], local_h: dict[str, Any]) -> list[dict[str, Any]]:
        if _GLOBAL_CIRCUIT_BREAKER.is_open(provider):
            return []
        local_h["source_attempts"] = local_h.get("source_attempts", 0) + 1
        try:
            rows, from_cache = _cached_public_feed(provider, provider, url, budget, parser_fn)
            _GLOBAL_CIRCUIT_BREAKER.record_success(provider)
            local_h["coverage_snapshots_read"] = local_h.get("coverage_snapshots_read", 0) + 1
            if from_cache:
                local_h["coverage_cached_pages"] = local_h.get("coverage_cached_pages", 0) + 1
            else:
                local_h["coverage_http_attempts"] = local_h.get("coverage_http_attempts", 0) + 1
            selected = _filter_feed_candidates(
                rows, terms, places, local_h, search_scope=search_scope, expand_metro=expand_metro
            )
            if not selected:
                local_h["source_empty"] = local_h.get("source_empty", 0) + 1
            return selected
        except SourceError as exc:
            _GLOBAL_CIRCUIT_BREAKER.record_failure(provider, exc.code)
            local_h["source_failures"] = local_h.get("source_failures", 0) + 1
            if exc.code in {"invalid_response", "oversized_response"}:
                local_h["source_unusable"] = local_h.get("source_unusable", 0) + 1
            return []

    tasks.append(("remotive", lambda lh: _run_cached_feed("remotive", PUBLIC_FEED_ENDPOINTS["remotive"], parse_remotive_payload, lh)))
    tasks.append(("arbeitnow", lambda lh: _run_cached_feed("arbeitnow", PUBLIC_FEED_ENDPOINTS["arbeitnow"], parse_arbeitnow_payload, lh)))
    tasks.append(("himalayas", lambda lh: _run_cached_feed("himalayas", PUBLIC_FEED_ENDPOINTS["himalayas"], parse_himalayas_payload, lh)))

    def _run_themuse(lh: dict[str, Any]) -> list[dict[str, Any]]:
        if _GLOBAL_CIRCUIT_BREAKER.is_open("themuse"):
            return []
        lh["source_attempts"] = lh.get("source_attempts", 0) + 1
        params: dict[str, str] = {"page": str(themuse_page)}
        if creds["themuse_api_key"]:
            params["api_key"] = creds["themuse_api_key"]
        url = f"{PUBLIC_FEED_ENDPOINTS['themuse']}?{urllib.parse.urlencode(params)}"
        cache_key = f"themuse_p{themuse_page}"
        has_more_box = [False]

        def _parse(raw: str) -> list[dict[str, Any]]:
            parsed_rows, more = parse_themuse_payload(raw)
            has_more_box[0] = more
            return parsed_rows

        try:
            rows, from_cache = _cached_public_feed("themuse", cache_key, url, budget, _parse)
            _GLOBAL_CIRCUIT_BREAKER.record_success("themuse")
            lh["coverage_snapshots_read"] = lh.get("coverage_snapshots_read", 0) + 1
            lh["coverage_pages_read"] = lh.get("coverage_pages_read", 0) + 1
            if from_cache:
                lh["coverage_cached_pages"] = lh.get("coverage_cached_pages", 0) + 1
            else:
                lh["coverage_http_attempts"] = lh.get("coverage_http_attempts", 0) + 1
            lh["_next_themuse_has_more"] = 1 if has_more_box[0] else 0
            selected = _filter_feed_candidates(
                rows, terms, places, lh, search_scope=search_scope, expand_metro=expand_metro
            )
            if not selected:
                lh["source_empty"] = lh.get("source_empty", 0) + 1
            return selected
        except SourceError as exc:
            _GLOBAL_CIRCUIT_BREAKER.record_failure("themuse", exc.code)
            lh["source_failures"] = lh.get("source_failures", 0) + 1
            return []

    tasks.append(("themuse", _run_themuse))

    if boards_by_provider.get("workday"):
        tasks.append((
            "workday",
            lambda lh: _collect_workday_boards(
                boards_by_provider["workday"], terms, places, budget, workday_cursors, lh, expand_metro=expand_metro
            ),
        ))
    for ats_prov in ("greenhouse", "lever", "ashby", "smartrecruiters"):
        if boards_by_provider.get(ats_prov):
            tasks.append((
                ats_prov,
                lambda lh, p=ats_prov: _collect_extended_ats_provider(
                    p, boards_by_provider[p], terms, places, budget, lh, expand_metro=expand_metro
                ),
            ))

    tasks.append(("jobaps", lambda lh: JobApsConnector().collect(terms, places, budget, lh, expand_metro=expand_metro)))
    tasks.append((
        "usajobs",
        lambda lh: USAJOBSAdapter().collect(
            terms,
            places,
            budget,
            lh,
            api_key=creds["usajobs_api_key"],
            user_agent=creds["usajobs_user_agent"],
            cursor_store=usajobs_cursors,
            expand_metro=expand_metro,
        ),
    ))
    tasks.append((
        "adzuna",
        lambda lh: AdzunaAdapter().collect(
            terms,
            places,
            budget,
            lh,
            app_id=creds["adzuna_app_id"],
            app_key=creds["adzuna_app_key"],
            country=creds["adzuna_country"],
            cursor_store=adzuna_cursors,
            expand_metro=expand_metro,
        ),
    ))
    tasks.append((
        "serpapi",
        lambda lh: SerpAPIAdapter().collect(
            terms, places, budget, lh, api_key=creds["serpapi_api_key"]
        ),
    ))
    tasks.append((
        "brave",
        lambda lh: BraveSearchAdapter().collect(
            terms, places, budget, lh, api_key=creds["brave_search_api_key"]
        ),
    ))

    results_by_provider: dict[str, list[dict[str, Any]]] = {}
    local_health_by_provider: dict[str, dict[str, Any]] = {}

    def _worker(prov: str, fn: Callable[[dict[str, Any]], list[dict[str, Any]]]) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        lh = _new_local_health()
        if term_limited or place_limited:
            lh["partial_results"]["planning_limits"] = 1
        rows = fn(lh)
        return prov, rows, lh

    try:
        with ThreadPoolExecutor(max_workers=max(1, min(MAX_WORKERS, int(max_workers)))) as executor:
            future_map = {executor.submit(_worker, prov, fn): prov for prov, fn in tasks}
            for future in as_completed(future_map):
                # Main-thread checkpoint before consuming each completion (safe for SQLite/lease heartbeats)
                check_fn()
                prov, rows, lh = future.result()
                results_by_provider[prov] = rows
                local_health_by_provider[prov] = lh
    except BaseException:
        cancel_event.set()
        raise

    check_fn()
    # Advance and merge cursors cleanly on coordinating main thread
    if "themuse" in local_health_by_provider:
        themuse_lh = local_health_by_provider["themuse"]
        if "_next_themuse_has_more" in themuse_lh:
            more_flag = bool(themuse_lh.pop("_next_themuse_has_more", 0))
            _advance_cursor_page(cursor_store, "themuse", themuse_page, has_more=more_flag)
    if cursor_store is not None:
        if usajobs_cursors.get("usajobs") is not usajobs_snapshot:
            _merge_cursor_entry(cursor_store, "usajobs", usajobs_cursors["usajobs"])
        if adzuna_cursors.get("adzuna") is not adzuna_snapshot:
            _merge_cursor_entry(cursor_store, "adzuna", adzuna_cursors["adzuna"])
        for ckey, init_snap in workday_snapshots.items():
            updated = workday_cursors.get(ckey)
            if updated is not None and updated is not init_snap:
                _merge_cursor_entry(cursor_store, ckey, updated)

    # Deterministic main-thread merge and deduplication in fixed provider order
    merged_candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for prov in EXPANDED_PROVIDER_ORDER:
        lh = local_health_by_provider.get(prov)
        if lh is not None:
            target_h = health.setdefault(prov, _new_local_health())
            _merge_health(target_h, lh)
        for cand in results_by_provider.get(prov, ()):
            check_fn()
            target_h = health.setdefault(prov, _new_local_health())
            target_h["raw_candidates"] = target_h.get("raw_candidates", 0) + 1
            if cand["url"] not in seen_urls:
                seen_urls.add(cand["url"])
                merged_candidates.append(cand)
                target_h["valid_discovered"] = target_h.get("valid_discovered", 0) + 1
            else:
                target_h["coverage_duplicate_candidates"] = target_h.get("coverage_duplicate_candidates", 0) + 1

    return merged_candidates


# ---------------------------------------------------------------------------
# Safe Non-Secret Sources Status Snapshot (for /api/sources/status)
# ---------------------------------------------------------------------------

def get_sources_status_snapshot(secrets_configured: dict[str, bool] | None = None) -> list[dict[str, Any]]:
    """Return safe, non-secret status metadata for every built-in and optional source."""
    configured_map = secrets_configured if isinstance(secrets_configured, dict) else {}
    creds = config.get_search_provider_credentials()
    mode = config.get_discovery_mode()
    expanded_on = config.is_expanded_sources_enabled()

    def _is_configured(*keys: str) -> bool:
        return all(
            bool(configured_map.get(k)) or bool(creds.get(k))
            for k in keys
        )

    return [
        {
            "id": "ats_catalog",
            "label": "Curated Employer ATS Boards",
            "category": "free_ats",
            "enabled": mode in {"hybrid_feeds", "expanded"},
            "configured": True,
            "requires_credentials": False,
            "setup_env_vars": [],
            "setup_url": "",
            "notes": "15 core employers + extended registry (Greenhouse, Lever, Ashby, SmartRecruiters, Workday).",
        },
        {
            "id": "workday",
            "label": "Workday Employer Portals",
            "category": "free_ats",
            "enabled": expanded_on,
            "configured": True,
            "requires_credentials": False,
            "setup_env_vars": ["CAREERTRELLIS_EMPLOYER_BOARDS_JSON"],
            "setup_url": "",
            "notes": "Direct Workday CXS JSON feeds for regional Ohio, defense, and healthcare employers.",
        },
        {
            "id": "public_feeds",
            "label": "Public Remote & Tech Feeds (WWR, Jobicy, Remotive, Arbeitnow, Himalayas, The Muse)",
            "category": "free_public",
            "enabled": mode in {"hybrid_feeds", "expanded"},
            "configured": True,
            "requires_credentials": False,
            "setup_env_vars": ["THEMUSE_API_KEY"],
            "setup_url": "https://www.themuse.com/developers/api/v2",
            "notes": "Zero-key cached feeds; optional THEMUSE_API_KEY increases The Muse rate limit.",
        },
        {
            "id": "jobaps",
            "label": "JobAps Municipal & Public Sector (Dayton)",
            "category": "free_public_sector",
            "enabled": expanded_on,
            "configured": True,
            "requires_credentials": False,
            "setup_env_vars": [],
            "setup_url": "https://jobapscloud.com/Dayton/",
            "notes": "Parses active public-sector requisitions; strictly excludes classification specs.",
        },
        {
            "id": "usajobs",
            "label": "USAJOBS (Federal Government)",
            "category": "optional_keyed",
            "enabled": expanded_on,
            "configured": _is_configured("usajobs_api_key", "usajobs_user_agent"),
            "requires_credentials": True,
            "setup_env_vars": ["USAJOBS_API_KEY", "USAJOBS_USER_AGENT"],
            "setup_url": "https://developer.usajobs.gov/",
            "notes": "Official federal jobs API preserving GS grade, clearance, citizenship, and remote/telework status.",
        },
        {
            "id": "adzuna",
            "label": "Adzuna Job Aggregator",
            "category": "optional_keyed",
            "enabled": expanded_on,
            "configured": _is_configured("adzuna_app_id", "adzuna_app_key"),
            "requires_credentials": True,
            "setup_env_vars": ["ADZUNA_APP_ID", "ADZUNA_APP_KEY", "ADZUNA_COUNTRY"],
            "setup_url": "https://developer.adzuna.com/",
            "notes": "Broad US/international aggregator; postings require canonical URL detail inspection.",
        },
        {
            "id": "serpapi",
            "label": "SerpAPI (Google Jobs)",
            "category": "optional_keyed",
            "enabled": expanded_on,
            "configured": _is_configured("serpapi_api_key"),
            "requires_credentials": True,
            "setup_env_vars": ["SERPAPI_API_KEY"],
            "setup_url": "https://serpapi.com/",
            "notes": "Optional managed Google Jobs discovery under strict per-run request caps.",
        },
        {
            "id": "brave",
            "label": "Brave Search API (ATS Discovery)",
            "category": "optional_keyed",
            "enabled": expanded_on,
            "configured": _is_configured("brave_search_api_key"),
            "requires_credentials": True,
            "setup_env_vars": ["BRAVE_SEARCH_API_KEY"],
            "setup_url": "https://brave.com/search/api/",
            "notes": "Optional web search across public ATS domains under strict per-run request caps.",
        },
        {
            "id": "udayton",
            "label": "University of Dayton (PageUp)",
            "category": "opt_in",
            "enabled": config.is_udayton_enabled(),
            "configured": config.is_udayton_enabled(),
            "requires_credentials": False,
            "setup_env_vars": ["CAREERTRELLIS_ENABLE_UDAYTON"],
            "setup_url": "https://employment.udayton.edu/",
            "notes": "Disabled by default; opt in via CAREERTRELLIS_ENABLE_UDAYTON=1 after reviewing source terms.",
        },
        {
            "id": "ziprecruiter",
            "label": "ZipRecruiter (MCP)",
            "category": "opt_in",
            "enabled": config.is_ziprecruiter_enabled(),
            "configured": config.is_ziprecruiter_enabled(),
            "requires_credentials": False,
            "setup_env_vars": ["CAREERTRELLIS_ENABLE_ZIPRECRUITER"],
            "setup_url": "https://www.ziprecruiter.com/",
            "notes": "Disabled by default; opt in via CAREERTRELLIS_ENABLE_ZIPRECRUITER=1 after reviewing source terms.",
        },
    ]
