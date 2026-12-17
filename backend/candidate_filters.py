"""Deterministic acquisition filters; unknown location is not affirmative eligibility."""
import re

# Kept equal to profile_repository.MAX_SUGGESTED_KEYWORDS_CHARS by regression
# tests without importing repositories (and opening data stores) in pure filters.
MAX_SUGGESTED_KEYWORDS_CHARS = 500
MAX_DESCRIPTION_CHARS = 50_000
ALLOWED_SEARCH_SCOPES = ("title", "title_and_duties")

# Curated, reviewed role equivalence families.
# Primary key -> tuple of contiguous token tuples that count as valid equivalents.
ROLE_FAMILY_VARIANTS: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    ("data", "engineer"): (
        ("software", "engineer", "data"),
        ("software", "developer", "data"),
        ("analytics", "engineer"),
        ("etl", "engineer"),
        ("data", "platform", "engineer"),
    ),
    ("analytics", "engineer"): (
        ("data", "engineer"),
        ("software", "engineer", "data"),
    ),
    ("software", "engineer"): (
        ("software", "developer"),
        ("backend", "engineer"),
        ("back", "end", "engineer"),
        ("backend", "developer"),
        ("full", "stack", "engineer"),
        ("fullstack", "engineer"),
        ("full", "stack", "developer"),
        ("fullstack", "developer"),
        ("software", "development", "engineer"),
    ),
    ("software", "developer"): (
        ("software", "engineer"),
        ("backend", "engineer"),
        ("back", "end", "engineer"),
        ("backend", "developer"),
        ("full", "stack", "engineer"),
        ("fullstack", "engineer"),
        ("full", "stack", "developer"),
        ("fullstack", "developer"),
    ),
    ("backend", "engineer"): (
        ("back", "end", "engineer"),
        ("backend", "developer"),
        ("back", "end", "developer"),
        ("software", "engineer"),
        ("software", "developer"),
    ),
    ("full", "stack", "engineer"): (
        ("fullstack", "engineer"),
        ("full", "stack", "developer"),
        ("fullstack", "developer"),
        ("software", "engineer"),
        ("software", "developer"),
    ),
    ("fullstack", "engineer"): (
        ("full", "stack", "engineer"),
        ("full", "stack", "developer"),
        ("fullstack", "developer"),
        ("software", "engineer"),
        ("software", "developer"),
    ),
    ("devops", "engineer"): (
        ("site", "reliability", "engineer"),
        ("platform", "engineer"),
        ("cloud", "infrastructure", "engineer"),
        ("infrastructure", "engineer"),
        ("sre",),
    ),
    ("site", "reliability", "engineer"): (
        ("devops", "engineer"),
        ("platform", "engineer"),
        ("sre",),
    ),
    ("platform", "engineer"): (
        ("devops", "engineer"),
        ("site", "reliability", "engineer"),
        ("cloud", "platform", "engineer"),
    ),
    ("ml", "engineer"): (
        ("machine", "learning", "engineer"),
        ("ai", "engineer"),
        ("applied", "ai", "engineer"),
    ),
    ("machine", "learning", "engineer"): (
        ("ml", "engineer"),
        ("ai", "engineer"),
        ("applied", "ai", "engineer"),
    ),
    ("ai", "engineer"): (
        ("ml", "engineer"),
        ("machine", "learning", "engineer"),
        ("generative", "ai", "engineer"),
        ("genai", "engineer"),
        ("applied", "ai", "engineer"),
    ),
    ("ai", "architect"): (
        ("genai", "architect"),
        ("artificial", "intelligence", "architect"),
        ("generative", "ai", "architect"),
    ),
    ("data", "architect"): (
        ("enterprise", "data", "architect"),
        ("cloud", "data", "architect"),
    ),
    ("cloud", "architect"): (
        ("cloud", "solutions", "architect"),
        ("aws", "architect"),
        ("azure", "architect"),
        ("gcp", "architect"),
    ),
    ("security", "engineer"): (
        ("cybersecurity", "engineer"),
        ("cyber", "security", "engineer"),
        ("application", "security", "engineer"),
        ("cloud", "security", "engineer"),
        ("information", "security", "engineer"),
    ),
    ("cybersecurity", "engineer"): (
        ("security", "engineer"),
        ("cyber", "security", "engineer"),
        ("information", "security", "engineer"),
    ),
    ("security", "analyst"): (
        ("cybersecurity", "analyst"),
        ("soc", "analyst"),
        ("information", "security", "analyst"),
    ),
    ("cybersecurity", "analyst"): (
        ("security", "analyst"),
        ("soc", "analyst"),
        ("information", "security", "analyst"),
    ),
}

