"""Privacy-safe persistence for job-source health notices."""

import json
import re
import sqlite3
from datetime import date
from search_review import review_from_health, sanitize_review


ALLOWED_PROVIDERS = frozenset({
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "weworkremotely",
    "jobicy",
    "udayton",
    "ziprecruiter",
    "remotive",
    "arbeitnow",
    "himalayas",
    "themuse",
    "workday",
    "jobaps",
    "usajobs",
    "adzuna",
    "serpapi",
    "brave",
    "manual",
})
ALLOWED_CODES = frozenset({
    "url_format_drift",
    "content_format_drift",
    "access_challenge",
    "provider_error",
    "stale_postings",
    "partial_results",
    "search_review",
})
INFORMATIONAL_CODES = frozenset({"stale_postings", "partial_results", "search_review"})
MAX_COUNTER_VALUE = 1_000_000
MAX_ALERTS_PER_RUN = 20
MAX_HISTORY_RECORDS = 500
DEFAULT_HISTORY_LIMIT = 100
MAX_HISTORY_LIMIT = 500
MAX_REPORT_GROUPS = 16
MAX_COVERAGE_PROVIDERS = 25

REPORTABLE_CODES = frozenset({
    "url_format_drift",
    "content_format_drift",
    "access_challenge",
    "provider_error",
})

SCORING_STAGE_COUNTERS = (
    "hard_filtered",
    "below_minimum",
    "scoring_errors",
    "deterministic_scored",
    "dedup_merged",
    "uncertain_duplicates",
)

DIRECT_COUNTERS = (
    "raw_candidates",
    "valid_discovered",
    "new_candidates",
    "accepted",
    "rejected",
    "skipped_active",
    "skipped_archived",
    "skipped_suppressed",
    "api_fallbacks",
    "source_attempts",
    "source_failures",
    "source_unusable",
    "source_empty",
    "source_fallbacks",
    "coverage_pages_read", "coverage_cached_pages", "coverage_http_attempts",
    "coverage_snapshots_read", "coverage_rows_read", "coverage_queries_with_total",
    "coverage_advertised_rows", "coverage_unlisted_rows", "coverage_role_excluded",
    "coverage_location_excluded", "coverage_location_unknown", "coverage_metadata_matches",
    "coverage_duplicate_candidates", "coverage_detail_cap_excluded",
    "coverage_complete_boards", "coverage_failed_boards",
    *SCORING_STAGE_COUNTERS,
)
REJECTION_COUNTERS = (
    "stale",
    "format_drift",
    "access_challenge",
    "embedded_content",
    "provider_error",
    "query_mismatch", "eligibility_unknown",
)
PARTIAL_COUNTERS = ("oversized_responses", "candidate_limit_hits", "timeouts", "planning_limits",
                    "catalog_page_limits", "catalog_request_limits", "catalog_term_limits",
                    "unknown_location_limit", "managed_page_limits")
STORED_COUNTERS = DIRECT_COUNTERS + REJECTION_COUNTERS + PARTIAL_COUNTERS + (
    "search_errors",
    "candidate_budget_exhausted",
)
REPORT_COUNTERS = (
    "raw_candidates",
    "valid_discovered",
    "new_candidates",
    "accepted",
    "rejected",
    "api_fallbacks",
    "format_drift",
    "access_challenge",
    "embedded_content",
    "provider_error",
    "timeouts",
    "search_errors",
)

_SAFE_BUILD_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_ISO_DAY_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _bounded_counter(value: object) -> int:
    """Convert an aggregate to a bounded, non-negative integer."""
    try:
        numeric = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAX_COUNTER_VALUE, numeric))


def safe_provider_counters(health: dict | None) -> dict[str, int]:
    """Select only aggregate counters that cannot reveal search or job data."""
    health = health if isinstance(health, dict) else {}
    reasons = health.get("rejection_reasons")
    reasons = reasons if isinstance(reasons, dict) else {}
    partial = health.get("partial_results")
    partial = partial if isinstance(partial, dict) else {}

    counters = {name: _bounded_counter(health.get(name)) for name in DIRECT_COUNTERS}
    counters.update({name: _bounded_counter(reasons.get(name)) for name in REJECTION_COUNTERS})
    counters.update({name: _bounded_counter(partial.get(name)) for name in PARTIAL_COUNTERS})
    errors = health.get("errors")
    counters["search_errors"] = _bounded_counter(len(errors) if isinstance(errors, list) else 0)
    counters["candidate_budget_exhausted"] = int(bool(health.get("candidate_budget_exhausted")))
    return counters


