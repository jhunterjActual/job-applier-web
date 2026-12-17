"""Deterministic profile signal extraction, requisition dedup, fit scoring, and zero-result classification."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
import urllib.parse

from candidate_filters import (
    detail_location_matches,
    location_matches,
    matches_role_scope,
    resume_search_titles,
    role_matches,
    words,
)

MAX_TEXT_SCAN_CHARS = 50_000
MAX_MATCHED_SKILLS = 8
MAX_MISSING_REQUIREMENTS = 6

# Curated multi-domain skill & technology taxonomy (lowercase canonical -> regex/aliases).
SKILL_TAXONOMY: dict[str, tuple[str, ...]] = {
    "Python": ("python", "pyspark", "fastapi", "django", "flask", "pandas", "numpy"),
    "SQL": ("sql", "postgresql", "postgres", "mysql", "tsql", "pl/sql", "bigquery", "snowflake", "redshift"),
    "Java": ("java", "spring boot", "spring"),
    "TypeScript": ("typescript",),
    "JavaScript": ("javascript", "node.js", "nodejs", "react", "angular", "vue"),
    "Go": ("golang", "go"),
    "Rust": ("rust",),
    "C#": ("c#", ".net", "dotnet", "asp.net"),
    "C++": ("c++",),
    "AWS": ("aws", "amazon web services", "ec2", "s3", "lambda", "eks", "rds"),
    "Azure": ("azure", "aks", "azure devops"),
    "GCP": ("gcp", "google cloud", "gke", "vertex ai"),
    "Kubernetes": ("kubernetes", "k8s", "helm"),
    "Docker": ("docker", "containers", "containerization"),
    "Terraform": ("terraform", "iac", "infrastructure as code"),
    "CI/CD": ("ci/cd", "github actions", "gitlab ci", "jenkins"),
    "Linux": ("linux", "unix", "bash"),
    "Spark": ("spark", "apache spark", "pyspark", "databricks"),
    "Kafka": ("kafka", "event streaming"),
    "Airflow": ("airflow", "dbt", "etl", "elt", "data pipeline", "data pipelines"),
    "Snowflake": ("snowflake",),
    "Databricks": ("databricks",),
    "Data Modeling": ("data modeling", "dimensional modeling", "star schema", "data warehouse", "lakehouse"),
    "Data Governance": ("data governance", "data quality", "mdm", "master data"),
    "Machine Learning": ("machine learning", "scikit-learn", "xgboost", "mlops"),
    "Deep Learning": ("deep learning", "pytorch", "tensorflow"),
    "Generative AI": ("generative ai", "genai", "llm", "llms", "rag", "langchain", "prompt engineering"),
    "REST APIs": ("rest api", "restful", "graphql", "microservices"),
    "System Architecture": ("system design", "distributed systems", "enterprise architecture", "microservices"),
    "Cybersecurity": ("cybersecurity", "zero trust", "siem", "soc", "incident response", "vulnerability management"),
    "Risk & Compliance": ("nist", "fedramp", "rmf", "hipaa", "soc 2", "iso 27001", "fisma", "cmmc"),
    "IAM": ("iam", "oauth", "oidc", "saml", "rbac", "active directory"),
    "Agile": ("agile", "scrum", "kanban", "jira"),
    "Project Management": ("project management", "program management", "stakeholder management"),
    "Clinical Operations": ("clinical operations", "ehr", "epic", "patient care", "hipaa", "triaging"),
    "Financial Analysis": ("financial modeling", "fp&a", "gaap", "reconciliation", "budgeting", "forecasting"),
    "Supply Chain": ("supply chain", "procurement", "inventory management", "logistics", "erp", "sap"),
    "CAD / Systems Eng": ("systems engineering", "mbse", "matlab", "simulink", "cad", "solidworks"),
}

CERTIFICATION_PATTERNS: dict[str, str] = {
    "AWS Certified": r"\baws\s+certified\b",
    "Azure Certified": r"\b(?:azure\s+certified|az-\d{3})\b",
    "GCP Certified": r"\bgoogle\s+cloud\s+certified\b",
    "CISSP": r"\bcissp\b",
    "Security+": r"\b(?:comptia\s+)?security\+\b",
    "CISM": r"\bcism\b",
    "PMP": r"\bpmp\b",
    "CPA": r"\bcpa\b",
    "Registered Nurse (RN)": r"\b(?:registered\s+nurse|\brn\s+license|\bactive\s+rn)\b",
    "PE License": r"\b(?:professional\s+engineer|\bpe\s+license)\b",
    "Six Sigma": r"\b(?:six\s+sigma|lean\s+six\s+sigma)\b",
    "CKA": r"\bcka\b",
    "ITIL": r"\bitil\b",
}

ROLE_PHRASE_CANDIDATES: tuple[str, ...] = (
    "Enterprise Data Architect",
    "Data Architect",
    "AI Architect",
    "Enterprise Architect",
    "Cloud Architect",
    "Solutions Architect",
    "Chief Data Officer",
    "Data Governance Manager",
    "AI Governance Manager",
    "Software Engineer",
    "Backend Engineer",
    "Full Stack Engineer",
    "Data Engineer",
    "Analytics Engineer",
    "Machine Learning Engineer",
    "AI Engineer",
    "DevOps Engineer",
    "Site Reliability Engineer",
    "Platform Engineer",
    "Cybersecurity Engineer",
    "Security Engineer",
    "Security Analyst",
    "Systems Engineer",
    "Network Engineer",
    "Product Manager",
    "Program Manager",
    "Project Manager",
    "Registered Nurse",
    "Healthcare Operations Manager",
    "Financial Analyst",
    "Accountant",
    "Operations Manager",
    "Sales Engineer",
)

DOMAIN_DEFAULT_ROLES: dict[str, tuple[str, ...]] = {
    "data": ("Data Engineer", "Data Architect", "Analytics Engineer"),
    "ai_ml": ("AI Engineer", "Machine Learning Engineer", "AI Architect"),
    "software": ("Software Engineer", "Backend Engineer", "Full Stack Engineer"),
    "cloud_devops": ("DevOps Engineer", "Platform Engineer", "Cloud Architect"),
    "cybersecurity": ("Cybersecurity Engineer", "Security Analyst"),
    "defense_aerospace": ("Systems Engineer", "Software Engineer"),
    "healthcare": ("Healthcare Operations Manager", "Registered Nurse"),
    "finance": ("Financial Analyst", "Accountant"),
    "product_management": ("Product Manager", "Program Manager"),
    "trades_operations": ("Operations Manager", "Project Manager"),
    "education": ("Instructional Designer", "Training Manager"),
    "sales": ("Sales Engineer", "Account Executive"),
}

_CORPORATE_SUFFIX_RE = re.compile(
    r"(?:,?\s+(?:inc\.?|incorporated|l\.?l\.?c\.?|ltd\.?|limited|corp\.?|corporation|"
    r"co\.?|company|p\.?l\.?c\.?|l\.?p\.?|l\.?l\.?p\.?|gmbh|s\.?a\.?|b\.?v\.?|"
    r"pty\.?|p\.?c\.?|p\.?l\.?l\.?c\.?|p\.?a\.?))+\s*$",
    re.I,
)
_REQ_ANNOTATION_RE = re.compile(
    r"(?:\s*[\(\[]\s*(?:req(?:uisition)?\s*#?|id\s*[:#]?|job\s*#)\s*([A-Za-z0-9._-]+)\s*[\)\]]"
    r"|\s+#([A-Za-z0-9._-]{3,})\s*$)",
    re.I,
)
_TRACKING_QUERY_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gh_src", "lever-source", "lever-origin", "ref", "referrer", "source",
    "fbclid", "gclid", "mc_cid", "mc_eid",
})
_FRESHNESS_SCORES = {
    "New (<48h)": 10,
    "Recent (<7d)": 8,
    "Active (<30d)": 6,
    "Older (30d+)": 3,
    "Date unknown": 5,
}


_CLAUSE_SPLIT_RE = re.compile(r"[.;!?\n()\[\],:]")
_CERT_NEGATION_RE = re.compile(
    r"(?:\b(?:no|not|without|non|lacks|lacking|expired|lapsed|unlicensed)\b|(?<!\w)non-)",
    re.I,
)


def _skill_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias)
    if re.search(r"[^\w\s]", alias):
        return re.compile(rf"(?<!\w){escaped}(?!\w)", re.I)
    return re.compile(rf"\b{escaped}\b", re.I)


_COMPILED_SKILLS: dict[str, tuple[re.Pattern[str], ...]] = {
    skill: tuple(_skill_pattern(alias) for alias in aliases)
    for skill, aliases in SKILL_TAXONOMY.items()
}


def _extract_skills_from_text(text: str) -> list[str]:
    if not text:
        return []
    sample = text[:MAX_TEXT_SCAN_CHARS]
    found: list[str] = []
    for canonical, patterns in _COMPILED_SKILLS.items():
        if any(pattern.search(sample) for pattern in patterns):
            found.append(canonical)
    return found


def _parse_evidence(raw_evidence: object) -> dict[str, str]:
    if isinstance(raw_evidence, str):
        try:
            decoded = json.loads(raw_evidence)
        except (TypeError, ValueError):
            decoded = {}
        raw_evidence = decoded if isinstance(decoded, Mapping) else {}
    if not isinstance(raw_evidence, Mapping):
        return {}
    fields = ("skills", "projects", "portfolio", "licenses", "certifications", "work_samples")
    return {field: str(raw_evidence.get(field) or "").strip() for field in fields if raw_evidence.get(field)}


def _detect_clearance(text: str) -> str:
    if not text:
        return ""
    sample = text[:MAX_TEXT_SCAN_CHARS]
    if re.search(r"\bts\s*/\s*sci\b|\btop\s+secret\s*/\s*sci\b|\bts-sci\b", sample, re.I):
        return "ts_sci"
    if re.search(r"\btop\s+secret\b", sample, re.I):
        return "top_secret"
    if re.search(r"\b(?:secret\s+clearance|active\s+secret|dod\s+secret)\b", sample, re.I):
        return "secret"
    if re.search(r"\bpublic\s+trust\b", sample, re.I):
        return "public_trust"
    return ""


def _detect_seniority(text: str) -> str:
    head = "\n".join(text[:4000].splitlines()[:30])
    if re.search(r"\b(?:chief|cto|cio|cdo|ciso|vp|vice president|executive director)\b", head, re.I):
        return "executive"
    if re.search(r"\b(?:principal|distinguished|fellow|staff)\b", head, re.I):
        return "principal"
    if re.search(r"\b(?:senior|sr\.?|lead|director|manager)\b", head, re.I):
        return "senior"
    if re.search(r"\b(?:junior|jr\.?|entry[\s-]level|associate|intern)\b", head, re.I):
        return "entry"
    return "mid"


def _detect_domains(text: str, skills: list[str], resume_mode: str) -> list[str]:
    sample = text[:MAX_TEXT_SCAN_CHARS]
    domains: list[str] = []
    skill_set = set(skills)
    if skill_set & {"Python", "Java", "TypeScript", "JavaScript", "Go", "Rust", "C#", "C++", "REST APIs"}:
        domains.append("software")
    if skill_set & {"SQL", "Spark", "Kafka", "Airflow", "Snowflake", "Databricks", "Data Modeling", "Data Governance"} or re.search(r"\bdata (?:engineer|architect|warehouse|analytics)\b", sample, re.I):
        domains.append("data")
    if skill_set & {"Machine Learning", "Deep Learning", "Generative AI"} or re.search(r"\b(?:artificial intelligence|ai architect|ml engineer)\b", sample, re.I):
        domains.append("ai_ml")
    if skill_set & {"AWS", "Azure", "GCP", "Kubernetes", "Docker", "Terraform", "CI/CD"}:
        domains.append("cloud_devops")
    if skill_set & {"Cybersecurity", "Risk & Compliance", "IAM"} or re.search(r"\bcybersecurity|infosec\b", sample, re.I):
        domains.append("cybersecurity")
    if re.search(r"\b(?:dod|defense|aerospace|wright-patterson|air force|cleared)\b", sample, re.I):
        domains.append("defense_aerospace")
    if resume_mode == "healthcare" or skill_set & {"Clinical Operations"} or re.search(r"\b(?:registered nurse|hospital|clinical|healthcare)\b", sample, re.I):
        domains.append("healthcare")
    if skill_set & {"Financial Analysis"} or re.search(r"\b(?:accounting|cpa|financial analyst|audit)\b", sample, re.I):
        domains.append("finance")
    if resume_mode == "education" or re.search(r"\b(?:curriculum|instructional|faculty|teaching)\b", sample, re.I):
        domains.append("education")
    if resume_mode == "trades_operations" or skill_set & {"Supply Chain"}:
        domains.append("trades_operations")
    if resume_mode == "sales" or re.search(r"\b(?:quota|pipeline generation|account executive|b2b sales)\b", sample, re.I):
        domains.append("sales")
    if not domains and resume_mode == "technical_executive":
        domains.extend(["data", "software"])
    return list(dict.fromkeys(domains))


def _extract_explicit_skill_tokens(evidence_skills: str) -> list[str]:
    if not evidence_skills:
        return []
    tokens: list[str] = []
    for chunk in re.split(r"[,;\n•|]+", evidence_skills):
        cleaned = re.sub(r"^[\s*-]+", "", chunk).strip()
        if 2 <= len(cleaned) <= 45 and re.search(r"[A-Za-z]", cleaned):
            tokens.append(cleaned)
    return tokens


def extract_candidate_profile_signals(profile: Mapping | None, active_resume: object = "") -> dict:
    """Extract normalized skills, certifications, seniority, domains, and fallback role queries."""
    profile_map = profile if isinstance(profile, Mapping) else {}
    resume_text = ""
    resume_mode = str(profile_map.get("resume_mode") or "general_professional").strip().lower()
    evidence = _parse_evidence(
        profile_map.get("professional_evidence")
        or profile_map.get("evidence")
        or profile_map.get("evidence_json")
    )

    if isinstance(active_resume, Mapping):
        resume_text = str(active_resume.get("content") or active_resume.get("base_resume_text") or "").strip()
        if active_resume.get("resume_mode"):
            resume_mode = str(active_resume["resume_mode"]).strip().lower()
        active_ev = _parse_evidence(
            active_resume.get("professional_evidence")
            or active_resume.get("evidence")
            or active_resume.get("evidence_json")
        )
        for key, value in active_ev.items():
            if value:
                evidence[key] = f"{evidence.get(key, '')}\n{value}".strip()
    elif isinstance(active_resume, str) and active_resume.strip():
        resume_text = active_resume.strip()

    if not resume_text:
        resume_text = str(profile_map.get("base_resume_text") or "").strip()

    combined_parts = [resume_text, *evidence.values()]
    combined_text = "\n".join(part for part in combined_parts if part)

    skills = _extract_skills_from_text(combined_text)
    seen_skill_keys = {s.casefold() for s in skills}
    for extra in _extract_explicit_skill_tokens(evidence.get("skills", "")):
        if extra.casefold() not in seen_skill_keys:
            seen_skill_keys.add(extra.casefold())
            skills.append(extra)

    certifications: list[str] = []
    seen_certs: set[str] = set()
    scan_text = combined_text[:MAX_TEXT_SCAN_CHARS]
    for cert_name, pattern in CERTIFICATION_PATTERNS.items():
        for match in re.finditer(pattern, scan_text, re.I):
            prefix = scan_text[max(0, match.start() - 40):match.start()]
            clause_prefix = _CLAUSE_SPLIT_RE.split(prefix)[-1]
            if _CERT_NEGATION_RE.search(clause_prefix):
                continue
            seen_certs.add(cert_name.casefold())
            certifications.append(cert_name)
            break
    for field in ("certifications", "licenses"):
        for item in _extract_explicit_skill_tokens(evidence.get(field, "")):
            if item.casefold() not in seen_certs:
                seen_certs.add(item.casefold())
                certifications.append(item)

    clearance = _detect_clearance(combined_text)
    seniority = _detect_seniority(resume_text)
    domains = _detect_domains(combined_text, skills, resume_mode)

    # Deterministic fallback role keywords (used ONLY in expanded mode when AI key is absent).
    fallback_candidates: list[str] = []
    if combined_text.strip():
        scan_text = combined_text[:MAX_TEXT_SCAN_CHARS]
        for role_phrase in ROLE_PHRASE_CANDIDATES:
            if re.search(rf"\b{re.escape(role_phrase)}\b", scan_text, re.I):
                fallback_candidates.append(role_phrase)
        if not fallback_candidates:
            for domain in domains:
                fallback_candidates.extend(DOMAIN_DEFAULT_ROLES.get(domain, ()))
        if not fallback_candidates and skills:
            fallback_candidates.append("Software Engineer")

    fallback_role_keywords = resume_search_titles(fallback_candidates) if fallback_candidates else []

    return {
        "resume_mode": resume_mode,
        "skills": skills[:40],
        "certifications": certifications[:20],
        "clearance": clearance,
        "seniority": seniority,
        "domains": domains,
        "professional_evidence": evidence,
        "fallback_role_keywords": fallback_role_keywords,
    }


def extract_deterministic_search_titles(profile: Mapping | None, active_resume: object = "") -> list[str]:
    """Return bounded deterministic search role titles when AI keyword generation is unavailable."""
    return extract_candidate_profile_signals(profile, active_resume)["fallback_role_keywords"]


def _normalize_company(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    prev = None
    while prev != text:
        prev = text
        text = _CORPORATE_SUFFIX_RE.sub("", text).strip(" ,.-")
    return " ".join(words(text))


def _normalize_title_and_extract_req(title: object) -> tuple[str, str]:
    raw = str(title or "").strip()
    if not raw:
        return "", ""
    extracted_req = ""
    match = _REQ_ANNOTATION_RE.search(raw)
    if match:
        extracted_req = (match.group(1) or match.group(2) or "").strip().casefold()
        raw = _REQ_ANNOTATION_RE.sub("", raw).strip()
    tokens = words(raw)
    abbrev = {"sr": "senior", "jr": "junior", "mgr": "manager", "eng": "engineer", "dev": "developer"}
    normalized = [abbrev.get(tok, tok) for tok in tokens]
    return " ".join(normalized), extracted_req


def _extract_req_id_from_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    host = (parsed.hostname or "").casefold()
    path = parsed.path or ""
    query = urllib.parse.parse_qs(parsed.query)
    if "ziprecruiter.com" in host and query.get("jid"):
        return query["jid"][0].strip().casefold()
    if "jobapscloud.com" in host and all(k in query for k in ("R1", "R2", "R3")):
        return f"{query['R1'][0]}-{query['R2'][0]}-{query['R3'][0]}".strip().casefold()
    if "greenhouse.io" in host:
        match = re.search(r"/jobs/(\d+)(?:/|$)", path)
        if match:
            return match.group(1)
    if "smartrecruiters.com" in host:
        match = re.search(r"/[^/]+/(\d+)(?:-|$)", path)
        if match:
            return match.group(1)
    if "employment.udayton.edu" in host:
        match = re.search(r"/en-us/job/([A-Za-z0-9_-]+)", path, re.I)
        if match:
            return match.group(1).casefold()
    if "usajobs.gov" in host:
        match = re.search(r"/job/(\d+)", path, re.I)
        if match:
            return match.group(1)
    if "myworkdayjobs.com" in host:
        match = re.search(r"(?:_|/)(R-\d+|JR\d+|\d{5,})(?:/|$)", path, re.I)
        if match:
            return match.group(1).casefold()
    if "lever.co" in host or "ashbyhq.com" in host:
        match = re.search(r"/([0-9a-f]{8}-[0-9a-f-]{12,})(?:/|$)", path, re.I)
        if match:
            return match.group(1).casefold()
    return ""


def _normalize_url(url: object) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw.casefold()
    if not parsed.scheme or not parsed.netloc:
        return raw.casefold()
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.casefold() not in _TRACKING_QUERY_PARAMS
    ]
    query = urllib.parse.urlencode(sorted(params))
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme.casefold(), parsed.netloc.casefold(), path, query, ""))


def _location_bucket(job: Mapping) -> str:
    meta = job.get("feed_metadata") if isinstance(job.get("feed_metadata"), Mapping) else {}
    arrangement = str(job.get("work_arrangement") or meta.get("work_arrangement") or "").strip().casefold()
    is_remote = job.get("remote") is True or arrangement == "remote"
    raw_loc = str(job.get("location") or meta.get("location") or "").strip()
    if is_remote and (not raw_loc or set(words(raw_loc)) <= {"remote", "anywhere", "worldwide", "us", "usa", "united", "states"}):
        return "remote"
    tokens = words(raw_loc)
    if not tokens:
        return "remote" if is_remote else "unknown"
    text = " ".join(tokens)
    text = re.sub(r"\b(united states(?: of america)?|u s a|u s|usa)\b", "us", text)
    text = re.sub(r"\bohio\b", "oh", text)
    return text


def requisition_identity_key(job: Mapping) -> dict:
    """Build canonical employer/requisition identity and fuzzy title+location signature."""
    if not isinstance(job, Mapping):
        job = {}
    company_norm = _normalize_company(job.get("company") or job.get("employer"))
    title_norm, title_req = _normalize_title_and_extract_req(job.get("title"))
    url_norm = _normalize_url(job.get("url"))
    explicit_req = str(job.get("requisition_id") or job.get("req_id") or "").strip().casefold()
    req_id_norm = explicit_req or title_req or _extract_req_id_from_url(str(job.get("url") or ""))
    loc_bucket = _location_bucket(job)

    exact_key = (company_norm, req_id_norm) if (company_norm and req_id_norm) else None
    fuzzy_key = (company_norm, title_norm, loc_bucket) if (company_norm and title_norm) else None
    identity_type = "company_req" if exact_key else ("url" if url_norm else "fuzzy_title_location")

    return {
        "company_norm": company_norm,
        "title_norm": title_norm,
        "req_id_norm": req_id_norm,
        "location_bucket": loc_bucket,
        "url_norm": url_norm,
        "identity_type": identity_type,
        "exact_key": exact_key,
        "fuzzy_key": fuzzy_key,
    }


def _record_quality_rank(job: Mapping) -> tuple:
    desc = str(job.get("description") or (job.get("inline_details") or {}).get("description") or "").strip()
    meta = job.get("feed_metadata") if isinstance(job.get("feed_metadata"), Mapping) else {}
    comp = str(job.get("compensation") or meta.get("compensation") or "").strip()
    structured_remote = bool(
        (job.get("remote") is True or job.get("work_arrangement") or meta.get("work_arrangement"))
        and not job.get("_work_arrangement_from_text")
    )
    has_inline = isinstance(job.get("inline_details"), Mapping) and bool(job["inline_details"])
    return (
        1 if desc else 0,
        len(desc),
        1 if has_inline else 0,
        1 if comp else 0,
        1 if structured_remote else 0,
    )


def _merge_candidate_records(primary: dict, incoming: dict) -> dict:
    """Merge incoming duplicate into highest-quality record while preserving provenance."""
    winner = dict(primary) if _record_quality_rank(primary) >= _record_quality_rank(incoming) else dict(incoming)
    loser = incoming if winner is not primary else primary
    # Ensure we check rank symmetrically without object-identity bugs:
    if _record_quality_rank(incoming) > _record_quality_rank(primary):
        winner = dict(incoming)
        loser = primary
    else:
        winner = dict(primary)
        loser = incoming

    for field in ("company", "location", "compensation", "work_arrangement", "employment_type",
                  "requisition_id", "posted_at", "expires_at", "description"):
        if not winner.get(field) and loser.get(field):
            winner[field] = loser[field]
    if winner.get("remote") is None and loser.get("remote") is not None:
        winner["remote"] = loser["remote"]
    if not winner.get("inline_details") and loser.get("inline_details"):
        winner["inline_details"] = loser["inline_details"]
    if not winner.get("feed_metadata") and loser.get("feed_metadata"):
        winner["feed_metadata"] = loser["feed_metadata"]
    return winner


def _parse_iso_or_date(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value) / 1000.0 if value > 10_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(str(value).strip())
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _pick_timestamps(records: list[Mapping], now_iso: str) -> tuple[str, str]:
    parsed_points: list[tuple[datetime, str]] = []
    for rec in records:
        for field in ("first_seen_at", "posted_at", "date_found"):
            dt = _parse_iso_or_date(rec.get(field))
            if dt is not None:
                parsed_points.append((dt, dt.astimezone(timezone.utc).isoformat()))
    first_seen = min(parsed_points, key=lambda item: item[0])[1] if parsed_points else now_iso
    last_points: list[tuple[datetime, str]] = []
    for rec in records:
        dt = _parse_iso_or_date(rec.get("last_seen_at"))
        if dt is not None:
            last_points.append((dt, dt.astimezone(timezone.utc).isoformat()))
    last_seen = max(last_points, key=lambda item: item[0])[1] if last_points else now_iso
    return first_seen, last_seen


def consolidate_cross_source_duplicates(
    candidates: Iterable[Mapping],
    existing_jobs: Iterable[Mapping] | None = None,
    *,
    now: datetime | None = None,
) -> tuple[list[dict], dict]:
    """Consolidate exact URL or (company, req_id) duplicates; preserve fuzzy uncertain duplicates."""
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.astimezone(timezone.utc).isoformat()

    existing_by_url: dict[str, dict] = {}
    existing_by_req: dict[tuple[str, str], dict] = {}
    existing_by_fuzzy: dict[tuple[str, str, str], dict] = {}
    for row in (existing_jobs or ()):
        if not isinstance(row, Mapping):
            continue
        ident = requisition_identity_key(row)
        entry = {"row": dict(row), "identity": ident}
        if ident["url_norm"]:
            existing_by_url.setdefault(ident["url_norm"], entry)
        if ident["exact_key"]:
            existing_by_req.setdefault(ident["exact_key"], entry)
        if ident["fuzzy_key"]:
            existing_by_fuzzy.setdefault(ident["fuzzy_key"], entry)

    groups: list[dict] = []
    index_by_url: dict[str, int] = {}
    index_by_req: dict[tuple[str, str], int] = {}
    fuzzy_seen: dict[tuple[str, str, str], int] = {}

    dedup_merged = 0
    existing_matches = 0
    uncertain_duplicates = 0
    existing_provenance_updates: list[dict] = []
    existing_hit_records: list[dict] = []
    input_count = 0

    for raw in candidates:
        if not isinstance(raw, Mapping):
            continue
        input_count += 1
        item = dict(raw)
        source = str(item.get("source") or "unknown").strip().lower() or "unknown"
        ident = requisition_identity_key(item)

        # 1. Check exact match against existing catalog (URL or (company_norm, req_id)).
        existing_hit = None
        if ident["url_norm"] and ident["url_norm"] in existing_by_url:
            existing_hit = existing_by_url[ident["url_norm"]]
        elif ident["exact_key"] and ident["exact_key"] in existing_by_req:
            existing_hit = existing_by_req[ident["exact_key"]]

        if existing_hit is not None:
            existing_matches += 1
            existing_row = existing_hit["row"]
            existing_url = str(existing_row.get("url") or item.get("url") or "")
            existing_provenance_updates.append({
                "url": existing_url,
                "primary_source": str(existing_row.get("source") or source).lower(),
                "also_seen_on": source,
                "last_seen_at": now_iso,
                "requisition_id": ident["req_id_norm"],
            })
            existing_hit_records.append({
                "source": source,
                "status": str(existing_row.get("status") or ""),
                "url": existing_url,
            })
            continue

        # 2. Check exact match within current run candidates.
        match_idx = None
        if ident["url_norm"] and ident["url_norm"] in index_by_url:
            match_idx = index_by_url[ident["url_norm"]]
        elif ident["exact_key"] and ident["exact_key"] in index_by_req:
            match_idx = index_by_req[ident["exact_key"]]

        if match_idx is not None:
            dedup_merged += 1
            group = groups[match_idx]
            group["sources"].append(source)
            group["records"].append(item)
            group["best"] = _merge_candidate_records(group["best"], item)
            # Register any newly discovered URL/req key on this merged group.
            if ident["url_norm"]:
                index_by_url.setdefault(ident["url_norm"], match_idx)
            if ident["exact_key"]:
                index_by_req.setdefault(ident["exact_key"], match_idx)
            continue

        # 3. Check fuzzy (company_norm, title_norm, location_bucket) uncertainty without dropping!
        is_uncertain_dup = False
        uncertain_of = ""
        if ident["fuzzy_key"]:
            if ident["fuzzy_key"] in existing_by_fuzzy:
                is_uncertain_dup = True
                uncertain_of = str(existing_by_fuzzy[ident["fuzzy_key"]]["row"].get("url") or "")
            elif ident["fuzzy_key"] in fuzzy_seen:
                is_uncertain_dup = True
                uncertain_of = str(groups[fuzzy_seen[ident["fuzzy_key"]]]["best"].get("url") or "")
            else:
                fuzzy_seen[ident["fuzzy_key"]] = len(groups)

        if is_uncertain_dup:
            uncertain_duplicates += 1

        new_idx = len(groups)
        groups.append({
            "best": item,
            "sources": [source],
            "records": [item],
            "identity": ident,
            "uncertain_duplicate": is_uncertain_dup,
            "uncertain_duplicate_of": uncertain_of,
        })
        if ident["url_norm"]:
            index_by_url[ident["url_norm"]] = new_idx
        if ident["exact_key"]:
            index_by_req[ident["exact_key"]] = new_idx

    consolidated: list[dict] = []
    for group in groups:
        record = dict(group["best"])
        primary_source = str(record.get("source") or group["sources"][0]).strip().lower() or "unknown"
        also_seen = [src for src in dict.fromkeys(group["sources"]) if src != primary_source]
        first_seen, last_seen = _pick_timestamps(group["records"], now_iso)
        provenance = {
            "primary_source": primary_source,
            "also_seen_on": also_seen,
            "first_seen_at": first_seen,
            "last_seen_at": last_seen,
            "uncertain_duplicate": group["uncertain_duplicate"],
            "requisition_id": group["identity"]["req_id_norm"],
        }
        if group["uncertain_duplicate_of"]:
            provenance["uncertain_duplicate_of"] = group["uncertain_duplicate_of"]
        record["provenance"] = provenance
        record["uncertain_duplicate"] = group["uncertain_duplicate"]
        record["also_seen_on"] = also_seen
        consolidated.append(record)

    stats = {
        "input_count": input_count,
        "output_count": len(consolidated),
        "dedup_merged": dedup_merged,
        "uncertain_duplicates": uncertain_duplicates,
        "existing_matches": existing_matches,
        "existing_provenance_updates": existing_provenance_updates,
        "existing_hit_records": existing_hit_records,
    }
    return consolidated, stats


def freshness_metadata(job: Mapping, *, now: datetime | None = None) -> dict:
    """Compute human-friendly freshness label and age in days from posting timestamps."""
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    raw_posted = None
    for field in ("posted_at", "publication_date", "created_at", "pubDate", "date_found"):
        if job.get(field):
            raw_posted = job.get(field)
            break
    posted_dt = _parse_iso_or_date(raw_posted)
    closing_raw = (
        job.get("closing_at")
        or job.get("expires_at")
        or job.get("validThrough")
        or job.get("application_close_date")
        or ""
    )
    closing_dt = _parse_iso_or_date(closing_raw)

    if posted_dt is None:
        return {
            "label": "Date unknown",
            "posted_at": str(raw_posted or ""),
            "posted_age_days": None,
            "closing_at": closing_dt.astimezone(timezone.utc).isoformat() if closing_dt else str(closing_raw or ""),
        }
    delta = now_dt - posted_dt.astimezone(timezone.utc)
    age_days = max(0, int(delta.total_seconds() // 86400))
    if delta.total_seconds() < 48 * 3600:
        label = "New (<48h)"
    elif age_days < 7:
        label = "Recent (<7d)"
    elif age_days < 30:
        label = "Active (<30d)"
    else:
        label = "Older (30d+)"
    return {
        "label": label,
        "posted_at": posted_dt.astimezone(timezone.utc).isoformat(),
        "posted_age_days": age_days,
        "closing_at": closing_dt.astimezone(timezone.utc).isoformat() if closing_dt else str(closing_raw or ""),
    }


def _parse_salary_range(text: object) -> tuple[int | None, int | None]:
    raw = str(text or "").strip()
    if not raw:
        return None, None
    hourly = bool(re.search(r"(?:/hr|\bper\s+hour\b|\bhourly\b)", raw, re.I))
    values: list[int] = []
    for match in re.finditer(r"\$?\s*(\d{2,3}(?:,\d{3})+|\d{2,3}\s*[kK]|\d{2,3}(?:\.\d+)?(?=\s*(?:/hr|\bper\s+hour\b)))", raw):
        token = match.group(1).replace(",", "").strip()
        if token.lower().endswith("k"):
            amount = int(float(token[:-1]) * 1000)
        else:
            amount = int(float(token))
            if hourly and amount < 500:
                amount *= 2080
        if 15_000 <= amount <= 2_000_000:
            values.append(amount)
    if not values:
        return None, None
    return min(values), max(values)


def _detect_dealbreakers(description: str, signals: Mapping, preferences: Mapping) -> list[str]:
    dealbreakers: list[str] = []
    text = description[:MAX_TEXT_SCAN_CHARS]
    if not text:
        return dealbreakers
    candidate_clearance = str(signals.get("clearance") or "")
    clearance_rank = {"": 0, "public_trust": 1, "secret": 2, "top_secret": 3, "ts_sci": 4}
    cand_rank = clearance_rank.get(candidate_clearance, 0)

    if re.search(r"\b(?:ts\s*/\s*sci|top\s+secret\s*/\s*sci)\b[^.\n]{0,40}\b(?:required|must\s+hold|active)\b|\brequires?\s+(?:an?\s+active\s+)?ts\s*/\s*sci\b", text, re.I):
        if cand_rank < 4:
            dealbreakers.append("clearance_required:ts_sci")
    elif re.search(r"\btop\s+secret\b[^.\n]{0,40}\b(?:required|must\s+hold|active)\b|\brequires?\s+(?:an?\s+active\s+)?top\s+secret\s+clearance\b", text, re.I):
        if cand_rank < 3:
            dealbreakers.append("clearance_required:top_secret")
    elif re.search(r"\b(?:active\s+)?secret\s+clearance\b[^.\n]{0,40}\b(?:required|must\s+hold)\b|\brequires?\s+(?:an?\s+active\s+)?secret\s+clearance\b", text, re.I):
        if cand_rank < 2:
            dealbreakers.append("clearance_required:secret")

    if preferences.get("needs_sponsorship"):
        if re.search(r"\b(?:unable\s+to\s+sponsor|no\s+(?:visa\s+)?sponsorship|without\s+sponsorship|will\s+not\s+sponsor)\b", text, re.I):
            dealbreakers.append("sponsorship:unavailable")

    certs_norm = " ".join(str(c) for c in (signals.get("certifications") or ())).casefold()
    license_checks = (
        ("registered_nurse", r"\b(?:active\s+rn\s+license|registered\s+nurse\s+license\s+required|must\s+be\s+a\s+registered\s+nurse)\b", "registered nurse"),
        ("cpa", r"\b(?:cpa\s+required|active\s+cpa\s+license)\b", "cpa"),
        ("pe", r"\b(?:professional\s+engineer\s+\(?pe\)?\s+(?:license\s+)?required)\b", "pe license"),
    )
    for code, pattern, cand_marker in license_checks:
        if re.search(pattern, text, re.I) and cand_marker not in certs_norm:
            dealbreakers.append(f"license_required:{code}")

    return dealbreakers


def score_job_against_profile(
    job: Mapping,
    signals: Mapping | None,
    preferences: Mapping | None = None,
    *,
    now: datetime | None = None,
) -> dict:
    """Compute an explainable 0..100 deterministic FitBreakdown for a job posting."""
    job = job if isinstance(job, Mapping) else {}
    signals = signals if isinstance(signals, Mapping) else {}
    prefs = preferences if isinstance(preferences, Mapping) else {}

    title = str(job.get("title") or "").strip()
    inline = job.get("inline_details") if isinstance(job.get("inline_details"), Mapping) else {}
    description = str(job.get("description") or inline.get("description") or job.get("snippet") or "").strip()
    job_text = f"{title}\n{description}"

    # 1. Role fit (0..35)
    target_roles = [str(r) for r in (prefs.get("target_roles") or signals.get("fallback_role_keywords") or []) if r]
    role_fit = 0
    if target_roles and title:
        title_norm = " ".join(words(title))
        if any(" ".join(words(role)) == title_norm for role in target_roles):
            role_fit = 35
        elif any(" ".join(words(role)) in title_norm for role in target_roles):
            role_fit = 31
        elif role_matches(title, target_roles):
            role_fit = 26
        else:
            title_tokens = set(words(title))
            role_tokens = {tok for role in target_roles for tok in words(role)}
            overlap = len(title_tokens & role_tokens)
            role_fit = min(18, overlap * 6)
    elif title:
        role_fit = 15

    if (
        target_roles
        and role_fit < 22
        and prefs.get("search_scope") == "title_and_duties"
        and matches_role_scope(
            {"title": title, "description": description[:MAX_TEXT_SCAN_CHARS]},
            target_roles,
            search_scope="title_and_duties",
        )
    ):
        role_fit = max(role_fit, 22)

    # 2. Skills overlap (0..30)
    candidate_skills = [str(s) for s in (signals.get("skills") or ()) if s]
    candidate_certs = [str(c) for c in (signals.get("certifications") or ()) if c]
    job_skills = _extract_skills_from_text(job_text)
    cand_skill_cf = {s.casefold(): s for s in candidate_skills}
    matched_skills: list[str] = []
    missing_requirements: list[str] = []
    for skill in job_skills:
        if skill.casefold() in cand_skill_cf:
            matched_skills.append(skill)
        else:
            missing_requirements.append(skill)
    # Also check custom candidate skills not in SKILL_TAXONOMY against job_text.
    lowered_job = job_text[:MAX_TEXT_SCAN_CHARS].casefold()
    seen_matched = {m.casefold() for m in matched_skills}
    for cand_skill in candidate_skills + candidate_certs:
        if cand_skill.casefold() in seen_matched:
            continue
        if re.search(rf"(?<!\w){re.escape(cand_skill.casefold())}(?!\w)", lowered_job):
            seen_matched.add(cand_skill.casefold())
            matched_skills.append(cand_skill)

    if job_skills:
        ratio = len(matched_skills) / max(1, min(len(job_skills), 8))
        skills_overlap = min(30, round(ratio * 30))
    elif matched_skills:
        skills_overlap = min(30, len(matched_skills) * 7)
    elif candidate_skills:
        skills_overlap = 10
    else:
        skills_overlap = 12

    # 3. Location / commute (0..15)
    req_locations = [str(loc) for loc in (prefs.get("locations") or ()) if loc]
    expand_metro = bool(prefs.get("expand_metro", False))
    remote_only = bool(prefs.get("remote_only", False))
    meta = job.get("feed_metadata") if isinstance(job.get("feed_metadata"), Mapping) else {}
    arrangement = str(job.get("work_arrangement") or meta.get("work_arrangement") or "").strip().lower()
    is_remote = job.get("remote") is True or arrangement == "remote"

    if remote_only:
        location_commute = 15 if is_remote else (4 if arrangement == "hybrid" else 0)
    elif req_locations:
        if location_matches(job, req_locations, expand_metro=False):
            location_commute = 15
        elif expand_metro and location_matches(job, req_locations, expand_metro=True):
            location_commute = 12
        elif detail_location_matches(job, req_locations, expand_metro=expand_metro):
            location_commute = 12
        else:
            location_commute = 3
    else:
        location_commute = 15 if is_remote else (12 if job.get("location") else 8)

    # 4. Freshness (0..10)
    fresh = freshness_metadata(job, now=now)
    freshness_score = _FRESHNESS_SCORES.get(fresh["label"], 5)

    # 5. Compensation fit (0..10)
    comp_text = job.get("compensation") or meta.get("compensation") or ""
    sal_min, sal_max = _parse_salary_range(comp_text)
    if sal_min is None:
        sal_min, sal_max = _parse_salary_range(description)
    target_min = prefs.get("min_salary")
    if sal_min is not None and isinstance(target_min, (int, float)) and target_min > 0:
        top = sal_max or sal_min
        if top >= target_min:
            compensation_fit = 10
        elif top >= target_min * 0.85:
            compensation_fit = 6
        else:
            compensation_fit = 2
    elif sal_min is not None:
        compensation_fit = 8
    else:
        compensation_fit = 5

    dealbreakers = _detect_dealbreakers(description, signals, prefs)
    raw_total = role_fit + skills_overlap + location_commute + freshness_score + compensation_fit
    deterministic_score = max(0, min(100, int(raw_total)))

    return {
        "deterministic_score": deterministic_score,
        "sub_scores": {
            "role_fit": int(role_fit),
            "skills_overlap": int(skills_overlap),
            "location_commute": int(location_commute),
            "freshness": int(freshness_score),
            "compensation_fit": int(compensation_fit),
        },
        "matched_skills": matched_skills[:MAX_MATCHED_SKILLS],
        "missing_requirements": missing_requirements[:MAX_MISSING_REQUIREMENTS],
        "dealbreakers": dealbreakers,
        "freshness_label": fresh["label"],
        "posted_age_days": fresh["posted_age_days"],
        "score_source": "deterministic_only",
    }


def pre_ai_priority_key(
    candidate: Mapping,
    signals: Mapping | None = None,
    preferences: Mapping | None = None,
    *,
    now: datetime | None = None,
) -> tuple[int, int, int, int]:
    """Lightweight stable priority key for ordering candidates before detail/AI batching."""
    candidate = candidate if isinstance(candidate, Mapping) else {}
    signals = signals if isinstance(signals, Mapping) else {}
    prefs = preferences if isinstance(preferences, Mapping) else {}

    title = str(candidate.get("title") or "")
    target_roles = [str(r) for r in (prefs.get("target_roles") or signals.get("fallback_role_keywords") or []) if r]
    if target_roles and title:
        title_norm = " ".join(words(title))
        if any(" ".join(words(r)) == title_norm for r in target_roles):
            role_prio = 3
        elif role_matches(title, target_roles):
            role_prio = 2
        else:
            role_prio = 0
    else:
        role_prio = 1 if title and title != "Job Posting" else 0

    meta = candidate.get("feed_metadata") if isinstance(candidate.get("feed_metadata"), Mapping) else {}
    req_locations = [str(loc) for loc in (prefs.get("locations") or ()) if loc]
    expand_metro = bool(prefs.get("expand_metro", False))
    loc_prio = 1 if (req_locations and location_matches(
        {
            "location": candidate.get("location") or meta.get("location") or "",
            "work_arrangement": candidate.get("work_arrangement") or meta.get("work_arrangement") or "",
            "remote": candidate.get("remote"),
        },
        req_locations,
        expand_metro=expand_metro,
    )) else 0

    has_comp = bool(candidate.get("compensation") or meta.get("compensation"))
    has_inline = isinstance(candidate.get("inline_details"), Mapping) and bool(candidate["inline_details"])
    richness_prio = int(has_inline) + int(has_comp)

    fresh = freshness_metadata(candidate, now=now)
    freshness_prio = _FRESHNESS_SCORES.get(fresh["label"], 5)
    return (role_prio, loc_prio, richness_prio, freshness_prio)


def classify_zero_result_outcome(
    provider_health: Mapping | None,
    *,
    discovered: int = 0,
    inspected: int = 0,
    accepted: int = 0,
    meeting_minimum: int = 0,
    known: int = 0,
    locations: Iterable[str] | None = None,
    expand_metro: bool = False,
    search_scope: str = "title",
) -> dict:
    """Distinguish sparse_market vs filter_excluded vs source_error and emit recovery hints."""
    health = provider_health if isinstance(provider_health, Mapping) else {}

    role_excluded = 0
    location_excluded = 0
    location_unknown = 0
    source_failures = 0
    source_empty = 0
    source_unusable = 0
    advertised_rows = 0

    for item in health.values():
        if not isinstance(item, Mapping):
            continue
        role_excluded += int(item.get("coverage_role_excluded") or 0)
        location_excluded += int(item.get("coverage_location_excluded") or 0)
        location_unknown += int(item.get("coverage_location_unknown") or 0)
        source_failures += int(item.get("source_failures") or 0)
        source_empty += int(item.get("source_empty") or 0)
        source_unusable += int(item.get("source_unusable") or 0)
        advertised_rows += int(item.get("coverage_advertised_rows") or 0)
        reasons = item.get("rejection_reasons")
        if isinstance(reasons, Mapping):
            role_excluded += int(reasons.get("query_mismatch") or 0)
            location_unknown += int(reasons.get("eligibility_unknown") or 0)

    if meeting_minimum > 0 or accepted > 0:
        return {
            "classification": "has_matches",
            "reason_summary": "Search produced qualifying matches.",
            "recovery_hints": [],
            "metrics": {
                "discovered": int(discovered),
                "role_excluded": role_excluded,
                "location_excluded": location_excluded + location_unknown,
                "source_failures": source_failures,
            },
        }

    filter_misses = role_excluded + location_excluded + location_unknown
    if filter_misses > 0 or discovered > 0 or inspected > 0:
        classification = "filter_excluded"
        if location_excluded + location_unknown > role_excluded:
            reason_summary = (
                "Postings were found, but most did not match the requested location or lacked clear remote eligibility."
            )
        else:
            reason_summary = (
                "Postings were discovered, but title or duty filters excluded them before scoring."
            )
    elif known > 0:
        classification = "already_known"
        reason_summary = "All matching openings discovered are already in your job catalog."
    elif (source_failures + source_unusable) > 0 and source_empty == 0:
        classification = "source_error"
        reason_summary = "Configured job sources failed or returned unusable responses."
    else:
        classification = "sparse_market"
        reason_summary = (
            "Sources responded normally, but very few or zero active openings matched this market and query."
        )

    hints: list[dict[str, str]] = []
    locs_list = [str(loc) for loc in (locations or ()) if str(loc).strip()]
    if not expand_metro and any(loc.casefold() != "remote" for loc in locs_list):
        hints.append({
            "action": "expand_metro",
            "label": "Expand metro area",
            "reason": "Include nearby commuting cities in the metro area.",
        })
    if search_scope == "title":
        hints.append({
            "action": "search_duties",
            "label": "Include job duties/descriptions",
            "reason": "Match postings whose duties establish the role despite a different title.",
        })
    hints.append({
        "action": "configure_sources",
        "label": "Configure optional sources",
        "reason": "Enable USAJOBS, Adzuna, SerpAPI, or Brave Search to widen job inventory.",
    })
    hints.append({
        "action": "import_url",
        "label": "Add Job by URL",
        "reason": "Import and evaluate a specific posting URL directly.",
    })

    return {
        "classification": classification,
        "reason_summary": reason_summary,
        "recovery_hints": hints,
        "metrics": {
            "discovered": int(discovered),
            "advertised_rows": advertised_rows,
            "role_excluded": role_excluded,
            "location_excluded": location_excluded + location_unknown,
            "source_failures": source_failures,
            "known": int(known),
        },
    }