# Primary roles that strictly require contiguous token sequences in titles.
_EXACT_PRIMARY_ROLES = frozenset({
    ("software", "engineer"),
    ("software", "developer"),
    ("data", "engineer"),
    ("enterprise", "architect"),
    ("backend", "engineer"),
    ("full", "stack", "engineer"),
    ("fullstack", "engineer"),
    ("devops", "engineer"),
    ("site", "reliability", "engineer"),
    ("platform", "engineer"),
    ("analytics", "engineer"),
    ("ml", "engineer"),
    ("machine", "learning", "engineer"),
    ("ai", "engineer"),
    ("cloud", "architect"),
    ("security", "engineer"),
    ("cybersecurity", "engineer"),
    ("security", "analyst"),
    ("cybersecurity", "analyst"),
})

# Curated US metro commuting adjacency (opt-in via expand_metro=True).
METRO_ADJACENCY: dict[str, tuple[str, ...]] = {
    "dayton, oh": (
        "Beavercreek, OH",
        "Kettering, OH",
        "Fairborn, OH",
        "Wright-Patterson AFB, OH",
        "Miamisburg, OH",
        "Centerville, OH",
        "Springboro, OH",
        "Huber Heights, OH",
        "Troy, OH",
    ),
    "columbus, oh": (
        "Dublin, OH",
        "Westerville, OH",
        "Grove City, OH",
        "Hilliard, OH",
        "New Albany, OH",
        "Upper Arlington, OH",
        "Worthington, OH",
        "Delaware, OH",
    ),
    "cincinnati, oh": (
        "Mason, OH",
        "West Chester, OH",
        "Covington, KY",
        "Florence, KY",
        "Blue Ash, OH",
        "Sharonville, OH",
        "Loveland, OH",
    ),
    "cleveland, oh": (
        "Beachwood, OH",
        "Westlake, OH",
        "Independence, OH",
        "Strongsville, OH",
        "Solon, OH",
        "Parma, OH",
    ),
    "austin, tx": (
        "Round Rock, TX",
        "Cedar Park, TX",
        "Pflugerville, TX",
        "Georgetown, TX",
        "San Marcos, TX",
    ),
    "dallas, tx": (
        "Plano, TX",
        "Irving, TX",
        "Richardson, TX",
        "Frisco, TX",
        "Arlington, TX",
        "Fort Worth, TX",
    ),
    "houston, tx": (
        "The Woodlands, TX",
        "Sugar Land, TX",
        "Katy, TX",
        "Pearland, TX",
        "Pasadena, TX",
    ),
    "san francisco, ca": (
        "Oakland, CA",
        "San Mateo, CA",
        "Redwood City, CA",
        "South San Francisco, CA",
        "Berkeley, CA",
        "Daly City, CA",
    ),
    "san jose, ca": (
        "Santa Clara, CA",
        "Sunnyvale, CA",
        "Mountain View, CA",
        "Palo Alto, CA",
        "Cupertino, CA",
        "Milpitas, CA",
    ),
    "los angeles, ca": (
        "Santa Monica, CA",
        "Burbank, CA",
        "Pasadena, CA",
        "Culver City, CA",
        "Glendale, CA",
        "El Segundo, CA",
        "Irvine, CA",
    ),
    "seattle, wa": (
        "Bellevue, WA",
        "Redmond, WA",
        "Kirkland, WA",
        "Bothell, WA",
        "Renton, WA",
        "Tacoma, WA",
    ),
    "new york, ny": (
        "Brooklyn, NY",
        "Jersey City, NJ",
        "Hoboken, NJ",
        "Newark, NJ",
        "White Plains, NY",
        "Stamford, CT",
    ),
    "boston, ma": (
        "Cambridge, MA",
        "Somerville, MA",
        "Waltham, MA",
        "Burlington, MA",
        "Quincy, MA",
        "Newton, MA",
    ),
    "chicago, il": (
        "Evanston, IL",
        "Oak Brook, IL",
        "Naperville, IL",
        "Schaumburg, IL",
        "Downers Grove, IL",
        "Deerfield, IL",
    ),
    "atlanta, ga": (
        "Alpharetta, GA",
        "Sandy Springs, GA",
        "Marietta, GA",
        "Roswell, GA",
        "Dunwoody, GA",
        "Decatur, GA",
    ),
    "denver, co": (
        "Boulder, CO",
        "Aurora, CO",
        "Lakewood, CO",
        "Littleton, CO",
        "Englewood, CO",
        "Broomfield, CO",
    ),
    "washington, dc": (
        "Arlington, VA",
        "Alexandria, VA",
        "Reston, VA",
        "McLean, VA",
        "Tysons, VA",
        "Bethesda, MD",
        "Silver Spring, MD",
    ),
    "raleigh, nc": (
        "Durham, NC",
        "Cary, NC",
        "Morrisville, NC",
        "Chapel Hill, NC",
        "Research Triangle Park, NC",
    ),
    "phoenix, az": (
        "Scottsdale, AZ",
        "Tempe, AZ",
        "Chandler, AZ",
        "Mesa, AZ",
        "Gilbert, AZ",
    ),
    "minneapolis, mn": (
        "St. Paul, MN",
        "Bloomington, MN",
        "Eden Prairie, MN",
        "Minnetonka, MN",
        "Edina, MN",
    ),
    "detroit, mi": (
        "Ann Arbor, MI",
        "Troy, MI",
        "Southfield, MI",
        "Dearborn, MI",
        "Auburn Hills, MI",
    ),
    "pittsburgh, pa": (
        "Monroeville, PA",
        "Cranberry Township, PA",
        "Canonsburg, PA",
        "Wexford, PA",
    ),
    "philadelphia, pa": (
        "King of Prussia, PA",
        "Conshohocken, PA",
        "Malvern, PA",
        "Wayne, PA",
        "Camden, NJ",
    ),
    "charlotte, nc": (
        "Huntersville, NC",
        "Matthews, NC",
        "Concord, NC",
        "Fort Mill, SC",
    ),
    "nashville, tn": (
        "Franklin, TN",
        "Brentwood, TN",
        "Murfreesboro, TN",
        "Hendersonville, TN",
    ),
    "salt lake city, ut": (
        "Lehi, UT",
        "Draper, UT",
        "Sandy, UT",
        "Provo, UT",
        "South Jordan, UT",
    ),
    "portland, or": (
        "Beaverton, OR",
        "Hillsboro, OR",
        "Lake Oswego, OR",
        "Tigard, OR",
        "Vancouver, WA",
    ),
    "san diego, ca": (
        "La Jolla, CA",
        "Carlsbad, CA",
        "Sorrento Valley, CA",
        "Encinitas, CA",
    ),
    "huntsville, al": (
        "Madison, AL",
        "Redstone Arsenal, AL",
        "Decatur, AL",
    ),
}

