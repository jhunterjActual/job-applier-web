# CareerTrellis Job Search Sources & Configuration Guide

CareerTrellis supports both **zero-key public job sources** (enabled out of the box in `expanded` discovery mode) and **optional keyed search providers** that expand federal, aggregated, and web-wide ATS discovery.

## Discovery Modes

Set `CAREERTRELLIS_DISCOVERY_MODE` in your environment (or use the default launcher configuration):

- `expanded`: Runs the 15-board core catalog, We Work Remotely & Jobicy, zero-key public feeds (Remotive, Arbeitnow, Himalayas, The Muse), the extended US/Ohio/tech/healthcare/defense employer registry (`employer_registry.py`, including Workday CXS), JobAps public-sector connectors, and any optional keyed sources whose credentials are configured.
- `hybrid_feeds`: Runs the 15-employer core catalog + We Work Remotely & Jobicy. Set `CAREERTRELLIS_EXPANDED_SOURCES=1` to also enable expanded sources inside `hybrid_feeds`.
- `legacy`: Runs legacy Yahoo/Bing ATS domain search only (also the library fallback when `CAREERTRELLIS_DISCOVERY_MODE` is unset).

---

## 1. Free / Zero-Key Sources (No Credentials Required)

| Source | Provider ID | Coverage | Notes |
|---|---|---|---|
| **Core ATS Catalog** | `greenhouse`, `lever`, `ashby`, `smartrecruiters` | 15 curated employers | Public JSON endpoints (`discovery_sources.py`). |
| **Extended Employer Registry** | `greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workday` | US tech, Dayton/Ohio regional, aerospace/defense, healthcare, remote-first employers | Configured in `employer_registry.py`; extensible via `CAREERTRELLIS_EMPLOYER_BOARDS_JSON`. |
| **We Work Remotely & Jobicy** | `weworkremotely`, `jobicy` | Remote tech & professional roles | Cached locally with 6h refresh / 1h failure cooldown (`public_job_feeds.py`). |
| **Remotive** | `remotive` | Remote software, data, product, marketing, ops | Public API (`https://remotive.com/api/remote-jobs`), 6h atomic cache. |
| **Arbeitnow** | `arbeitnow` | Tech & remote openings | Public API (`https://www.arbeitnow.com/api/job-board-api`), 6h atomic cache. |
| **Himalayas** | `himalayas` | Remote engineering, data, design, leadership | Public API (`https://himalayas.app/jobs/api?limit=100`), 6h atomic cache. |
| **The Muse** | `themuse` | US tech, enterprise, media, healthcare | Public API (`https://www.themuse.com/api/public/jobs`); optional `THEMUSE_API_KEY` increases rate limits. |
| **JobAps (Public Sector)** | `jobaps` | City of Dayton (`https://jobapscloud.com/Dayton/`) & municipal tenants | Parses active job announcements only (`R1`/`R2`/`R3` query params); strictly ignores `ClassSpecs`. |

---

## 2. Opt-In Regional & Aggregator Connectors (`CAREERTRELLIS_ENABLE_*`)

Disabled by default (`0`). Enable only after reviewing source terms:

- `CAREERTRELLIS_ENABLE_UDAYTON=1` — University of Dayton PageUp listings (`https://employment.udayton.edu`), with cross-page requisition deduplication and dedicated PageUp detail extraction.
- `CAREERTRELLIS_ENABLE_ZIPRECRUITER=1` — ZipRecruiter MCP search adapter (`https://api.ziprecruiter.com/mcp`) with strict `jid` identity and independent full-detail validation.

---

## 3. Optional Keyed Providers (Gracefully Skipped When Unset)

Missing credentials never break a search; unconfigured providers report `"not_configured"` in `GET /api/sources/status` and are skipped.

### USAJOBS (Federal Inventory)
- **Setup URL:** <https://developer.usajobs.gov/>
- **Environment Variables:**
  - `USAJOBS_API_KEY` — Your USAJOBS API authorization key
  - `USAJOBS_USER_AGENT` — Contact email address registered with USAJOBS (required by USAJOBS `User-Agent` header policy)
