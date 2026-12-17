"""Bounded, owner-private search explanations; exported only on user request."""
import re

MAX_REJECTIONS_PER_STAGE = 50
MAX_REVIEW_LOCATIONS = 25
REASONS = frozenset({'query_mismatch', 'eligibility_unknown', 'location_mismatch', 'stale',
                     'format_drift', 'access_challenge', 'embedded_content', 'provider_error'})
STAGES = ('discovery', 'inspection')
REASON_LABELS = {
    'query_mismatch': 'Posting title did not match the effective role filter.',
    'eligibility_unknown': 'Posting details did not establish a match to the requested location or work arrangement.',
    'location_mismatch': 'Discovery metadata did not match the requested location or work arrangement.',
    'stale': 'Posting was no longer available.',
    'format_drift': 'Posting could not be read in a supported format.',
    'access_challenge': 'Source blocked automated reading.',
    'embedded_content': 'Posting content could not be read automatically.',
    'provider_error': 'Source could not be reached or returned unusable details.',
}


def bounded_text(value, limit=180):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'https?://\S+|www\.\S+|\S+@\S+', '[redacted]', value[:2000])
    return ' '.join(''.join(c for c in value if c.isprintable() or c.isspace()).split())[:limit]


def role_filter(titles, mode, *, search_scope=None, expand_metro=None, expanded_locations=None):
    from discovery_sources import MAX_KEYWORDS
    from role_queries import MAX_TITLE_ALTERNATIVES
    maximum = MAX_KEYWORDS if mode == 'resume_suggested' else MAX_TITLE_ALTERNATIVES
    result = {
        'mode': mode if mode in ('manual', 'resume_suggested') else 'manual',
        'titles': [bounded_text(title, 120) for title in titles[:maximum]
                   if isinstance(title, str) and title.strip()] if isinstance(titles, list) else [],
    }
    if search_scope in ('title', 'title_and_duties'):
        result['search_scope'] = search_scope
    if isinstance(expand_metro, bool):
        result['expand_metro'] = expand_metro
    if isinstance(expanded_locations, list):
        result['expanded_locations'] = [
            bounded_text(loc, 120) for loc in expanded_locations[:MAX_REVIEW_LOCATIONS]
            if isinstance(loc, str) and loc.strip()
        ]
    return result


def review_search_plan(plan):
    """Sanitize a title_plan() dictionary for user-facing search review without mutating it."""
    if not isinstance(plan, dict):
        return {
            'mode': 'invalid',
            'titles': [],
            'max_titles': 3,
            'software_alias': False,
        }
    mode = plan.get('mode')
    titles = plan.get('titles') if isinstance(plan.get('titles'), list) else []
    raw_expanded = plan.get('expanded_locations') if isinstance(plan.get('expanded_locations'), list) else []
    expanded = [
        bounded_text(loc, 120) for loc in raw_expanded[:MAX_REVIEW_LOCATIONS]
        if isinstance(loc, str) and loc.strip()
    ]
    raw_scope = plan.get('search_scope')
    scope = raw_scope if raw_scope in ('title', 'title_and_duties') else 'title'
    expand_metro = bool(plan.get('expand_metro'))
    remote_only = bool(plan.get('remote_only'))
    result = {
        'mode': mode if mode in ('manual', 'resume_suggested', 'invalid') else 'invalid',
        'titles': [bounded_text(title, 120) for title in titles[:10] if isinstance(title, str) and title.strip()],
        'max_titles': int(plan.get('max_titles') or 3),
        'software_alias': bool(plan.get('software_alias')),
    }
    if scope == 'title_and_duties' or expand_metro or remote_only or expanded:
        result['search_scope'] = scope
        result['expand_metro'] = expand_metro
        result['remote_only'] = remote_only
        result['expanded_locations'] = expanded
    return result


def record_rejection(health, title, reason, stage='inspection'):
    if not isinstance(health, dict) or '_role_filter' not in health:
        return
    if reason not in REASONS or stage not in STAGES:
        return
    review = health.setdefault('_search_review', {'rejections': [], 'omitted': {}})
    rows = review['rejections']
    if sum(row['stage'] == stage for row in rows) >= MAX_REJECTIONS_PER_STAGE:
        review['omitted'][stage] = review['omitted'].get(stage, 0) + 1
        return
    rows.append({'title': bounded_text(title) or None, 'reason': reason, 'stage': stage})


def sanitize_review(value):
    if not isinstance(value, dict) or not isinstance(value.get('role_filter'), dict):
        return None
    plan = value['role_filter']
    result = {
        'role_filter': role_filter(
            plan.get('titles'),
            plan.get('mode'),
            search_scope=plan.get('search_scope'),
            expand_metro=plan.get('expand_metro') if isinstance(plan.get('expand_metro'), bool) else None,
            expanded_locations=plan.get('expanded_locations') if isinstance(plan.get('expanded_locations'), list) else None,
        ),
        'rejections': [],
        'omitted': {},
    }
    rows = value.get('rejections')
    rows = rows if isinstance(rows, list) else []
    for stage in STAGES:
        valid = [row for row in rows[:200] if isinstance(row, dict)
                 and row.get('stage') == stage and isinstance(row.get('reason'), str)
                 and row['reason'] in REASONS]
        for row in valid[:MAX_REJECTIONS_PER_STAGE]:
            result['rejections'].append({'title': bounded_text(row.get('title')) or None,
                                         'reason': row['reason'], 'stage': stage})
        omitted = value.get('omitted', {})
        count = omitted.get(stage, 0) if isinstance(omitted, dict) else 0
        result['omitted'][stage] = min(1_000_000, max(0, count)) if type(count) is int else 0
    return result


def review_from_health(health):
    if not isinstance(health, dict) or '_role_filter' not in health:
        return None
    return sanitize_review({**health.get('_search_review', {}), 'role_filter': health['_role_filter']})