_STATE_ABBREVS: dict[str, str] = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct", "delaware": "de",
    "district of columbia": "dc", "florida": "fl", "georgia": "ga", "hawaii": "hi",
    "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks",
    "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "mississippi": "ms",
    "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv",
    "new hampshire": "nh", "new jersey": "nj", "new mexico": "nm", "new york": "ny",
    "north carolina": "nc", "north dakota": "nd", "ohio": "oh", "oklahoma": "ok",
    "oregon": "or", "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa", "west virginia": "wv",
    "wisconsin": "wi", "wyoming": "wy",
}
_STATE_CODES = frozenset(_STATE_ABBREVS.values())
_STATE_NAMES_BY_CODE = {code: name for name, code in _STATE_ABBREVS.items()}


def words(value):
    return re.findall(r'\w+', str(value or '').casefold())


def resume_search_titles(values):
    """Use bounded role families for suggested searches, including old caches.

    Only reviewed families are generalized. Never erase executive/management
    scope or turn an arbitrary specialist title into a generic occupation.
    Stored suggestions and explicit manual titles remain unchanged.
    """
    from discovery_sources import bounded_terms, MAX_KEYWORDS
    families = {
        'data architect': 'Data Architect',
        'enterprise data architect': 'Data Architect',
        'ai architect': 'AI Architect',
        'generative ai architect': 'AI Architect',
        'genai architect': 'AI Architect',
        'artificial intelligence architect': 'AI Architect',
        'ai technical architect': 'AI Architect',
    }
    normalized = []
    for value in values:
        # The existing cache uses commas as delimiters. Reject ambiguous model
        # output instead of changing the plan when it is saved and replayed.
        if not isinstance(value, str) or ',' in value:
            continue
        # Validate the original before simplifying; malformed/oversized input
        # must not become an admissible search term through normalization.
        valid, _ = bounded_terms([value], 1)
        if not valid:
            continue
        title = valid[0]
        key = ' '.join(words(title))
        key = re.sub(r'^(?:(?:senior|sr|lead|principal|staff) )+', '', key)
        normalized.append(families.get(key, title))
    bounded = bounded_terms(normalized, MAX_KEYWORDS)[0]
    result = []
    for title in bounded:
        if len(','.join(result + [title])) > MAX_SUGGESTED_KEYWORDS_CHARS:
            break  # Keep a whole-title prefix; never displace a core role.
        result.append(title)
    return result


