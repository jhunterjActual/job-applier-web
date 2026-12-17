"""Curated extended employer ATS registry and validated override loader (COV-04).

Keeps discovery_sources.CATALOG untouched while expanding coverage across US tech,
Dayton/Ohio regional, aerospace/defense, healthcare, and remote-first employers.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

import config

ALLOWED_ATS_PROVIDERS = frozenset({"greenhouse", "lever", "ashby", "smartrecruiters", "workday"})
_BOARD_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_WORKDAY_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}\.wd[0-9]{1,3}\.myworkdayjobs\.com$")
_WORKDAY_SITE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_CATEGORY_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
_MAX_OVERRIDE_BYTES = 512 * 1024
_MAX_OVERRIDE_ENTRIES = 200


# Distinct from discovery_sources.CATALOG (which remains locked at 15 boards).
# Each entry is validated at import/load time and carries optional region/category metadata.
EXTENDED_EMPLOYER_BOARDS: tuple[dict[str, str], ...] = (
    # --- US Technology & Cloud / AI / Data ---
    {"provider": "greenhouse", "board": "anthropic", "label": "Anthropic", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "databricks", "label": "Databricks", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "cloudflare", "label": "Cloudflare", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "figma", "label": "Figma", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "stripe", "label": "Stripe", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "airbnb", "label": "Airbnb", "category": "tech", "region": "us"},
    {"provider": "greenhouse", "board": "discord", "label": "Discord", "category": "tech", "region": "remote"},
    {"provider": "greenhouse", "board": "gitlab", "label": "GitLab", "category": "tech", "region": "remote"},
    {"provider": "ashby", "board": "openai", "label": "OpenAI", "category": "tech", "region": "us"},
    {"provider": "ashby", "board": "ramp", "label": "Ramp", "category": "tech", "region": "us"},
    {"provider": "ashby", "board": "linear", "label": "Linear", "category": "tech", "region": "remote"},
    {"provider": "ashby", "board": "notion", "label": "Notion", "category": "tech", "region": "us"},
    {"provider": "lever", "board": "palantir", "label": "Palantir", "category": "tech", "region": "us"},
    {"provider": "lever", "board": "spotify", "label": "Spotify", "category": "tech", "region": "remote"},
    # --- Remote-First & Enterprise Tech ---
    {"provider": "greenhouse", "board": "elastic", "label": "Elastic", "category": "remote", "region": "remote"},
    {"provider": "greenhouse", "board": "canonical", "label": "Canonical", "category": "remote", "region": "remote"},
    {"provider": "greenhouse", "board": "wikimedia", "label": "Wikimedia Foundation", "category": "remote", "region": "remote"},
    {"provider": "smartrecruiters", "board": "Visa", "label": "Visa", "category": "tech", "region": "us"},
    {"provider": "smartrecruiters", "board": "ServiceNow", "label": "ServiceNow", "category": "tech", "region": "us"},
    # --- Dayton / Ohio Regional & Aerospace / Defense ---
    {"provider": "greenhouse", "board": "andurilindustries", "label": "Anduril Industries", "category": "defense", "region": "us_ohio"},
    {"provider": "greenhouse", "board": "shieldai", "label": "Shield AI", "category": "defense", "region": "us"},
    {"provider": "smartrecruiters", "board": "Leidos", "label": "Leidos", "category": "defense", "region": "us_ohio"},
    {
        "provider": "workday",
        "board": "leidos",
        "host": "leidos.wd5.myworkdayjobs.com",
        "site": "External",
        "label": "Leidos (Workday)",
        "category": "defense",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "boozallen",
        "host": "boozallen.wd1.myworkdayjobs.com",
        "site": "BOOZ_ALLEN_JOBS",
        "label": "Booz Allen Hamilton",
        "category": "defense",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "saic",
        "host": "saic.wd1.myworkdayjobs.com",
        "site": "SAIC_Careers",
        "label": "SAIC",
        "category": "defense",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "relx",
        "host": "relx.wd3.myworkdayjobs.com",
        "site": "relx",
        "label": "RELX / LexisNexis",
        "category": "ohio_regional",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "caresource",
        "host": "caresource.wd5.myworkdayjobs.com",
        "site": "CareSource",
        "label": "CareSource",
        "category": "ohio_regional",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "crown",
        "host": "crown.wd5.myworkdayjobs.com",
        "site": "CrownCareers",
        "label": "Crown Equipment",
        "category": "ohio_regional",
        "region": "us_ohio",
    },
    # --- Healthcare & Life Sciences ---
    {
        "provider": "workday",
        "board": "ketteringhealth",
        "host": "ketteringhealth.wd1.myworkdayjobs.com",
        "site": "KHN",
        "label": "Kettering Health",
        "category": "healthcare",
        "region": "us_ohio",
    },
    {
        "provider": "workday",
        "board": "osu",
        "host": "osu.wd1.myworkdayjobs.com",
        "site": "OSUCareers",
        "label": "Ohio State University",
        "category": "healthcare",
        "region": "us_ohio",
    },
    {"provider": "greenhouse", "board": "tempus", "label": "Tempus", "category": "healthcare", "region": "us"},
    {"provider": "greenhouse", "board": "flatironhealth", "label": "Flatiron Health", "category": "healthcare", "region": "us"},
)


def _clean_text(value: object, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_len]


def board_identity(entry: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return canonical deduplication key for an employer board entry."""
    provider = str(entry.get("provider") or "").strip().lower()
    board = str(entry.get("board") or "").strip()
    host = str(entry.get("host") or "").strip().lower()
    site = str(entry.get("site") or "").strip()
    if provider == "smartrecruiters":
        board = board.casefold()
    elif provider == "workday":
        board = board.lower()
    return (provider, board, host, site)