- **Details Preserved:** Agency/department, GS/pay range, hiring paths, citizenship requirement, security clearance, `ApplicationCloseDate`, and remote vs. telework distinction.

### Adzuna (Aggregated Job Search)
- **Setup URL:** <https://developer.adzuna.com/>
- **Environment Variables:**
  - `ADZUNA_APP_ID`
  - `ADZUNA_APP_KEY`
  - `ADZUNA_COUNTRY` (default `us`)
- **Attribution & Validation:** Preserves Adzuna attribution, salary min/max, contract/full-time metadata, and resolves canonical landing URLs via bounded HTTPS-only redirects. Snippets are never treated as full validated details without canonical detail inspection.

### SerpAPI (Google Jobs & ATS Site Search)
- **Setup URL:** <https://serpapi.com/>
- **Environment Variable:** `SERPAPI_API_KEY`
- **Budget:** Strictly bounded per-run request cap and circuit-breaker protection.

### Brave Search API (ATS Domain Discovery)
- **Setup URL:** <https://brave.com/search/api/>
- **Environment Variable:** `BRAVE_SEARCH_API_KEY`
- **Budget:** Queries public ATS domains (`greenhouse.io`, `lever.co`, `ashbyhq.com`, `myworkdayjobs.com`, `usajobs.gov`) under strict per-run request caps.

### The Muse (Optional Higher Rate-Limit Key)
- **Setup URL:** <https://www.themuse.com/developers/api/v2>
- **Environment Variable:** `THEMUSE_API_KEY` (optional; public endpoint works without a key).

---

## 4. Custom Employer ATS Boards (`CAREERTRELLIS_EMPLOYER_BOARDS_JSON`)

You can append custom employers via a JSON array string or a path to a `.json` file:

```json
[
  {"provider": "greenhouse", "board": "exampleco", "label": "Example Co", "category": "tech"},
  {"provider": "lever", "board": "acme", "label": "Acme Corp", "category": "tech"},
  {"provider": "ashby", "board": "myorg", "label": "My Org", "category": "ai"},
  {"provider": "smartrecruiters", "board": "ExampleSR", "label": "Example SR", "category": "enterprise"},
  {
    "provider": "workday",
    "board": "exampletenant",
    "host": "exampletenant.wd5.myworkdayjobs.com",
    "site": "External",
    "label": "Example Workday",
    "category": "regional"
  }
]
```

All entries are validated against strict provider, board-slug, Workday hostname (`*.wd<N>.myworkdayjobs.com`), and site-slug rules; arbitrary URLs are rejected.

---

## 5. Partner Sources (LinkedIn, Indeed, Handshake, iHire)

LinkedIn, Indeed, Handshake, and iHire do **not** provide public unauthenticated outbound job-search APIs for third-party candidate search tools. Employer-publishing or partner-apply APIs (such as posting jobs on behalf of employers) do **not** grant outbound candidate search access.

- Automated discovery intentionally excludes unauthenticated scraping of these gated portals (`PARTNER_CAPABILITY_MATRIX` in `expanded_sources.py`).
- **Manual URL Import (`Add Job by URL`)** remains supported: when you paste a specific posting URL from a partner site, CareerTrellis extracts available Schema.org `JobPosting` JSON-LD and meta tags (`extract_partner_meta_or_jsonld`) and lets you review/edit fields before saving.

---

## 6. Security & Privacy Guarantees

- Credentials are read from environment variables or encrypted/local-only secret storage and are **never** returned in `/api/profile`, `/api/sources/status`, `/api/data-export`, or `source_diagnostics`.
- Account-erasure workers strictly forbid all search provider credentials (`ACCOUNT_ERASURE_WORKER_FORBIDDEN_ENVIRONMENT_VARIABLES`).
- All external requests enforce public-IP SSRF validation, HTTPS-only bounded redirects, response byte caps, HTTP timeouts, and cooperative cancellation checkpoints.