def _contains_contiguous(tokens: list[str], variant: tuple[str, ...]) -> bool:
    size = len(variant)
    if size == 0 or size > len(tokens):
        return False
    target = list(variant)
    return any(tokens[index:index + size] == target for index in range(len(tokens) - size + 1))


def role_matches(title, keywords):
    tokens = words(title)
    if not tokens:
        return False
    for keyword in keywords:
        wanted = words(keyword)
        if not wanted:
            continue
        wanted_key = tuple(wanted)
        variants: list[tuple[str, ...]] = [wanted_key]
        extra = ROLE_FAMILY_VARIANTS.get(wanted_key)
        if extra:
            variants.extend(extra)
        for variant in variants:
            # Preserve exact token-set semantics for AI Architect / Data Architect and
            # non-primary queries (e.g. "senior engineer" matching "Senior Software Engineer",
            # "Architect, GenAI" matching "AI Architect").
            if variant == wanted_key:
                use_contiguous = wanted_key in _EXACT_PRIMARY_ROLES
            else:
                use_contiguous = wanted_key not in {("ai", "architect"), ("data", "architect")}
            if use_contiguous:
                if _contains_contiguous(tokens, variant):
                    return True
            else:
                if all(word in tokens for word in variant):
                    return True
    return False


def affirmative_role_in_description(description: object, role: str) -> bool:
    """Affirmative-duty section guard for opt-in description role matching.

    Rejects negative statements, conditional promotions, third-party/historical
    sections, non-attributed quotes, and Equal Opportunity / EEO boilerplate.
    """
    text = str(description or "")
    tokens = words(role)
    if not tokens or len(tokens) > 12 or not text.strip():
        return False
    if len(text) > MAX_DESCRIPTION_CHARS:
        return False
    text = text.casefold().replace("\u2019", "'")

    # Strip unattributed quotations so customer/example quotes cannot supply duties.
    quote_pattern = r'"[^"\n]*(?:\n[^"\n]*)*"|\u201c[^\u201d]*\u201d|(?<!\w)\x27[^\x27]*\x27'

    def _unquote(match: re.Match) -> str:
        prefix = text[max(0, match.start() - 160):match.start()]
        if re.search(r'(?:describes?|describing)\s+(?:this|our|the current)\s+(?:opening|role|position)\s*:\s*$', prefix):
            return match.group(0)[1:-1]
        return "\n"

    text = re.sub(quote_pattern, _unquote, text)
    phrase = r"\s+".join(re.escape(token) for token in tokens)
    explicit_patterns = (
        rf"duties\s+(?:are|include)\s+(?:exclusively\s+)?{phrase}\s+(?:work|responsibilities)",
        rf"(?:this|the|our|your(?:\s+own)?)\s+(?:position|role|job|opening)\s+is\s+(?:a|an)\s+{phrase}(?:\s+role|\s+position|\s+job)?(?:,\s+responsible\s+for\s+.+)?",
        rf"you\s+will\s+(?:work|serve|act)\s+as\s+(?:a|an)\s+{phrase}(?:,?\s+(?:designing|building|developing|leading|supporting|managing|maintaining|architecting|analyzing|implementing|driving|owning|working|collaborating|to|for|with|on|in|within|across|who|that)\b[^.;!?]*)?",
        rf"(?:your\s+role|job\s+title|position\s+title)\s*:\s*{phrase}",
        rf"(?:today\s+)?we\s+are\s+(?:hiring|recruiting|seeking)\s+(?:a|an)\s+{phrase}(?:\s+to\s+.+)?",
    )

    current = True
    matched = False
    denied = False
    for raw in re.split(r"(?<=[.!?;])\s+|[\r\n]+", text):
        sentence = raw.strip(" \t.!?;*-")
        if not sentence:
            continue
        sentence = re.sub(
            r"^(?:the\s+)?(?:hiring\s+)?manager\s+describes\s+(?:this|our|the current)\s+(?:opening|role|position)\s*:\s*",
            "",
            sentence,
        )
        if re.match(r"(?:correction|erratum|update)\s*:", sentence):
            return False
        if re.search(r"\b(?:draft|label|description|statement)\b.{0,30}\b(?:incorrect|wrong|superseded)\b", sentence):
            return False
        if re.fullmatch(r"(?:final\s+duties|final\s+responsibilities)", sentence):
            current, matched, denied = True, False, False
            continue
        heading = (
            r"(?:current\s+(?:opening|vacancy|role|position|responsibilities)|our\s+opening|"
            r"your\s+(?:responsibilities|work|job)|open\s+position|role\s+summary|"
            r"position\s+overview|about\s+the\s+role|job\s+duties|responsibilities)"
        )
        if re.fullmatch(heading, sentence):
            current = True
            continue
        if re.match(heading + r"\s*:", sentence):
            current = True
            sentence = sentence.split(":", 1)[1].strip()
        elif re.match(
            r"(?:archived?\b|draft\b|background\s+on\b|historical\b|history\b|"
            r"previous\s+(?:opening|vacancy|role)\b|past\s+(?:opening|role)\b|"
            r"example\b|sample\b|training\s+example\b|"
            r"(?:our\s+)?customer(?:\x27s)?\s+(?:vacancy|opening|role|posting|work)\b|"
            r"(?:our\s+)?client(?:\x27s)?\s+(?:vacancy|opening|role|posting|work)\b|"
            r"your\s+(?:supervisor|manager|colleague)\x27s\s+(?:assignment|role|work)\b|"
            r"equal\s+(?:employment\s+)?opportunity\b|eeo\b|affirmative\s+action\b)",
            sentence,
        ):
            current = False
            continue
        elif re.search(
            r"\b(?:archived\s+job\s+description|old\s+vacancy|example\s+posting|"
            r"equal\s+employment\s+opportunity\s+employer|without\s+regard\s+to\s+race)\b",
            sentence,
        ):
            current = False
            continue
        if re.match(r"(?:our|this)\s+opening\s+(?:is|requires)\b", sentence):
            current = True
        if not current:
            continue
        if re.search(rf"\b(?:not|no|never)\b[^.!?;]{{0,35}}\b{phrase}\b", sentence):
            denied = True
            continue
        if re.search(r"\byou\s+will\s+not\s+(?:perform|do)\s+(?:that|this|the)\s+work\b", sentence):
            denied = True
            continue
        if re.search(r"\b(?:if|unless|would|could|might|promoted|promotion)\b", sentence) or re.search(r"n\x27t\b", sentence):
            continue
        cleaned = re.sub(r",\s*not\s+as\s+(?:a|an)\s+[\w -]+$", "", sentence)
        if any(re.fullmatch(pattern, cleaned) for pattern in explicit_patterns):
            matched = True
    if denied:
        return False
    return matched