def build_coverage_summary(snapshot: dict | None) -> dict:
    """Build a compact, privacy-safe coverage & scoring summary bounded for result_json."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    health_by_provider = snapshot.get("provider_health")
    if not isinstance(health_by_provider, dict):
        # Also allow passing provider_health directly if keys look like allowlisted providers.
        if any(isinstance(k, str) and k.lower() in ALLOWED_PROVIDERS for k in snapshot):
            health_by_provider = snapshot
        else:
            health_by_provider = {}

    run_counts = snapshot.get("counts")
    run_counts = run_counts if isinstance(run_counts, dict) else {}

    providers_summary: dict[str, dict[str, int | bool]] = {}
    totals = {
        "active_providers": 0,
        "pages_read": 0,
        "rows_read": 0,
        "advertised_rows": 0,
        "role_excluded": 0,
        "location_excluded": 0,
        "accepted": 0,
        "dedup_merged": 0,
        "uncertain_duplicates": 0,
        "hard_filtered": 0,
        "below_minimum": 0,
        "scoring_errors": 0,
        "deterministic_scored": 0,
        "source_failures": 0,
        "capped_providers": 0,
    }

    for raw_provider in sorted(health_by_provider):
        if len(providers_summary) >= MAX_COVERAGE_PROVIDERS:
            break
        if not isinstance(raw_provider, str):
            continue
        provider = raw_provider.strip().lower()
        if provider not in ALLOWED_PROVIDERS:
            continue
        counters = safe_provider_counters(health_by_provider.get(raw_provider))
        capped = bool(
            counters["candidate_budget_exhausted"]
            or counters["candidate_limit_hits"]
            or counters["catalog_page_limits"]
            or counters["catalog_request_limits"]
            or counters["managed_page_limits"]
            or counters["coverage_detail_cap_excluded"]
        )
        entry = {
            "pages_read": counters["coverage_pages_read"],
            "rows_read": counters["coverage_rows_read"],
            "advertised_rows": counters["coverage_advertised_rows"],
            "role_excluded": counters["coverage_role_excluded"],
            "location_excluded": counters["coverage_location_excluded"],
            "accepted": counters["accepted"],
            "dedup_merged": counters["dedup_merged"],
            "uncertain_duplicates": counters["uncertain_duplicates"],
            "hard_filtered": counters["hard_filtered"],
            "below_minimum": counters["below_minimum"],
            "scoring_errors": counters["scoring_errors"],
            "deterministic_scored": counters["deterministic_scored"],
            "failed_boards": counters["coverage_failed_boards"],
            "source_failures": counters["source_failures"],
            "capped": capped,
        }
        has_activity = (
            counters["source_attempts"] > 0
            or counters["coverage_snapshots_read"] > 0
            or capped
            or any(v > 0 for k, v in entry.items() if k != "capped")
        )
        if not has_activity:
            continue
        providers_summary[provider] = entry
        totals["active_providers"] += 1
        for key in (
            "pages_read",
            "rows_read",
            "advertised_rows",
            "role_excluded",
            "location_excluded",
            "accepted",
            "dedup_merged",
            "uncertain_duplicates",
            "hard_filtered",
            "below_minimum",
            "scoring_errors",
            "deterministic_scored",
            "source_failures",
        ):
            totals[key] = min(MAX_COUNTER_VALUE, totals[key] + int(entry[key]))
        if capped:
            totals["capped_providers"] += 1

    # Incorporate run-level scoring/dedup counts if caller passed them outside provider_health.
    for key in SCORING_STAGE_COUNTERS:
        if key in run_counts and totals[key] == 0:
            totals[key] = _bounded_counter(run_counts.get(key))

    return {
        "providers": providers_summary,
        "totals": totals,
    }


def diagnostic_records(search_result):
    """Keep review records separate from aggregate-only maintainer notices."""
    alerts = search_result.get('provider_alerts', [])
    health = search_result.get('provider_health', {})
    if not isinstance(alerts, list) or not isinstance(health, dict):
        return []
    records = []
    for alert in alerts[:MAX_ALERTS_PER_RUN]:
        if not isinstance(alert, dict):
            continue
        provider, code = alert.get('provider'), alert.get('code')
        if not isinstance(provider, str) or not isinstance(code, str):
            continue
        provider, code = provider.lower(), code.lower()
        if provider in ALLOWED_PROVIDERS and code in ALLOWED_CODES and code != 'search_review':
            records.append((provider, code, safe_provider_counters(health.get(provider))))
    for provider in sorted(ALLOWED_PROVIDERS):
        review = review_from_health(health.get(provider))
        if review is not None:
            counters = safe_provider_counters(health.get(provider))
            counters['search_review'] = review
            records.append((provider, 'search_review', counters))
    return records


def persist_source_diagnostics(
    connection: sqlite3.Connection,
    search_result: dict | None,
    recorded_at: str,
) -> int:
    """Persist allowlisted notices and aggregates, then enforce local retention."""
    if not isinstance(search_result, dict):
        return 0
    alerts = search_result.get("provider_alerts")
    health_by_provider = search_result.get("provider_health")
    if not isinstance(alerts, list) or not isinstance(health_by_provider, dict):
        return 0

    inserted = 0
    for provider, code, counters in diagnostic_records(search_result):
        connection.execute(
            """
            INSERT INTO source_diagnostics (recorded_at, provider, diagnostic_code, counters_json)
            VALUES (?, ?, ?, ?)
            """,
            (recorded_at, provider, code, json.dumps(counters, sort_keys=True, separators=(",", ":"))),
        )
        inserted += 1

    if inserted:
        connection.execute(
            """
            DELETE FROM source_diagnostics
            WHERE id NOT IN (
                SELECT id FROM source_diagnostics
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
            )
            """,
            (MAX_HISTORY_RECORDS,),
        )
    return inserted


def list_source_diagnostics(connection: sqlite3.Connection, limit: int = DEFAULT_HISTORY_LIMIT) -> dict:
    """Return recent minimized diagnostics without raw errors or source messages."""
    safe_limit = max(1, min(MAX_HISTORY_LIMIT, int(limit)))
    count = connection.execute("SELECT COUNT(*) FROM source_diagnostics").fetchone()[0]
    rows = connection.execute(
        """
        SELECT id, recorded_at, provider, diagnostic_code, counters_json
        FROM source_diagnostics
        ORDER BY recorded_at DESC, id DESC
        LIMIT ?
        """,
        (safe_limit,),
    ).fetchall()
    items = []
    for row in rows:
        try:
            stored = json.loads(row["counters_json"])
        except (json.JSONDecodeError, TypeError):
            stored = {}
        stored = stored if isinstance(stored, dict) else {}
        counters = {name: _bounded_counter(stored.get(name)) for name in STORED_COUNTERS}
        counters["candidate_budget_exhausted"] = int(bool(counters["candidate_budget_exhausted"]))
        items.append({
            "id": row["id"],
            "recorded_at": row["recorded_at"],
            "provider": row["provider"],
            "code": row["diagnostic_code"],
            "level": "note" if row["diagnostic_code"] in INFORMATIONAL_CODES else "attention",
            "counters": counters,
        })
        review = sanitize_review(stored.get('search_review'))
        if row['diagnostic_code'] == 'search_review' and review is not None:
            items[-1]['search_review'] = review
    return {"count": count, "items": items}


def _safe_day(value: object) -> str:
    match = _ISO_DAY_PATTERN.match(str(value or ""))
    if not match:
        return "unknown"
    try:
        return date.fromisoformat(match.group(1)).isoformat()
    except ValueError:
        return "unknown"


def build_maintainer_report(
    history: dict | None,
    application_build: str,
    generated_on: str,
) -> dict:
    """Aggregate only allowlisted local diagnostics for an explicit user-reviewed report."""
    items = history.get("items") if isinstance(history, dict) else []
    items = items if isinstance(items, list) else []
    groups: dict[tuple[str, str], dict] = {}

    for item in items:
        if not isinstance(item, dict):
            continue
        provider = str(item.get("provider") or "").lower()
        code = str(item.get("code") or "").lower()
        if provider not in ALLOWED_PROVIDERS or code not in REPORTABLE_CODES:
            continue
        recorded_at = str(item.get("recorded_at") or "")
        observed_on = _safe_day(recorded_at)
        stored = item.get("counters")
        stored = stored if isinstance(stored, dict) else {}
        counters = {name: _bounded_counter(stored.get(name)) for name in REPORT_COUNTERS}
        key = (provider, code)
        group = groups.setdefault(key, {
            "provider": provider,
            "code": code,
            "occurrences": 0,
            "first_seen_on": observed_on,
            "last_seen_on": observed_on,
            "latest_counters": counters,
            "_latest_recorded_at": recorded_at,
        })
        group["occurrences"] = min(MAX_HISTORY_RECORDS, group["occurrences"] + 1)
        known_days = [day for day in (group["first_seen_on"], observed_on) if day != "unknown"]
        group["first_seen_on"] = min(known_days) if known_days else "unknown"
        known_days = [day for day in (group["last_seen_on"], observed_on) if day != "unknown"]
        group["last_seen_on"] = max(known_days) if known_days else "unknown"
        if recorded_at >= group["_latest_recorded_at"]:
            group["_latest_recorded_at"] = recorded_at
            group["latest_counters"] = counters

    report_groups = sorted(
        groups.values(),
        key=lambda group: (-group["occurrences"], group["provider"], group["code"]),
    )[:MAX_REPORT_GROUPS]
    for group in report_groups:
        group.pop("_latest_recorded_at", None)

    normalized_build = str(application_build or "")
    safe_build = normalized_build if _SAFE_BUILD_PATTERN.fullmatch(normalized_build) else "unknown"
    return {
        "report_version": 1,
        "application_build": safe_build,
        "generated_on": _safe_day(generated_on),
        "reportable_event_count": sum(group["occurrences"] for group in report_groups),
        "repeated_group_count": sum(1 for group in report_groups if group["occurrences"] > 1),
        "diagnostic_groups": report_groups,
        "privacy": {
            "included": [
                "application build",
                "calendar dates",
                "allowlisted provider and diagnostic codes",
                "occurrence counts",
                "bounded aggregate source counters",
            ],
            "excluded": [
                "profile and resume content",
                "API keys and credentials",
                "search terms and locations",
                "job URLs, titles, employers, and descriptions",
                "application history and generated materials",
                "raw errors and browsing details",
            ],
        },
    }


def format_maintainer_report(report: dict) -> str:
    """Render a compact report that users can review before sharing with maintainers."""
    lines = [
        "## CareerTrellis source diagnostic report",
        "",
        f"- Report format: {int(report.get('report_version') or 1)}",
        f"- Application build: {report.get('application_build') or 'unknown'}",
        f"- Generated on: {report.get('generated_on') or 'unknown'}",
        f"- Reportable events: {int(report.get('reportable_event_count') or 0)}",
        f"- Repeated provider/code groups: {int(report.get('repeated_group_count') or 0)}",
        "",
        "### Sanitized diagnostic groups",
        "",
    ]
    for group in report.get("diagnostic_groups") or []:
        repeated = " (repeated)" if int(group.get("occurrences") or 0) > 1 else ""
        lines.append(
            f"- `{group.get('provider')}` / `{group.get('code')}`: "
            f"{int(group.get('occurrences') or 0)} occurrence(s){repeated}; "
            f"observed {group.get('first_seen_on')} through {group.get('last_seen_on')}"
        )
        counters = group.get("latest_counters") if isinstance(group.get("latest_counters"), dict) else {}
        values = [
            f"{name}={_bounded_counter(counters.get(name))}"
            for name in REPORT_COUNTERS
            if _bounded_counter(counters.get(name)) > 0
        ]
        lines.append(f"  - Latest bounded counters: {', '.join(values) if values else 'none recorded'}")

    lines.extend([
        "",
        "### Privacy review",
        "",
        "This report was generated from CareerTrellis's minimized local source-diagnostic history.",
        "It excludes profile/resume content, credentials, searches, locations, job and application data, URLs, raw errors, and browsing details.",
        "Nothing is submitted automatically; the user reviewed this text before sharing it.",
    ])
    return "\n".join(lines)
