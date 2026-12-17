"""Explicit, bounded title alternatives and search options shared by admission and execution."""
import json
import re

from candidate_filters import ALLOWED_SEARCH_SCOPES, expand_metro_locations, words

MAX_TITLE_ALTERNATIVES = 3
MAX_TITLE_CHARS = 120
MAX_ENCODED_SEARCH_CHARS = 500
MAX_ENCODED_SEARCH_BYTES = 2000
TITLE_LIST_PREFIX = 'ct:title-list:v1:'
SEARCH_OPTIONS_PREFIX = 'ct:search-v2:'


def parse_manual_titles(value):
    if not isinstance(value, str):
        raise ValueError('Enter job titles as text.')
    if len(value) > 500:
        raise ValueError('Keep the complete title list within 500 characters.')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('Separate title alternatives with semicolons, not newlines or control characters.')
    if not value.strip() or value.strip().casefold() == 'undefined':
        return []  # Preserve the existing resume-suggested mode.
    titles = []
    for part in value.split(';'):
        title = ' '.join(part.split())
        if not title or not re.search(r'\w', title):
            raise ValueError('Enter a title on each side of every semicolon.')
        if len(title) > MAX_TITLE_CHARS:
            raise ValueError('Each title alternative must be 120 characters or fewer.')
        if title.casefold() not in {item.casefold() for item in titles}:
            titles.append(title)
    if len(titles) > MAX_TITLE_ALTERNATIVES:
        raise ValueError('Use at most three different title alternatives.')
    return titles


def encode_titles(value, alternatives=False):
    if value.strip().startswith((TITLE_LIST_PREFIX, SEARCH_OPTIONS_PREFIX)):
        raise ValueError('Enter plain job titles, not an internal search representation.')
    if not alternatives:
        return value
    titles = parse_manual_titles(value)
    encoded = TITLE_LIST_PREFIX + json.dumps(titles, ensure_ascii=False, separators=(',', ':')) if titles else ''
    if len(encoded) > MAX_ENCODED_SEARCH_CHARS:
        raise ValueError('Shorten the title alternatives to fit the saved-search limit.')
    return encoded


def encode_search_options(
    keywords,
    *,
    search_scope='title',
    expand_metro=False,
    remote_only=False,
):
    """Wrap search options into a bounded prefix only when non-default options are set."""
    if search_scope not in ALLOWED_SEARCH_SCOPES:
        raise ValueError('Search scope must be title or title_and_duties.')
    if keywords is None:
        keywords = ''
    if not isinstance(keywords, str):
        raise ValueError('Search keywords must be text.')
    if keywords.strip().startswith(SEARCH_OPTIONS_PREFIX):
        raise ValueError('Enter plain job titles, not an internal search representation.')
    expand_metro = bool(expand_metro)
    remote_only = bool(remote_only)
    if search_scope == 'title' and not expand_metro and not remote_only:
        return keywords
    payload = {'q': keywords}
    if search_scope != 'title':
        payload['s'] = search_scope
    if expand_metro:
        payload['m'] = 1
    if remote_only:
        payload['r'] = 1
    encoded = SEARCH_OPTIONS_PREFIX + json.dumps(
        payload, ensure_ascii=False, separators=(',', ':'), sort_keys=True
    )
    if len(encoded) > MAX_ENCODED_SEARCH_CHARS or len(encoded.encode('utf-8')) > MAX_ENCODED_SEARCH_BYTES:
        raise ValueError('Shorten the search keywords to fit the saved-search limit.')
    return encoded


def decode_search_options(raw_keywords):
    """Decode ct:search-v2: envelope into (inner_keywords, options_dict)."""
    defaults = {'search_scope': 'title', 'expand_metro': False, 'remote_only': False}
    if raw_keywords is None:
        return '', defaults
    if not isinstance(raw_keywords, str):
        raise ValueError('Search keywords must be text.')
    if not raw_keywords.startswith(SEARCH_OPTIONS_PREFIX):
        return raw_keywords, defaults
    try:
        payload = json.loads(raw_keywords[len(SEARCH_OPTIONS_PREFIX):])
    except (ValueError, TypeError) as exc:
        raise ValueError('The stored search options are invalid.') from exc
    if not isinstance(payload, dict):
        raise ValueError('The stored search options are invalid.')
    if set(payload) - {'q', 's', 'm', 'r'}:
        raise ValueError('The stored search options are invalid.')
    inner = payload.get('q', '')
    if not isinstance(inner, str) or inner.startswith(SEARCH_OPTIONS_PREFIX):
        raise ValueError('The stored search options are invalid.')
    scope = payload.get('s', 'title')
    if scope not in ALLOWED_SEARCH_SCOPES:
        raise ValueError('The stored search options are invalid.')
    expand_val = payload.get('m', False)
    remote_val = payload.get('r', False)
    if type(expand_val) not in (bool, int) or expand_val not in (False, True, 0, 1):
        raise ValueError('The stored search options are invalid.')
    if type(remote_val) not in (bool, int) or remote_val not in (False, True, 0, 1):
        raise ValueError('The stored search options are invalid.')
    return inner, {
        'search_scope': scope,
        'expand_metro': bool(expand_val),
        'remote_only': bool(remote_val),
    }