def matches_role_scope(details: dict | None, keywords, search_scope: str = "title") -> bool:
    if search_scope not in ALLOWED_SEARCH_SCOPES:
        raise ValueError(f"Unsupported search_scope: {search_scope!r}")
    if not isinstance(details, dict):
        return False
    title = details.get("title", "")
    if role_matches(title, keywords):
        return True
    if search_scope == "title_and_duties":
        description = details.get("description", "")
        return any(affirmative_role_in_description(description, keyword) for keyword in keywords if isinstance(keyword, str))
    return False


def _parse_location_inputs(location) -> list[str]:
    if isinstance(location, (list, tuple)):
        raw_items = [str(item or "").strip() for item in location]
        return [item for item in raw_items if item]
    text = str(location or "").strip()
    if not text:
        return []
    if ";" in text:
        return [part.strip() for part in text.split(";") if part.strip()]
    raw_parts = [part.strip() for part in text.split(",") if part.strip()]
    merged: list[str] = []
    for part in raw_parts:
        if len(part) == 2 and part.isalpha() and part.isupper() and merged:
            merged[-1] = f"{merged[-1]}, {part}"
        elif part.casefold() in _STATE_ABBREVS and merged and "," not in merged[-1]:
            merged[-1] = f"{merged[-1]}, {_STATE_ABBREVS[part.casefold()].upper()}"
        else:
            merged.append(part)
    return merged


