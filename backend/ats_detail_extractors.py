"""Self-contained API-first and structured HTML job detail extractors.

Covers COV-01 (UD PageUp), COV-02 (ZipRecruiter), COV-05 (JobAps), COV-06 (USAJOBS),
COV-07 (Adzuna redirects), COV-08 (Partner JSON-LD/meta fallback), and COV-14
(API-first Greenhouse, Ashby, SmartRecruiters, Workday).

IMPORTANT: Must NOT import `searcher` at module level to avoid circular imports.
"""

from __future__ import annotations

from datetime import datetime, timezone
import html
from html.parser import HTMLParser
import ipaddress
import json
import re
import socket
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

MAX_DETAIL_BYTES = 2 * 1024 * 1024
MAX_LARGE_BOARD_BYTES = 4 * 1024 * 1024
MAX_JOB_DESCRIPTION_CHARS = 50_000
MAX_REDIRECT_HOPS = 3
DEFAULT_TIMEOUT_SECONDS = 12

_SENSITIVE_REDIRECT_HEADERS = frozenset({
    "authorization",
    "authorization-key",
    "x-api-key",
    "x-subscription-token",
    "cookie",
})

_INVALID_JOB_TEXT = (
    "internet explorer 11 is no longer supported",
    "consent to cookies",
    "job not found",
    "no longer active",
    "no longer available",
    "position closed",
    "job is closed",
    "page not found",
    "access denied",
)

_ACCESS_CHALLENGE_TEXT = (
    "additional verification required",
    "are you a human",
    "captcha",
    "just a moment",
    "verify you are human",
    "unusual traffic",
    "sign in to view",
    "join linkedin",
)

_CLASS_SPEC_RE = re.compile(r"(?:^|/)(?:classspecs?|class_specs?)(?:/|$|\?)", re.I)