def validate_employer_board(entry: object) -> dict[str, str]:
    """Validate and normalize one employer ATS board specification.

    Raises ValueError for invalid or unsafe entries (e.g., arbitrary URLs or path traversal).
    """
    if not isinstance(entry, dict):
        raise ValueError("Board entry must be a JSON object.")

    provider = str(entry.get("provider") or "").strip().lower()
    if provider not in ALLOWED_ATS_PROVIDERS:
        raise ValueError(f"Unsupported ATS provider: {provider!r}")

    board = str(entry.get("board") or "").strip()
    if not _BOARD_SLUG_RE.fullmatch(board) or ".." in board:
        raise ValueError("Board slug contains invalid characters.")

    label = _clean_text(entry.get("label"), 120) or board
    raw_category = _clean_text(entry.get("category"), 40).lower()
    category = raw_category if _CATEGORY_RE.fullmatch(raw_category) else "custom"
    raw_region = _clean_text(entry.get("region"), 40).lower()
    region = raw_region if _CATEGORY_RE.fullmatch(raw_region) else "us"

    normalized: dict[str, str] = {
        "provider": provider,
        "board": board.lower() if provider == "workday" else board,
        "label": label,
        "category": category,
        "region": region,
    }

    if provider == "workday":
        host = str(entry.get("host") or "").strip().lower()
        site = str(entry.get("site") or "").strip()
        if not _WORKDAY_HOST_RE.fullmatch(host):
            raise ValueError("Workday host must match <tenant>.wd<N>.myworkdayjobs.com.")
        if not _WORKDAY_SITE_RE.fullmatch(site) or ".." in site:
            raise ValueError("Workday site slug contains invalid characters.")
        host_tenant = host.split(".", 1)[0]
        if normalized["board"] != host_tenant:
            raise ValueError("Workday board tenant must match the Workday host subdomain.")
        normalized["host"] = host
        normalized["site"] = site
    else:
        if entry.get("host") or entry.get("site"):
            raise ValueError("Non-Workday boards must not specify host or site overrides.")

    return normalized


def workday_cxs_url(entry: dict[str, str]) -> str:
    """Return the validated Workday CXS jobs POST endpoint for a Workday entry."""
    validated = validate_employer_board(entry)
    if validated["provider"] != "workday":
        raise ValueError("Not a Workday board entry.")
    return f"https://{validated['host']}/wday/cxs/{validated['board']}/{validated['site']}/jobs"


def _read_override_payload(raw_value: str) -> object:
    text = (raw_value or "").strip()
    if not text:
        return []
    if text.startswith("[") or text.startswith("{"):
        if len(text.encode("utf-8")) > _MAX_OVERRIDE_BYTES:
            raise ValueError("Employer boards override exceeds maximum byte limit.")
        return json.loads(text)

    path = Path(text).expanduser()
    if path.is_symlink() or not path.exists() or not path.is_file():
        raise ValueError("Employer boards override path does not point to a regular file.")
    raw_bytes = path.read_bytes()
    if len(raw_bytes) > _MAX_OVERRIDE_BYTES:
        raise ValueError("Employer boards override file exceeds maximum byte limit.")
    return json.loads(raw_bytes.decode("utf-8"))


def parse_employer_boards_override(override_raw: str = "") -> tuple[list[dict[str, str]], int]:
    """Parse and validate optional custom employer boards JSON string or file path.

    Returns (valid_boards, rejected_count). Never raises on malformed user entries.
    """
    raw_text = override_raw if override_raw else config.get_employer_boards_override()
    if not raw_text or not raw_text.strip():
        return [], 0
    try:
        parsed = _read_override_payload(raw_text)
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return [], 1

    if isinstance(parsed, dict) and isinstance(parsed.get("boards"), list):
        items = parsed["boards"]
    elif isinstance(parsed, list):
        items = parsed
    else:
        return [], 1

    valid: list[dict[str, str]] = []
    rejected = 0
    seen: set[tuple[str, str, str, str]] = set()
    for item in items[:_MAX_OVERRIDE_ENTRIES]:
        try:
            normalized = validate_employer_board(item)
        except ValueError:
            rejected += 1
            continue
        identity = board_identity(normalized)
        if identity not in seen:
            seen.add(identity)
            valid.append(normalized)
    if len(items) > _MAX_OVERRIDE_ENTRIES:
        rejected += len(items) - _MAX_OVERRIDE_ENTRIES
    return valid, rejected


def load_employer_boards(
    override_raw: str = "",
    *,
    include_curated: bool = True,
) -> tuple[dict[str, str], ...]:
    """Return validated employer boards combining curated registry and optional overrides."""
    boards: list[dict[str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()

    if include_curated:
        for entry in EXTENDED_EMPLOYER_BOARDS:
            validated = validate_employer_board(entry)
            identity = board_identity(validated)
            if identity not in seen:
                seen.add(identity)
                boards.append(validated)

    custom_boards, _ = parse_employer_boards_override(override_raw)
    for entry in custom_boards:
        identity = board_identity(entry)
        if identity not in seen:
            seen.add(identity)
            boards.append(entry)

    return tuple(boards)