def _metro_key(location_item: str) -> str | None:
    tokens = words(location_item)
    if not tokens:
        return None
    # Replace trailing full state name with 2-letter abbreviation when checking metro keys.
    if len(tokens) >= 2 and tokens[-1] in _STATE_ABBREVS:
        city = " ".join(tokens[:-1])
        state = _STATE_ABBREVS[tokens[-1]]
        return f"{city}, {state}"
    if len(tokens) >= 3 and f"{tokens[-2]} {tokens[-1]}" in _STATE_ABBREVS:
        city = " ".join(tokens[:-2])
        state = _STATE_ABBREVS[f"{tokens[-2]} {tokens[-1]}"]
        return f"{city}, {state}"
    if len(tokens) >= 2 and tokens[-1] in _STATE_CODES:
        city = " ".join(tokens[:-1])
        return f"{city}, {tokens[-1]}"
    return None


def expand_metro_locations(location, expand_metro: bool = False) -> list[str]:
    """Return explicit location list, optionally adding curated metro siblings."""
    parsed = _parse_location_inputs(location)
    if not expand_metro or not parsed:
        return parsed
    expanded = list(parsed)
    seen = {" ".join(words(item)) for item in expanded}
    for item in parsed:
        key = _metro_key(item)
        if not key:
            continue
        for sibling in METRO_ADJACENCY.get(key, ()):
            norm = " ".join(words(sibling))
            if norm not in seen:
                seen.add(norm)
                expanded.append(sibling)
    return expanded


def _normalized_location_tokens(tokens: list[str]) -> list[str]:
    text = " ".join(tokens)
    text = re.sub(r"\b(united states(?: of america)?|u s a|u s|usa)\b", "us", text)
    text = re.sub(r"\bohio\b", "oh", text)
    return text.split()