class SafeRedirectError(urllib.error.URLError):
    """Raised when a redirect violates HTTPS-only, hop-limit, or public-IP bounds."""


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style", "noscript"}:
            self._hidden_depth += 1
        if not self._hidden_depth and lowered in {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style", "noscript"}:
            self._hidden_depth = max(0, self._hidden_depth - 1)
        if not self._hidden_depth and lowered in {"p", "div", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self.parts.append(data)


def plain_text(value: object) -> str:
    """Unescape HTML entities BEFORE stripping tags so double-escaped API HTML stays clean."""
    if isinstance(value, list):
        value = "\n".join(plain_text(item) for item in value if item is not None)
    elif isinstance(value, dict):
        for key in ("name", "@value", "text", "value"):
            candidate = plain_text(value.get(key))
            if candidate:
                value = candidate
                break
        else:
            value = ""
    if not isinstance(value, str):
        return ""
    # Unescape before HTML parsing so double-encoded markup like &lt;p&gt;text&lt;/p&gt;
    # becomes <p>text</p> and its tags are stripped by _HTMLTextExtractor.
    unescaped = value
    for _ in range(3):
        next_val = html.unescape(unescaped)
        if next_val == unescaped:
            break
        unescaped = next_val
    parser = _HTMLTextExtractor()
    parser.feed(unescaped)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


def compact_text(value: object, max_len: int = 240) -> str:
    return " ".join(plain_text(value).split())[:max_len]


def is_public_http_url(url: str, *, require_https: bool = False, dns_cache: dict | None = None) -> tuple[bool, str]:
    """Self-contained SSRF validator checking scheme, port, and public-IP DNS resolution."""
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        return False, "Invalid or empty URL."
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False, "Malformed URL."
    scheme = (parsed.scheme or "").lower()
    allowed_schemes = {"https"} if require_https else {"http", "https"}
    if scheme not in allowed_schemes:
        return False, "Only HTTPS URLs are permitted." if require_https else "Only HTTP/HTTPS URLs are permitted."
    if parsed.username or parsed.password:
        return False, "Credentials in URLs are not permitted."
    hostname = (parsed.hostname or "").encode("idna").decode("ascii").lower() if parsed.hostname else ""
    if not hostname:
        return False, "URL hostname is missing."
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return False, "Invalid URL port."
    expected_ports = {443} if require_https else {80, 443}
    if port not in expected_ports:
        return False, "URL uses a non-standard port."

    cache_key = (hostname, port)
    if dns_cache is not None and cache_key in dns_cache:
        return dns_cache[cache_key]
    try:
        addresses = {ipaddress.ip_address(hostname)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            }
        except (OSError, ValueError):
            result = (False, "Hostname could not be resolved.")
            if dns_cache is not None:
                dns_cache[cache_key] = result
            return result

    ok = bool(addresses) and all(addr.is_global for addr in addresses)
    result = (ok, "" if ok else "Local, private-network, and reserved addresses are not allowed.")
    if dns_cache is not None:
        dns_cache[cache_key] = result
    return result


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Bounded HTTPS-only redirect follower with SSRF check and cross-origin header stripping."""

    def __init__(
        self,
        *,
        max_hops: int = MAX_REDIRECT_HOPS,
        validator: Callable[[str], tuple[bool, str]] | None = None,
    ) -> None:
        self.max_hops = max(0, int(max_hops))
        self.validator = validator
        self._dns_cache: dict = {}

    def _validate_destination(self, url: str) -> tuple[bool, str]:
        if self.validator is not None:
            ok, reason = self.validator(url)
            if not ok:
                return False, reason
            # Still enforce HTTPS-only for SafeRedirectHandler destinations.
            if urllib.parse.urlsplit(url).scheme.lower() != "https":
                return False, "Redirects must remain on HTTPS."
            return True, ""
        return is_public_http_url(url, require_https=True, dns_cache=self._dns_cache)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        hops = int(getattr(req, "_safe_redirect_hops", 0)) + 1
        if hops > self.max_hops:
            raise SafeRedirectError(f"Exceeded maximum redirect hops ({self.max_hops}).")
        resolved = urllib.parse.urljoin(req.full_url, str(newurl or "").strip())
        ok, reason = self._validate_destination(resolved)
        if not ok:
            raise SafeRedirectError(reason or "Redirect destination rejected.")

        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            raise SafeRedirectError("Redirect could not be constructed.")
        setattr(new_req, "_safe_redirect_hops", hops)

        orig = urllib.parse.urlsplit(req.full_url)
        dest = urllib.parse.urlsplit(resolved)
        same_origin = (
            orig.scheme.lower() == dest.scheme.lower()
            and (orig.hostname or "").lower() == (dest.hostname or "").lower()
            and (orig.port or (443 if orig.scheme.lower() == "https" else 80))
            == (dest.port or (443 if dest.scheme.lower() == "https" else 80))
        )
        if not same_origin:
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for key in list(hdr_dict.keys()):
                    if key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        hdr_dict.pop(key, None)
        return new_req


def is_useful_job_details(details: dict) -> bool:
    """Self-contained quality check rejecting empty/error/thin postings."""
    title = " ".join(str(details.get("title") or "").split())
    company = " ".join(str(details.get("company") or "").split())
    description = " ".join(str(details.get("description") or "").split())
    combined = f"{title}\n{company}\n{description}".lower()
    if not title or not company or company.lower() == "unknown company":
        return False
    if len(title) < 3 or len(title) > 180 or len(description) < 80:
        return False
    return not any(marker in combined for marker in _INVALID_JOB_TEXT)


def structured_posting_expired(posting: dict, url: str = "", now: datetime | None = None) -> bool:
    """Check explicit timezone-aware ISO-8601 expiration timestamp."""
    expiry = posting.get("validThrough") or posting.get("expires_at")
    if not isinstance(expiry, str) or len(expiry) > 40:
        return False
    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
        expiry,
    ):
        return False
    posting_url = posting.get("url")
    if url and isinstance(posting_url, str) and posting_url.strip():
        if urllib.parse.urlsplit(posting_url).path.rstrip("/") != urllib.parse.urlsplit(url).path.rstrip("/"):
            return False
    try:
        deadline = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        current = now if now is not None else datetime.now(timezone.utc)
        return deadline < current
    except (ValueError, TypeError, OverflowError):
        return False


def _outcome(status: str, details: dict | None = None, reason: str = "") -> dict[str, Any]:
    return {"status": status, "details": details or {}, "reason": reason}


def _metadata_from_text(text: str) -> dict[str, str]:
    compact = " ".join((text or "").split())
    lowered = re.sub(r"[-_]", " ", compact.lower())
    work_arrangement = (
        "remote"
        if re.search(r"\b(?:fully remote|remote position|remote role|work(?:ing)? remotely)\b", lowered)
        else "hybrid"
        if re.search(r"\bhybrid\b", lowered)
        else "on_site"
        if re.search(r"\b(?:on[- ]site|in[- ]office)\b", lowered)
        else ""
    )
    employment_type = next(
        (label.replace(" ", "_") for label in ("full time", "part time", "contract", "temporary", "internship") if label in lowered),
        "",
    )
    comp_match = re.search(
        r"(?:USD\s*)?\$[\d,]+(?:\.\d+)?(?:\s*[kK])?\s*(?:[-–—]|to)\s*(?:USD\s*)?\$?[\d,]+(?:\.\d+)?(?:\s*[kK])?(?:\s*(?:per|/)\s*(?:year|hour|yr|hr))?",
        compact,
    )
    return {
        "work_arrangement": work_arrangement,
        "employment_type": employment_type,
        "compensation": comp_match.group(0)[:160] if comp_match else "",
    }


def _format_salary_number(value: object) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return ""
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _compensation_from_json_ld(posting: dict) -> str:
    salary = posting.get("baseSalary") or posting.get("estimatedSalary")
    if isinstance(salary, (int, float)) and not isinstance(salary, bool):
        amount = _format_salary_number(salary)
        currency = compact_text(posting.get("salaryCurrency"), 16)
        return " ".join(v for v in (currency, amount) if v)[:160]
    if not isinstance(salary, dict):
        return ""
    currency = compact_text(salary.get("currency"), 16) or compact_text(posting.get("salaryCurrency"), 16)
    value = salary.get("value", salary)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = maximum = _format_salary_number(value)
        unit = ""
    elif isinstance(value, dict):
        minimum = _format_salary_number(value.get("minValue", value.get("minPrice")))
        maximum = _format_salary_number(value.get("maxValue", value.get("maxPrice")))
        exact = _format_salary_number(value.get("value", value.get("price")))
        minimum = minimum or exact
        maximum = maximum or exact
        unit = compact_text(value.get("unitText"), 24)
    else:
        return ""
    amount = f"{minimum}–{maximum}" if minimum and maximum and minimum != maximum else minimum or maximum
    if not amount:
        return ""
    unit_labels = {"HOUR": "per hour", "DAY": "per day", "WEEK": "per week", "MONTH": "per month", "YEAR": "per year"}
    unit = unit_labels.get(unit.upper(), unit.lower()) if unit else ""
    return " ".join(v for v in (currency, amount, unit) if v)[:160]


def _location_from_json_ld(posting: dict) -> str:
    locations = posting.get("jobLocation") or []
    if isinstance(locations, (dict, str)):
        locations = [locations]
    if not isinstance(locations, list):
        locations = []
    values: list[str] = []
    for loc in locations[:16]:
        if isinstance(loc, str):
            txt = compact_text(loc, 160)
            if txt:
                values.append(txt)
            continue
        if not isinstance(loc, dict):
            continue
        addr = loc.get("address")
        if isinstance(addr, str):
            txt = compact_text(addr, 160)
            if txt:
                values.append(txt)
        elif isinstance(addr, dict):
            parts = []
            seen = set()
            for key in ("addressLocality", "addressRegion", "postalCode", "addressCountry"):
                part = compact_text(addr.get(key), 80)
                if part and part.casefold() not in seen:
                    seen.add(part.casefold())
                    parts.append(part)
            if parts:
                values.append(", ".join(parts))
        elif loc.get("name"):
            txt = compact_text(loc.get("name"), 160)
            if txt:
                values.append(txt)
    if not values and posting.get("applicantLocationRequirements"):
        reqs = posting["applicantLocationRequirements"]
        if not isinstance(reqs, list):
            reqs = [reqs]
        values = [compact_text(r, 120) for r in reqs[:8] if compact_text(r, 120)]
    return "; ".join(values)[:240]


def _extract_json_ld_postings(html_text: str) -> list[dict]:
    postings: list[dict] = []
    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text or "",
        re.I | re.S,
    ):
        raw = html.unescape(match.group(1)).strip()
        if not raw or len(raw) > 512 * 1024:
            continue
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        stack = [parsed]
        while stack and len(postings) < 10:
            node = stack.pop(0)
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                types = node.get("@type")
                if types == "JobPosting" or (isinstance(types, list) and "JobPosting" in types):
                    postings.append(node)
                if "@graph" in node:
                    stack.append(node["@graph"])
    return postings


def _extract_meta_tags(html_text: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for match in re.finditer(r"<meta\b([^>]+)>", html_text or "", re.I):
        attrs_raw = match.group(1)
        attr_map: dict[str, str] = {}
        for attr_match in re.finditer(r'([a-zA-Z0-9:_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', attrs_raw):
            attr_map[attr_match.group(1).lower()] = html.unescape(attr_match.group(2) or attr_match.group(3) or "")
        key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
        content = attr_map.get("content", "").strip()
        if key and content and key not in tags:
            tags[key] = content
    return tags


def _http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_DETAIL_BYTES,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    follow_redirects: bool = False,
    cancel_check: Callable[[], None] | None = None,
    url_validator: Callable[[str], tuple[bool, str]] | None = None,
) -> tuple[bytes, str]:
    if cancel_check:
        cancel_check()
    ok, reason = (url_validator(url) if url_validator else is_public_http_url(url, require_https=True))
    if not ok:
        raise ValueError(reason or "Unsafe URL.")
    req_headers = {"User-Agent": "CareerTrellis/1.0", **(headers or {})}
    req = urllib.request.Request(url, headers=req_headers)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise SafeRedirectError("Unexpected redirect.")

    handler = SafeRedirectHandler(max_hops=MAX_REDIRECT_HOPS, validator=url_validator) if follow_redirects else _NoRedirect()
    opener = urllib.request.build_opener(handler)
    with opener.open(req, timeout=timeout) as response:
        final_url = getattr(response, "geturl", lambda: url)() or url
        chunks: list[bytes] = []
        size = 0
        while size <= max_bytes:
            if cancel_check:
                cancel_check()
            chunk = getattr(response, "read1", response.read)(min(65536, max_bytes + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > max_bytes:
            raise OverflowError("Response exceeded size limit.")
        return b"".join(chunks), final_url


def _company_slug_to_name(slug: str) -> str:
    decoded = urllib.parse.unquote(slug).replace("-", " ").replace("_", " ")
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", decoded)
    return " ".join(spaced.split()).title()


# ---------------------------------------------------------------------------
# COV-01: University of Dayton PageUp Detail Parser
# ---------------------------------------------------------------------------

def parse_udayton_detail(html_text: str, url: str) -> dict[str, Any]:
    """Extract University of Dayton PageUp job detail fields cleanly (COV-01)."""
    raw_html = html_text or ""
    lowered_html = raw_html.lower()
    if any(marker in lowered_html for marker in _ACCESS_CHALLENGE_TEXT):
        return {"_error": "access_challenge"}

    postings = _extract_json_ld_postings(raw_html)
    posting = postings[0] if postings else {}
    meta = _extract_meta_tags(raw_html)

    req_match = re.search(r"/en-us/job/([0-9]{1,12})/", url or "")
    requisition_id = req_match.group(1) if req_match else ""

    title = compact_text(posting.get("title"), 180)
    if not title:
        h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, re.I | re.S)
        title = compact_text(h1_match.group(1) if h1_match else meta.get("og:title", ""), 180)
        title = re.sub(r"\s*[-|]\s*University of Dayton.*$", "", title, flags=re.I).strip()

    # Work location extraction (never invent campus address as remote/wrong place)
    work_location = ""
    loc_patterns = (
        r'<[^>]*class=["\'][^"\']*work[-_ ]?location[^"\']*["\'][^>]*>(.*?)</[^>]+>',
        r'<span[^>]*class=["\'][^"\']*location[^"\']*["\'][^>]*>(.*?)</span>',
        r'(?:Work\s*Location|Location)\s*:?\s*</(?:th|td|dt|strong|span|label|b)>\s*<(?:td|dd|span|div)[^>]*>(.*?)</(?:td|dd|span|div)>',
    )
    for pattern in loc_patterns:
        m = re.search(pattern, raw_html, re.I | re.S)
        if m:
            candidate_loc = compact_text(m.group(1), 240)
            if candidate_loc:
                work_location = candidate_loc
                break
    if not work_location:
        work_location = _location_from_json_ld(posting)

    closing_date = compact_text(posting.get("validThrough"), 64)
    if not closing_date:
        close_match = re.search(
            r'(?:Closing\s*Date|Applications?\s*Close|Application\s*Deadline|Closes)\s*:?\s*(?:</[^>]+>\s*<[^>]+>\s*)?([A-Za-z0-9,\s:/-]{4,40})',
            plain_text(raw_html),
            re.I,
        )
        if close_match:
            closing_date = compact_text(close_match.group(1), 64)

    # Extract main job content / duties rather than site chrome
    body_block = ""
    for selector_re in (
        r'<div[^>]*(?:id|class)=["\'][^"\']*(?:job-details|job-content|job-description|pageup-job)[^"\']*["\'][^>]*>(.*?)</div>\s*(?:<div[^>]*class=["\'][^"\']*apply|<footer|$)',
        r'<main[^>]*>(.*?)</main>',
        r'<article[^>]*>(.*?)</article>',
    ):
        m = re.search(selector_re, raw_html, re.I | re.S)
        if m:
            text_candidate = plain_text(m.group(1))
            if len(text_candidate) >= 60:
                body_block = text_candidate
                break
    if not body_block:
        body_block = plain_text(posting.get("description")) or plain_text(raw_html)

    # Preserve clearance / citizenship hints from duties/requirements
    clearance = ""
    if re.search(r"\bTS/SCI\b|\bTop\s+Secret\b", body_block, re.I):
        clearance = "Top Secret / TS-SCI"
    elif re.search(r"\bSecret\s+(?:security\s+)?clearance\b|\bsecurity\s+clearance\b", body_block, re.I):
        clearance = "Security clearance required"

    citizenship = ""
    if re.search(r"\bU\.?S\.?\s+citizen(?:ship)?\s+(?:is\s+)?required\b|\bmust\s+be\s+a\s+U\.?S\.?\s+citizen\b", body_block, re.I):
        citizenship = "US citizenship required"
    elif re.search(r"\bexport\s+control\b|\bITAR\b", body_block, re.I):
        citizenship = "Export control / US person eligibility"

    inferred = _metadata_from_text(f"{title}\n{work_location}\n{body_block[:2500]}")
    details: dict[str, Any] = {
        "title": title[:180],
        "company": "University of Dayton",
        "description": body_block[:MAX_JOB_DESCRIPTION_CHARS],
        "url": url,
        "location": work_location[:240],
        "work_location": work_location[:240],
        "work_arrangement": inferred["work_arrangement"],
        "employment_type": inferred["employment_type"],
        "compensation": _compensation_from_json_ld(posting) or inferred["compensation"],
        "closing_date": closing_date,
        "expires_at": closing_date,
        "requisition_id": requisition_id,
        "clearance": clearance,
        "citizenship": citizenship,
        "source": "udayton",
    }
    return details


def extract_udayton_detail(
    url: str,
    *,
    html_text: str | None = None,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch and parse a University of Dayton PageUp posting."""
    try:
        if html_text is None:
            raw_bytes, final_url = _http_get_bytes(
                url,
                headers={"Accept": "text/html,application/xhtml+xml"},
                follow_redirects=True,
                cancel_check=cancel_check,
                url_validator=validator,
            )
            html_text = raw_bytes.decode("utf-8", errors="replace")
            url = final_url
        details = parse_udayton_detail(html_text, url)
        if details.get("_error") == "access_challenge":
            return _outcome("access_challenge", reason="University of Dayton blocked automated reading.")
        if not is_useful_job_details(details):
            return _outcome("format_drift", details, "University of Dayton page lacked complete posting details.")
        return _outcome("ok", details)
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="University of Dayton reports this posting is closed.")
        if exc.code in {401, 403, 429}:
            return _outcome("access_challenge", reason=f"University of Dayton returned HTTP {exc.code}.")
        return _outcome("api_unavailable", reason=f"University of Dayton returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, OverflowError):
        return _outcome("api_unavailable", reason="University of Dayton detail page unavailable.")


# ---------------------------------------------------------------------------
# COV-02: ZipRecruiter Structured / JSON-LD Detail Parser
# ---------------------------------------------------------------------------

def parse_ziprecruiter_detail(html_text: str, url: str) -> dict[str, Any]:
    """Extract ZipRecruiter JSON-LD / structured metadata, distinguishing snippets from full detail."""
    raw_html = html_text or ""
    lowered = raw_html.lower()
    if any(marker in lowered for marker in _ACCESS_CHALLENGE_TEXT):
        return {"_error": "access_challenge"}

    postings = _extract_json_ld_postings(raw_html)
    posting = postings[0] if postings else {}
    meta = _extract_meta_tags(raw_html)

    jid_vals = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("jid", [])
    requisition_id = jid_vals[0] if jid_vals else ""

    title = compact_text(posting.get("title"), 180)
    if not title:
        h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, re.I | re.S)
        title = compact_text(h1_match.group(1) if h1_match else meta.get("og:title", ""), 180)

    company = compact_text(posting.get("hiringOrganization"), 180)
    if not company:
        comp_match = re.search(r'<[^>]*class=["\'][^"\']*hiring_company[^"\']*["\'][^>]*>(.*?)</[^>]+>', raw_html, re.I | re.S)
        company = compact_text(comp_match.group(1) if comp_match else "", 180)

    location = _location_from_json_ld(posting)
    if not location:
        loc_match = re.search(r'<[^>]*class=["\'][^"\']*hiring_location[^"\']*["\'][^>]*>(.*?)</[^>]+>', raw_html, re.I | re.S)
        location = compact_text(loc_match.group(1) if loc_match else "", 240)

    json_desc = plain_text(posting.get("description"))
    dom_desc = ""
    desc_match = re.search(
        r'<div[^>]*(?:id|class)=["\'][^"\']*(?:job_description|jobDescriptionSection|job-description)[^"\']*["\'][^>]*>(.*?)</div>',
        raw_html,
        re.I | re.S,
    )
    if desc_match:
        dom_desc = plain_text(desc_match.group(1))

    meta_desc = plain_text(meta.get("description") or meta.get("og:description") or "")
    if len(json_desc) >= 80 or len(dom_desc) >= 80:
        description = dom_desc if len(dom_desc) > len(json_desc) else json_desc
        detail_source = "json_ld" if posting and len(json_desc) >= len(dom_desc) else "structured_html"
        is_snippet_only = False
    else:
        description = json_desc or dom_desc or meta_desc
        detail_source = "snippet_only"
        is_snippet_only = True

    loc_type = compact_text(posting.get("jobLocationType"), 40).lower()
    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    work_arrangement = "remote" if ("telecommute" in loc_type or "remote" in loc_type) else inferred["work_arrangement"]

    emp_raw = compact_text(posting.get("employmentType"), 40).lower().replace("_", " ").replace("-", " ")
    emp_map = {
        "full time": "full_time",
        "part time": "part_time",
        "contractor": "contract",
        "contract": "contract",
        "temporary": "temporary",
        "intern": "internship",
        "internship": "internship",
    }
    employment_type = next((v for k, v in emp_map.items() if k in emp_raw), "") or inferred["employment_type"]

    return {
        "title": title[:180],
        "company": company[:180],
        "description": description[:MAX_JOB_DESCRIPTION_CHARS],
        "url": url,
        "location": location[:240],
        "work_arrangement": work_arrangement,
        "employment_type": employment_type,
        "compensation": _compensation_from_json_ld(posting) or inferred["compensation"],
        "posted_at": compact_text(posting.get("datePosted"), 64),
        "expires_at": compact_text(posting.get("validThrough"), 64),
        "requisition_id": requisition_id,
        "detail_source": detail_source,
        "is_snippet_only": is_snippet_only,
        "source": "ziprecruiter",
    }


def extract_ziprecruiter_detail(
    url: str,
    *,
    html_text: str | None = None,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch/parse ZipRecruiter detail page; never promotes card snippet to validated full detail."""
    try:
        if html_text is None:
            raw_bytes, final_url = _http_get_bytes(
                url,
                headers={"Accept": "text/html,application/xhtml+xml"},
                follow_redirects=True,
                cancel_check=cancel_check,
                url_validator=validator,
            )
            html_text = raw_bytes.decode("utf-8", errors="replace")
            url = final_url
        details = parse_ziprecruiter_detail(html_text, url)
        if details.get("_error") == "access_challenge":
            return _outcome("access_challenge", reason="ZipRecruiter presented an automated access challenge.")
        if details.get("is_snippet_only") or not is_useful_job_details(details):
            return _outcome("api_unavailable", details, "ZipRecruiter page only exposed snippet metadata.")
        return _outcome("ok", details)
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="ZipRecruiter reports this posting is no longer available.")
        if exc.code in {401, 403, 429}:
            return _outcome("access_challenge", reason=f"ZipRecruiter returned HTTP {exc.code}.")
        return _outcome("api_unavailable", reason=f"ZipRecruiter returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, OverflowError):
        return _outcome("api_unavailable", reason="ZipRecruiter detail page unavailable.")


# ---------------------------------------------------------------------------
# COV-05: JobAps Public-Sector Connector (Listing + Detail)
# ---------------------------------------------------------------------------

def canonicalize_jobaps_url(url: str, base_url: str = "https://jobapscloud.com/Dayton/") -> str | None:
    """Canonicalize JobAps open-requisition URL, preserving R1/R2/R3 and rejecting ClassSpecs."""
    if not isinstance(url, str) or not url.strip():
        return None
    joined = urllib.parse.urljoin(base_url, url.strip())
    if _CLASS_SPEC_RE.search(joined):
        return None
    try:
        parsed = urllib.parse.urlsplit(joined)
    except ValueError:
        return None
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
        return None
    host = (parsed.hostname or "").lower()
    if not (host == "jobapscloud.com" or host.endswith(".jobapscloud.com")):
        return None
    if "classspec" in parsed.path.lower() or "classspec" in parsed.query.lower():
        return None

    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    r1 = (params.get("R1") or params.get("r1") or [""])[0].strip()
    r2 = (params.get("R2") or params.get("r2") or [""])[0].strip()
    r3 = (params.get("R3") or params.get("r3") or [""])[0].strip()

    is_bulletin_path = bool(re.search(r"/(?:sup/bulpreview\.asp|bul/jobopps|jobopps|default\.asp)", parsed.path, re.I))
    if not (r1 or r2 or r3 or "/bul/" in parsed.path.lower() or "/jobopps" in parsed.path.lower()):
        return None
    if not (r1 and r2 and r3) and not is_bulletin_path:
        return None

    # Validate R1/R2/R3 tokens safely
    for token in (r1, r2, r3):
        if token and not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", token):
            return None

    retained = []
    if r1:
        retained.append(("R1", r1))
    if r2:
        retained.append(("R2", r2))
    if r3:
        retained.append(("R3", r3))
    query = urllib.parse.urlencode(retained)
    return urllib.parse.urlunsplit(("https", host, parsed.path, query, ""))


class _JobApsListingParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict[str, Any]] = []
        self._in_tr = False
        self._cells: list[str] = []
        self._in_td = False
        self._cell_parts: list[str] = []
        self._row_links: list[tuple[str, str]] = []
        self._active_href: str | None = None
        self._link_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        attr_map = dict(attrs)
        if lowered == "tr":
            self._in_tr = True
            self._cells = []
            self._row_links = []
        elif lowered in {"td", "th"} and self._in_tr:
            self._in_td = True
            self._cell_parts = []
        elif lowered == "a" and attr_map.get("href"):
            self._active_href = attr_map["href"]
            self._link_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._cell_parts.append(data)
        if self._active_href is not None:
            self._link_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered == "a" and self._active_href is not None:
            link_text = " ".join("".join(self._link_parts).split())
            self._row_links.append((self._active_href, link_text))
            if not self._in_tr:
                self._emit_link(self._active_href, link_text, [])
            self._active_href = None
            self._link_parts = []
        elif lowered in {"td", "th"} and self._in_td:
            self._cells.append(" ".join("".join(self._cell_parts).split()))
            self._in_td = False
            self._cell_parts = []
        elif lowered == "tr" and self._in_tr:
            for href, link_text in self._row_links:
                self._emit_link(href, link_text, self._cells)
            self._in_tr = False
            self._cells = []
            self._row_links = []

    def _emit_link(self, href: str, link_text: str, cells: list[str]) -> None:
        if _CLASS_SPEC_RE.search(href) or "class spec" in link_text.lower():
            return
        canonical = canonicalize_jobaps_url(href, self.base_url)
        if not canonical:
            return
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(canonical).query)
        req_parts = [params.get(k, [""])[0] for k in ("R1", "R2", "R3") if params.get(k, [""])[0]]
        if not req_parts:
            return
        req_id = "-".join(req_parts)
        title = compact_text(link_text, 180)
        if not title or title.lower() in {"apply", "view", "details", "job spec", "class spec"}:
            return

        closing_date = ""
        compensation = ""
        location = ""
        for cell in cells:
            if not compensation and "$" in cell:
                comp_m = re.search(r"\$[\d,]+(?:\.\d{2})?(?:\s*[-–—to]+\s*\$?[\d,]+(?:\.\d{2})?)?(?:\s*(?:/|per)\s*(?:yr|year|hr|hour|mo|month))?", cell, re.I)
                if comp_m:
                    compensation = comp_m.group(0)[:160]
            if not closing_date and re.search(r"(?:\d{1,2}/\d{1,2}/\d{2,4}|\bcontinuous\b|\bopen until filled\b)", cell, re.I):
                if "$" not in cell and cell != link_text:
                    closing_date = compact_text(cell, 64)
            if not location and re.search(r"\b(?:Dayton|Ohio|OH|Remote|Hybrid)\b", cell, re.I) and cell != link_text:
                location = compact_text(cell, 240)

        self.rows.append({
            "title": title,
            "url": canonical,
            "requisition_id": req_id,
            "closing_date": closing_date,
            "compensation": compensation,
            "location": location,
        })


def parse_jobaps_listing(html_text: str, base_url: str = "https://jobapscloud.com/Dayton/") -> list[dict[str, Any]]:
    """Parse active JobAps job opportunities, preserving R1/R2/R3 identity and rejecting ClassSpecs."""
    parser = _JobApsListingParser(base_url)
    parser.feed(html_text or "")
    parser.close()
    deduped: dict[str, dict[str, Any]] = {}
    for row in parser.rows:
        deduped.setdefault(row["url"], row)
    return list(deduped.values())


def parse_jobaps_detail(html_text: str, url: str) -> dict[str, Any]:
    """Parse one JobAps bulletin announcement page into structured job details."""
    raw_html = html_text or ""
    if _CLASS_SPEC_RE.search(url or ""):
        return {"_error": "stale"}
    lowered = raw_html.lower()
    if any(marker in lowered for marker in _ACCESS_CHALLENGE_TEXT):
        return {"_error": "access_challenge"}

    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url or "").query)
    req_parts = [params.get(k, [""])[0] for k in ("R1", "R2", "R3") if params.get(k, [""])[0]]
    requisition_id = "-".join(req_parts)

    tenant = ""
    path_parts = [p for p in urllib.parse.urlsplit(url or "").path.split("/") if p]
    if path_parts:
        tenant = path_parts[0]
    default_company = f"City of {tenant}" if tenant.lower() == "dayton" else (tenant or "Public Sector Employer")

    plain_body = plain_text(raw_html)
    title = ""
    for pat in (
        r"<h1[^>]*>(.*?)</h1>",
        r"<h2[^>]*>(.*?)</h2>",
        r'(?:Position\s*Title|Classification\s*Title|Job\s*Title|Title)\s*:?\s*</(?:td|th|dt|strong|b|span)>\s*<(?:td|dd|span|div)[^>]*>(.*?)</(?:td|dd|span|div)>',
    ):
        m = re.search(pat, raw_html, re.I | re.S)
        if m:
            candidate = compact_text(m.group(1), 180)
            if candidate and "jobaps" not in candidate.lower():
                title = candidate
                break
    if not title:
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.I | re.S)
        if title_m:
            title = compact_text(title_m.group(1), 180)

    def _field_value(label_regex: str, max_len: int = 160) -> str:
        m = re.search(
            rf"(?:{label_regex})\s*:?\s*</(?:td|th|dt|strong|b|span|label)>\s*<(?:td|dd|span|div)[^>]*>(.*?)</(?:td|dd|span|div)>",
            raw_html,
            re.I | re.S,
        )
        if m:
            return compact_text(m.group(1), max_len)
        m2 = re.search(rf"(?im)^(?:{label_regex})\s*:\s*([^\n]+)$", plain_body)
        return compact_text(m2.group(1), max_len) if m2 else ""

    company = _field_value(r"Department|Agency|Employer|Organization", 180) or default_company
    if tenant.lower() == "dayton" and "dayton" not in company.lower():
        company = f"City of Dayton - {company}"[:180]
    location = _field_value(r"Work\s*Location|Location|City", 240)
    if not location and tenant.lower() == "dayton":
        location = "Dayton, OH"
    compensation = _field_value(r"Salary|Pay\s*Range|Compensation|Rate", 160)
    closing_date = _field_value(r"Closing\s*Date|Filing\s*Deadline|Application\s*Deadline|Close\s*Date", 64)

    inferred = _metadata_from_text(f"{title}\n{location}\n{plain_body[:2500]}")
    return {
        "title": title[:180],
        "company": company[:180],
        "description": plain_body[:MAX_JOB_DESCRIPTION_CHARS],
        "url": url,
        "location": location[:240],
        "work_arrangement": inferred["work_arrangement"],
        "employment_type": inferred["employment_type"],
        "compensation": compensation or inferred["compensation"],
        "closing_date": closing_date,
        "expires_at": closing_date,
        "requisition_id": requisition_id,
        "source": "jobaps",
    }


def extract_jobaps_detail(
    url: str,
    *,
    html_text: str | None = None,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch and parse a JobAps open-requisition bulletin."""
    canonical = canonicalize_jobaps_url(url)
    if not canonical:
        return _outcome("stale", reason="JobAps URL is not an active job requisition.")
    try:
        if html_text is None:
            raw_bytes, final_url = _http_get_bytes(
                canonical,
                headers={"Accept": "text/html,application/xhtml+xml"},
                follow_redirects=True,
                cancel_check=cancel_check,
                url_validator=validator,
            )
            html_text = raw_bytes.decode("utf-8", errors="replace")
            canonical = canonicalize_jobaps_url(final_url) or canonical
        details = parse_jobaps_detail(html_text, canonical)
        if details.get("_error") == "access_challenge":
            return _outcome("access_challenge", reason="JobAps blocked automated reading.")
        if details.get("_error") == "stale":
            return _outcome("stale", reason="JobAps classification specs are not job openings.")
        if not is_useful_job_details(details):
            return _outcome("format_drift", details, "JobAps bulletin lacked required posting fields.")
        return _outcome("ok", details)
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="JobAps reports this bulletin is closed.")
        return _outcome("api_unavailable", reason=f"JobAps returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, OverflowError):
        return _outcome("api_unavailable", reason="JobAps detail page unavailable.")


# ---------------------------------------------------------------------------
# COV-14: API-First Extractors (Greenhouse, Ashby, SmartRecruiters, Workday)
# ---------------------------------------------------------------------------

def extract_greenhouse_detail(
    url: str,
    *,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch Greenhouse job detail JSON API before browser fallback."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return _outcome("format_drift", reason="Invalid Greenhouse URL.")
    segments = [urllib.parse.unquote(s) for s in parsed.path.split("/") if s]
    board = ""
    job_id = ""
    if len(segments) >= 3 and segments[1] == "jobs":
        board, job_id = segments[0], segments[2]
    elif len(segments) >= 1:
        gh_jid = urllib.parse.parse_qs(parsed.query).get("gh_jid", [""])[0]
        if gh_jid:
            board, job_id = segments[0], gh_jid
    if not board or not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", job_id):
        return _outcome("api_unavailable", reason="Greenhouse URL did not match board/job ID format.")

    api_url = (
        f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(board, safe='')}"
        f"/jobs/{urllib.parse.quote(job_id, safe='')}?questions=false"
    )
    try:
        raw_bytes, _ = _http_get_bytes(
            api_url,
            headers={"Accept": "application/json"},
            cancel_check=cancel_check,
            url_validator=validator,
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="Greenhouse reports this posting is no longer published.")
        return _outcome("api_unavailable", reason=f"Greenhouse API returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, UnicodeDecodeError, OverflowError):
        return _outcome("api_unavailable", reason="Greenhouse API unavailable.")

    if not isinstance(doc, dict):
        return _outcome("format_drift", reason="Greenhouse API returned an unexpected payload.")

    title = compact_text(doc.get("title"), 180)
    company = compact_text(doc.get("company_name"), 180) or _company_slug_to_name(board)[:180]
    location = compact_text((doc.get("location") or {}).get("name") if isinstance(doc.get("location"), dict) else doc.get("location"), 240)
    description = plain_text(doc.get("content"))[:MAX_JOB_DESCRIPTION_CHARS]
    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    details = {
        "title": title,
        "company": company,
        "description": description,
        "url": doc.get("absolute_url") if isinstance(doc.get("absolute_url"), str) and doc.get("absolute_url", "").startswith("https://") else url,
        "location": location,
        "work_arrangement": inferred["work_arrangement"],
        "employment_type": inferred["employment_type"],
        "compensation": inferred["compensation"],
        "posted_at": compact_text(doc.get("first_published") or doc.get("updated_at"), 64),
        "requisition_id": str(doc.get("requisition_id") or doc.get("internal_job_id") or doc.get("id") or job_id)[:80],
        "source": "greenhouse",
    }
    if not is_useful_job_details(details):
        return _outcome("format_drift", details, "Greenhouse API response omitted required fields.")
    return _outcome("ok", details)


def extract_ashby_detail(
    url: str,
    *,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch Ashby posting-api job-board JSON and match the target job."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return _outcome("format_drift", reason="Invalid Ashby URL.")
    segments = [urllib.parse.unquote(s) for s in parsed.path.split("/") if s]
    if segments and segments[-1].lower() == "application":
        segments = segments[:-1]
    if len(segments) < 2:
        return _outcome("api_unavailable", reason="Ashby URL did not contain board and posting ID.")
    board = segments[0]
    job_id = segments[-1]
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(board, safe='')}"
    try:
        raw_bytes, _ = _http_get_bytes(
            api_url,
            headers={"Accept": "application/json"},
            max_bytes=MAX_LARGE_BOARD_BYTES,
            cancel_check=cancel_check,
            url_validator=validator,
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="Ashby reports this job board is unavailable.")
        return _outcome("api_unavailable", reason=f"Ashby API returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, UnicodeDecodeError, OverflowError):
        return _outcome("api_unavailable", reason="Ashby API unavailable.")

    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, list):
        return _outcome("format_drift", reason="Ashby API returned unexpected schema.")

    matched = None
    norm_path = parsed.path.rstrip("/")
    for row in jobs:
        if not isinstance(row, dict):
            continue
        row_id = str(row.get("id") or "")
        row_url = str(row.get("jobUrl") or "")
        if row_id == job_id or (row_url and urllib.parse.urlsplit(row_url).path.rstrip("/") == norm_path):
            matched = row
            break
    if matched is None:
        return _outcome("api_unavailable", reason="Ashby posting not found in public board listing.")
    if matched.get("isListed") is False:
        return _outcome("stale", reason="Ashby reports this posting is unlisted.")

    title = compact_text(matched.get("title"), 180)
    location = compact_text(matched.get("location"), 240)
    description = (
        plain_text(matched.get("descriptionPlain"))
        or plain_text(matched.get("descriptionHtml"))
        or plain_text(matched.get("description"))
    )[:MAX_JOB_DESCRIPTION_CHARS]
    workplace = compact_text(matched.get("workplaceType"), 32).lower()
    arrangement = (
        "remote"
        if matched.get("isRemote") is True or workplace == "remote"
        else "hybrid"
        if workplace == "hybrid"
        else "on_site"
        if workplace in {"onsite", "on-site", "on_site"}
        else ""
    )
    emp_raw = compact_text(matched.get("employmentType"), 40).lower().replace("_", " ")
    emp_map = {"fulltime": "full_time", "full time": "full_time", "parttime": "part_time", "part time": "part_time", "contract": "contract", "intern": "internship"}
    employment_type = emp_map.get(emp_raw, "")
    comp = ""
    comp_obj = matched.get("compensation")
    if isinstance(comp_obj, dict):
        comp = compact_text(comp_obj.get("compensationTierSummary") or comp_obj.get("summary"), 160)
    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    details = {
        "title": title,
        "company": _company_slug_to_name(board)[:180],
        "description": description,
        "url": matched.get("jobUrl") if isinstance(matched.get("jobUrl"), str) and matched.get("jobUrl", "").startswith("https://") else url,
        "location": location,
        "work_arrangement": arrangement or inferred["work_arrangement"],
        "employment_type": employment_type or inferred["employment_type"],
        "compensation": comp or inferred["compensation"],
        "posted_at": compact_text(matched.get("publishedAt"), 64),
        "requisition_id": str(matched.get("id") or job_id)[:80],
        "source": "ashby",
    }
    if not is_useful_job_details(details):
        return _outcome("format_drift", details, "Ashby API posting omitted required fields.")
    return _outcome("ok", details)


def extract_smartrecruiters_detail(
    url: str,
    *,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch SmartRecruiters posting JSON before browser fallback."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return _outcome("format_drift", reason="Invalid SmartRecruiters URL.")
    segments = [urllib.parse.unquote(s) for s in parsed.path.split("/") if s]
    if len(segments) < 2:
        return _outcome("api_unavailable", reason="SmartRecruiters URL did not contain company and posting ID.")
    board = segments[0]
    posting_id = segments[1].split("-", 1)[0]
    if not re.fullmatch(r"[0-9]{1,30}", posting_id):
        return _outcome("api_unavailable", reason="SmartRecruiters posting ID is non-numeric.")

    api_url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(board, safe='')}/postings/{posting_id}"
    try:
        raw_bytes, _ = _http_get_bytes(
            api_url,
            headers={"Accept": "application/json"},
            cancel_check=cancel_check,
            url_validator=validator,
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="SmartRecruiters reports this posting is no longer published.")
        return _outcome("api_unavailable", reason=f"SmartRecruiters API returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, UnicodeDecodeError, OverflowError):
        return _outcome("api_unavailable", reason="SmartRecruiters API unavailable.")

    if not isinstance(doc, dict):
        return _outcome("format_drift", reason="SmartRecruiters API returned invalid schema.")
    if str(doc.get("status") or "").upper() in {"CANCELLED", "CLOSED", "FILLED", "ARCHIVED"}:
        return _outcome("stale", reason="SmartRecruiters reports this posting is closed.")

    title = compact_text(doc.get("name"), 180)
    company_obj = doc.get("company") if isinstance(doc.get("company"), dict) else {}
    company = compact_text(company_obj.get("name"), 180) or _company_slug_to_name(board)[:180]
    loc_obj = doc.get("location") if isinstance(doc.get("location"), dict) else {}
    loc_parts = [compact_text(loc_obj.get(k), 80) for k in ("city", "region", "country")]
    location = ", ".join(p for p in loc_parts if p)[:240]
    arrangement = "remote" if loc_obj.get("remote") is True else "hybrid" if loc_obj.get("hybrid") is True else ""

    sections = ((doc.get("jobAd") or {}).get("sections") or {}) if isinstance(doc.get("jobAd"), dict) else {}
    desc_parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key)
        if isinstance(sec, dict):
            sec_title = compact_text(sec.get("title"), 120)
            sec_text = plain_text(sec.get("text"))
            if sec_text:
                desc_parts.append(f"{sec_title}\n{sec_text}" if sec_title else sec_text)
    description = "\n\n".join(desc_parts)[:MAX_JOB_DESCRIPTION_CHARS]

    emp_label = ""
    if isinstance(doc.get("typeOfEmployment"), dict):
        emp_label = compact_text(doc["typeOfEmployment"].get("label"), 40).lower()
    emp_map = {"full-time": "full_time", "part-time": "part_time", "contract": "contract", "temporary": "temporary", "internship": "internship"}
    employment_type = emp_map.get(emp_label, "")
    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    details = {
        "title": title,
        "company": company,
        "description": description,
        "url": doc.get("postingUrl") if isinstance(doc.get("postingUrl"), str) and doc.get("postingUrl", "").startswith("https://") else url,
        "location": location,
        "work_arrangement": arrangement or inferred["work_arrangement"],
        "employment_type": employment_type or inferred["employment_type"],
        "compensation": inferred["compensation"],
        "posted_at": compact_text(doc.get("releasedDate"), 64),
        "requisition_id": str(doc.get("id") or posting_id)[:80],
        "source": "smartrecruiters",
    }
    if not is_useful_job_details(details):
        return _outcome("format_drift", details, "SmartRecruiters API omitted required fields.")
    return _outcome("ok", details)


def _parse_workday_url_parts(url: str) -> tuple[str, str, str, str] | None:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.wd[0-9]{1,3}\.myworkdayjobs\.com", host):
        return None
    tenant = host.split(".", 1)[0]
    segments = [s for s in parsed.path.split("/") if s]
    if "job" not in segments:
        return None
    idx = segments.index("job")
    if idx == 0:
        return None
    site = segments[idx - 1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", site):
        return None
    external_path = "/" + "/".join(segments[idx:])
    return host, tenant, site, external_path


def extract_workday_detail(
    url: str,
    *,
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Fetch Workday CXS posting JSON (`GET /wday/cxs/{tenant}/{site}{externalPath}`)."""
    parts = _parse_workday_url_parts(url)
    if not parts:
        return _outcome("api_unavailable", reason="Workday URL did not match CXS posting path.")
    host, tenant, site, external_path = parts
    api_url = f"https://{host}/wday/cxs/{tenant}/{site}{external_path}"
    try:
        raw_bytes, _ = _http_get_bytes(
            api_url,
            headers={"Accept": "application/json"},
            cancel_check=cancel_check,
            url_validator=validator,
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="Workday reports this posting is no longer active.")
        return _outcome("api_unavailable", reason=f"Workday CXS API returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, UnicodeDecodeError, OverflowError):
        return _outcome("api_unavailable", reason="Workday CXS API unavailable.")

    info = doc.get("jobPostingInfo") if isinstance(doc, dict) else None
    if not isinstance(info, dict):
        return _outcome("format_drift", reason="Workday CXS response omitted jobPostingInfo.")

    title = compact_text(info.get("title"), 180)
    org = doc.get("hiringOrganization") if isinstance(doc.get("hiringOrganization"), dict) else {}
    company = compact_text(org.get("name"), 180) or _company_slug_to_name(tenant)[:180]
    description = plain_text(info.get("jobDescription"))[:MAX_JOB_DESCRIPTION_CHARS]

    locations = [compact_text(info.get("location"), 120)]
    extra_locs = info.get("additionalLocations")
    if isinstance(extra_locs, list):
        locations.extend(compact_text(loc, 120) for loc in extra_locs[:8])
    location = "; ".join(dict.fromkeys(loc for loc in locations if loc))[:240]

    remote_type = compact_text(info.get("remoteType"), 40).lower()
    arrangement = (
        "remote"
        if "remote" in remote_type
        else "hybrid"
        if "hybrid" in remote_type
        else "on_site"
        if any(tok in remote_type for tok in ("on-site", "onsite", "on site"))
        else ""
    )
    time_type = compact_text(info.get("timeType"), 40).lower()
    employment_type = "full_time" if "full" in time_type else "part_time" if "part" in time_type else ""
    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    details = {
        "title": title,
        "company": company,
        "description": description,
        "url": info.get("externalUrl") if isinstance(info.get("externalUrl"), str) and info.get("externalUrl", "").startswith("https://") else url,
        "location": location,
        "work_arrangement": arrangement or inferred["work_arrangement"],
        "employment_type": employment_type or inferred["employment_type"],
        "compensation": inferred["compensation"],
        "posted_at": compact_text(info.get("startDate") or info.get("postedOn"), 64),
        "expires_at": compact_text(info.get("endDate"), 64),
        "requisition_id": compact_text(info.get("jobReqId") or info.get("id"), 80),
        "source": "workday",
    }
    if not is_useful_job_details(details):
        return _outcome("format_drift", details, "Workday CXS response omitted required fields.")
    return _outcome("ok", details)


# ---------------------------------------------------------------------------
# COV-06: USAJOBS Search Payload & Detail Extractor
# ---------------------------------------------------------------------------

def parse_usajobs_search_item(item: dict, *, fallback_url: str = "") -> dict[str, Any]:
    """Convert one USAJOBS SearchResultItem (`MatchedObjectDescriptor`) into structured details."""
    desc = item.get("MatchedObjectDescriptor") if isinstance(item.get("MatchedObjectDescriptor"), dict) else item
    if not isinstance(desc, dict):
        return {}

    user_area = desc.get("UserArea") if isinstance(desc.get("UserArea"), dict) else {}
    area_details = user_area.get("Details") if isinstance(user_area.get("Details"), dict) else {}

    title = compact_text(desc.get("PositionTitle"), 180)
    org = compact_text(desc.get("OrganizationName"), 120)
    dept = compact_text(desc.get("DepartmentName"), 120)
    company = f"{dept} - {org}"[:180] if dept and org and dept.casefold() != org.casefold() else (org or dept or "U.S. Federal Government")

    url = compact_text(desc.get("PositionURI"), 1024) or fallback_url
    loc_display = compact_text(desc.get("PositionLocationDisplay"), 240)
    if not loc_display and isinstance(desc.get("PositionLocation"), list):
        locs = []
        for entry in desc["PositionLocation"][:6]:
            if isinstance(entry, dict):
                locs.append(compact_text(entry.get("LocationName") or entry.get("CityName"), 100))
        loc_display = "; ".join(loc for loc in locs if loc)[:240]

    # Remote vs. Telework distinction (COV-06)
    remote_indicator = area_details.get("RemoteIndicator")
    telework_eligible = area_details.get("TeleworkEligible")
    if remote_indicator is True:
        work_arrangement = "remote"
        telework_note = "Remote job (location-independent)"
    elif telework_eligible is True:
        work_arrangement = "hybrid"
        telework_note = "Telework eligible (on-site reporting required)"
    else:
        work_arrangement = ""
        telework_note = ""

    # Salary formatting
    compensation = ""
    remun = desc.get("PositionRemuneration")
    if isinstance(remun, list) and remun and isinstance(remun[0], dict):
        r0 = remun[0]
        min_r = compact_text(r0.get("MinimumRange"), 32)
        max_r = compact_text(r0.get("MaximumRange"), 32)
        interval = compact_text(r0.get("RateIntervalCode"), 32)
        if min_r or max_r:
            span = f"${min_r}–${max_r}" if min_r and max_r and min_r != max_r else f"${min_r or max_r}"
            compensation = f"{span} {interval}".strip()[:160]

    # Grades, hiring path, clearance, citizenship
    low_grade = compact_text(area_details.get("LowGrade"), 16)
    high_grade = compact_text(area_details.get("HighGrade"), 16)
    grade_str = f"GS-{low_grade}/{high_grade}" if low_grade and high_grade else (f"GS-{low_grade or high_grade}" if (low_grade or high_grade) else "")

    hiring_paths = area_details.get("HiringPath")
    hiring_path_list = [compact_text(hp, 40) for hp in hiring_paths if compact_text(hp, 40)] if isinstance(hiring_paths, list) else []
    who_may_apply = compact_text((area_details.get("WhoMayApply") or {}).get("Name") if isinstance(area_details.get("WhoMayApply"), dict) else area_details.get("WhoMayApply"), 120)
    clearance = compact_text(area_details.get("SecurityClearance"), 120)
    citizenship = compact_text(area_details.get("CitizenshipRequired") or area_details.get("KeyRequirements"), 160)

    # Employment type
    schedule = desc.get("PositionSchedule")
    emp_type = ""
    if isinstance(schedule, list) and schedule and isinstance(schedule[0], dict):
        sname = compact_text(schedule[0].get("Name"), 40).lower()
        if "full" in sname:
            emp_type = "full_time"
        elif "part" in sname:
            emp_type = "part_time"

    # Full announcement text
    text_sections = []
    for label, val in (
        ("Summary", area_details.get("JobSummary")),
        ("Major Duties", area_details.get("MajorDuties")),
        ("Qualifications", desc.get("QualificationSummary")),
        ("Education", area_details.get("Education")),
        ("Requirements", area_details.get("Requirements")),
    ):
        txt = plain_text(val)
        if txt:
            text_sections.append(f"{label}\n{txt}")
    meta_lines = []
    if grade_str:
        meta_lines.append(f"Pay Plan/Grade: {grade_str}")
    if hiring_path_list:
        meta_lines.append(f"Hiring Path: {', '.join(hiring_path_list)}")
    elif who_may_apply:
        meta_lines.append(f"Who May Apply: {who_may_apply}")
    if clearance:
        meta_lines.append(f"Security Clearance: {clearance}")
    if citizenship:
        meta_lines.append(f"Citizenship: {citizenship}")
    if telework_note:
        meta_lines.append(f"Work Arrangement: {telework_note}")
    if meta_lines:
        text_sections.append("\n".join(meta_lines))

    description = "\n\n".join(text_sections)[:MAX_JOB_DESCRIPTION_CHARS]
    return {
        "title": title,
        "company": company,
        "description": description,
        "url": url,
        "location": loc_display,
        "work_arrangement": work_arrangement,
        "employment_type": emp_type,
        "compensation": compensation,
        "posted_at": compact_text(desc.get("PublicationStartDate") or desc.get("PositionStartDate"), 64),
        "expires_at": compact_text(desc.get("ApplicationCloseDate") or desc.get("PositionEndDate"), 64),
        "closing_date": compact_text(desc.get("ApplicationCloseDate") or desc.get("PositionEndDate"), 64),
        "requisition_id": compact_text(desc.get("PositionID") or item.get("MatchedObjectId"), 80),
        "agency": org,
        "department": dept,
        "grade": grade_str,
        "hiring_paths": hiring_path_list,
        "clearance": clearance,
        "citizenship": citizenship,
        "remote_indicator": bool(remote_indicator is True),
        "telework_eligible": bool(telework_eligible is True),
        "source": "usajobs",
    }


def extract_usajobs_detail(
    url: str,
    *,
    api_key: str = "",
    user_agent: str = "",
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Query USAJOBS API by control number when credentials are provided."""
    match = re.search(r"/(?:job|ViewDetails)/([0-9]{5,15})", url or "", re.I)
    if not match or not api_key or not user_agent:
        return _outcome("api_unavailable", reason="USAJOBS API credentials or control number unavailable.")
    control_number = match.group(1)
    api_url = f"https://data.usajobs.gov/api/search?Keyword={urllib.parse.quote(control_number)}"
    try:
        raw_bytes, _ = _http_get_bytes(
            api_url,
            headers={
                "Accept": "application/json",
                "Authorization-Key": api_key,
                "User-Agent": user_agent,
            },
            cancel_check=cancel_check,
            url_validator=validator,
        )
        doc = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return _outcome("stale", reason="USAJOBS reports this announcement is unavailable.")
        return _outcome("api_unavailable", reason=f"USAJOBS API returned HTTP {exc.code}.")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError, UnicodeDecodeError, OverflowError):
        return _outcome("api_unavailable", reason="USAJOBS API unavailable.")

    items = ((doc.get("SearchResult") or {}).get("SearchResultItems") or []) if isinstance(doc, dict) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        desc = item.get("MatchedObjectDescriptor") or {}
        pos_uri = str(desc.get("PositionURI") or "")
        pos_id = str(desc.get("PositionID") or item.get("MatchedObjectId") or "")
        if control_number in pos_uri or control_number == pos_id:
            details = parse_usajobs_search_item(item, fallback_url=url)
            if is_useful_job_details(details):
                return _outcome("ok", details)
    return _outcome("api_unavailable", reason="USAJOBS API did not return matching full details.")


# ---------------------------------------------------------------------------
# COV-08 / COV-14: Partner / Generic HTML JSON-LD & Meta Extractor
# ---------------------------------------------------------------------------

def extract_partner_meta_or_jsonld(html_text: str, url: str) -> dict[str, Any]:
    """Extract Schema.org JobPosting JSON-LD or OpenGraph/meta tags from partner/manual URLs."""
    raw_html = html_text or ""
    lowered = raw_html.lower()
    if any(marker in lowered for marker in _ACCESS_CHALLENGE_TEXT):
        return _outcome("access_challenge", reason="The site requires login or automated-access verification.")

    postings = _extract_json_ld_postings(raw_html)
    posting = postings[0] if postings else {}
    if posting and structured_posting_expired(posting, url):
        return _outcome("stale", reason="The posting's explicit expiration timestamp has passed.")

    meta = _extract_meta_tags(raw_html)
    title = compact_text(posting.get("title"), 180)
    if not title:
        h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, re.I | re.S)
        title = compact_text(h1_m.group(1) if h1_m else meta.get("og:title") or meta.get("title") or "", 180)

    company = compact_text(posting.get("hiringOrganization"), 180) or compact_text(meta.get("og:site_name"), 180)
    location = _location_from_json_ld(posting)

    json_desc = plain_text(posting.get("description"))
    meta_desc = plain_text(meta.get("og:description") or meta.get("description") or "")
    description = (json_desc if len(json_desc) >= len(meta_desc) else meta_desc)[:MAX_JOB_DESCRIPTION_CHARS]
    is_snippet_only = len(json_desc) < 80

    inferred = _metadata_from_text(f"{title}\n{location}\n{description[:2500]}")
    loc_type = compact_text(posting.get("jobLocationType"), 40).lower()
    work_arrangement = "remote" if ("telecommute" in loc_type or "remote" in loc_type) else inferred["work_arrangement"]

    hostname = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    details = {
        "title": title,
        "company": company,
        "description": description,
        "url": url,
        "location": location,
        "work_arrangement": work_arrangement,
        "employment_type": inferred["employment_type"],
        "compensation": _compensation_from_json_ld(posting) or inferred["compensation"],
        "posted_at": compact_text(posting.get("datePosted"), 64),
        "expires_at": compact_text(posting.get("validThrough"), 64),
        "is_snippet_only": is_snippet_only,
        "source": hostname or "unknown",
    }
    if is_snippet_only:
        return _outcome("format_drift", details, "Partner page exposed only snippet metadata; full details required.")
    if not is_useful_job_details(details):
        return _outcome("format_drift", details, "Partner page exposed only partial metadata; manual completion needed.")
    return _outcome("ok", details)


# ---------------------------------------------------------------------------
# Unified API-First Dispatcher (for searcher.inspect_job_posting)
# ---------------------------------------------------------------------------

def extract_ats_detail(
    url: str,
    *,
    provider: str = "",
    cancel_check: Callable[[], None] | None = None,
    validator: Callable[[str], tuple[bool, str]] | None = None,
    credentials: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Dispatch API-first detail extraction, returning 'api_unavailable' when Playwright is needed."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    prov = provider.lower().strip()
    if not prov:
        if host.endswith("greenhouse.io"):
            prov = "greenhouse"
        elif host in {"jobs.ashbyhq.com", "ashbyhq.com"}:
            prov = "ashby"
        elif host == "jobs.smartrecruiters.com":
            prov = "smartrecruiters"
        elif host.endswith(".myworkdayjobs.com"):
            prov = "workday"
        elif host == "employment.udayton.edu":
            prov = "udayton"
        elif host == "jobapscloud.com" or host.endswith(".jobapscloud.com"):
            prov = "jobaps"
        elif host in {"www.ziprecruiter.com", "ziprecruiter.com"}:
            prov = "ziprecruiter"
        elif host == "usajobs.gov" or host.endswith(".usajobs.gov"):
            prov = "usajobs"

    if prov == "greenhouse":
        return extract_greenhouse_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "ashby":
        return extract_ashby_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "smartrecruiters":
        return extract_smartrecruiters_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "workday":
        return extract_workday_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "udayton":
        return extract_udayton_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "jobaps":
        return extract_jobaps_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "ziprecruiter":
        return extract_ziprecruiter_detail(url, cancel_check=cancel_check, validator=validator)
    if prov == "usajobs":
        creds = credentials or {}
        return extract_usajobs_detail(
            url,
            api_key=creds.get("usajobs_api_key", ""),
            user_agent=creds.get("usajobs_user_agent", ""),
            cancel_check=cancel_check,
            validator=validator,
        )
    return _outcome("api_unavailable", reason="No direct API extractor for provider.")