def execution_titles(value):
    """Decode only explicitly versioned lists; legacy semicolons remain one query."""
    inner, _ = decode_search_options(value)
    if not inner.startswith(TITLE_LIST_PREFIX):
        return [] if not inner.strip() or inner.strip().casefold() == 'undefined' else [inner.strip()]
    try:
        titles = json.loads(inner[len(TITLE_LIST_PREFIX):])
    except (ValueError, TypeError) as exc:
        raise ValueError('The stored title alternatives are invalid.') from exc
    if not isinstance(titles, list) or not titles or any(not isinstance(item, str) or ';' in item for item in titles):
        raise ValueError('The stored title alternatives are invalid.')
    normalized = parse_manual_titles(';'.join(titles))
    if not normalized or normalized != titles:
        raise ValueError('The stored title alternatives are invalid.')
    return titles


def parse_search_title_list(value, alternatives=False):
    """Parse either an encoded search payload or raw title input into title list."""
    inner, options = decode_search_options(value)
    if inner.startswith(TITLE_LIST_PREFIX):
        return execution_titles(inner), options
    if alternatives:
        return parse_manual_titles(inner), options
    return execution_titles(inner), options


def display_saved_search(search):
    result = dict(search)
    if 'keywords' not in result:
        return result
    raw_value = result.get('keywords') or ''
    try:
        value, options = decode_search_options(raw_value)
    except ValueError:
        result['title_alternatives'] = False
        return result
    if raw_value.startswith(SEARCH_OPTIONS_PREFIX):
        result['search_scope'] = options['search_scope']
        result['expand_metro'] = options['expand_metro']
        result['remote_only'] = options['remote_only']
    result['title_alternatives'] = value.startswith(TITLE_LIST_PREFIX)
    if result['title_alternatives']:
        try:
            result['keywords'] = '; '.join(execution_titles(value))
        except ValueError:
            # Keep a damaged row visible and deletable; admission rejects replaying it.
            result['title_alternatives'] = False
    elif raw_value.startswith(SEARCH_OPTIONS_PREFIX):
        result['keywords'] = value
    return result


def title_plan(
    value,
    alternatives=False,
    *,
    location='',
    search_scope='title',
    expand_metro=False,
    remote_only=False,
):
    from discovery_sources import bounded_terms, MAX_KEYWORDS
    if search_scope not in ALLOWED_SEARCH_SCOPES:
        raise ValueError('Search scope must be title or title_and_duties.')
    if isinstance(value, str) and value.startswith(SEARCH_OPTIONS_PREFIX):
        inner, decoded = decode_search_options(value)
        search_scope = decoded['search_scope'] if search_scope == 'title' else search_scope
        expand_metro = decoded['expand_metro'] or bool(expand_metro)
        remote_only = decoded['remote_only'] or bool(remote_only)
        manual = execution_titles(inner)
    else:
        manual = execution_titles(encode_titles(value, alternatives))
    titles, _ = bounded_terms(manual, MAX_KEYWORDS)
    expanded_locations = expand_metro_locations(location, expand_metro=bool(expand_metro)) if expand_metro else []
    plan = {
        'mode': ('manual' if titles else 'invalid') if manual else 'resume_suggested',
        'titles': titles,
        'max_titles': MAX_TITLE_ALTERNATIVES,
        'software_alias': any(
            words(title) in (['software', 'engineer'], ['software', 'developer'])
            for title in titles
        ),
    }
    if search_scope != 'title' or bool(expand_metro) or bool(remote_only) or expanded_locations:
        plan['search_scope'] = search_scope
        plan['expand_metro'] = bool(expand_metro)
        plan['remote_only'] = bool(remote_only)
        plan['expanded_locations'] = expanded_locations
    return plan