def location_matches(row, locations, *, expand_metro: bool = False):
    """Match explicit metadata using tokens, so Dayton is not Daytona."""
    effective_locations = expand_metro_locations(locations, expand_metro=expand_metro) if expand_metro else list(locations)
    place = words(row.get('location'))
    arrangement = row.get('work_arrangement', '')
    remote = row.get('remote') is True or arrangement == 'remote' or 'remote' in place
    place = _normalized_location_tokens(place)
    for location in effective_locations:
        wanted = _normalized_location_tokens(words(location))
        if not wanted:
            return True
        if wanted == ['remote'] and remote:
            return True
        if all(word in place or (word == 'remote' and remote) for word in wanted):
            return True
    return False


def needs_location_details(row, locations, *, expand_metro: bool = False):
    """Allow a small detail queue when listing metadata cannot establish a match."""
    if location_matches(row, locations, expand_metro=expand_metro):
        return False
    place = words(row.get('location'))
    # Missing place and generic remote labels may acquire eligibility in details.
    if not place or set(place) <= {'remote', 'hybrid', 'anywhere', 'worldwide'}:
        return True
    # Providers frequently omit work arrangement on list endpoints.
    return (any('remote' in words(value) for value in locations)
            and not row.get('work_arrangement') and row.get('remote') is not True)


def detail_location_matches(details, locations, *, expand_metro: bool = False):
    text = str(details.get('description') or '')[:MAX_DESCRIPTION_CHARS]
    remote_requested = any('remote' in words(value) for value in locations)
    non_remote_locations = [value for value in locations if 'remote' not in words(value)]
    negated_remote = bool(re.search(
        r'\b(?:not|no)\s+(?:a\s+)?remote\b|\bremote\s+(?:work|working)\s+(?:is\s+)?not\s+(?:available|permitted|allowed)\b',
        text,
        re.I,
    ))
    if remote_requested and negated_remote:
        return location_matches(details, non_remote_locations, expand_metro=expand_metro)
    # Text-inferred remote labels have weaker provenance than a provider's
    # structured arrangement. Require an explicit job/work arrangement statement.
    if details.get('_work_arrangement_from_text') and remote_requested:
        explicit = re.search(
            r'\b(?:fully\s+remote|remote\s+(?:position|role|job)|work(?:ing)?\s+remotely|'
            r'work\s+remote|remote\s+work|remote\s+throughout|remote\s+anywhere)\b',
            text,
            re.I,
        )
        if not explicit:
            details = {**details, 'work_arrangement': '', 'remote': False}
    if location_matches(details, locations, expand_metro=expand_metro):
        return True
    # Description statements must name eligibility explicitly. Do not infer US
    # eligibility from citizenship, an office address, or a casual mention of us.
    if not negated_remote:
        remote_us = re.search(
            r'\bremote\b[^.\n]{0,70}\b(?:within|throughout|anywhere\s+in|across|based\s+in|in)\s+(?:the\s+)?'
            r'(?:United\s+States(?:\s+of\s+America)?|U\.?S\.?A?\.?)\b'
            r'|\bremote\s*[-–/|(]\s*(?:the\s+)?(?:United\s+States|U\.?S\.?A?\.?)\b'
            r'|\b(?:United\s+States|U\.?S\.?A?\.?)\s*[-–/|)]\s*remote\b',
            text,
            re.I,
        )
        if remote_us:
            return location_matches({'location': 'United States', 'remote': True}, locations, expand_metro=expand_metro)
        # Support explicit state-level remote statements (e.g., "Remote - Ohio", "Remote (OH)").
        state_names = "|".join(re.escape(name) for name in _STATE_ABBREVS)
        state_codes = "|".join(code.upper() for code in _STATE_CODES)
        remote_state = re.search(
            rf'(?i:\bremote\b[^.\n]{{0,30}}(?:[-–/|(]|within|in)\s*)(?P<state>(?i:{state_names})|{state_codes})\b',
            text,
        )
        if remote_state:
            matched_state = remote_state.group("state")
            lowered = matched_state.casefold()
            alt_state = _STATE_ABBREVS.get(lowered) or _STATE_NAMES_BY_CODE.get(lowered)
            location_label = f"{matched_state}, {alt_state}" if alt_state else matched_state
            return location_matches({'location': location_label, 'remote': True}, locations, expand_metro=expand_metro)
    return False
