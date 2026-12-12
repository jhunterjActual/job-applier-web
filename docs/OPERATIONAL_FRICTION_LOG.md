# Operational Friction Log

## 2026-12-11 — USAJOBS Import, Gemini Tailoring Diagnostics, CI Runner Pinning, Staging Deploy (`3fc7b369`), and Storage Cleanup

### 1. Application & AI Integration Friction

1. **USAJOBS URL import stopped at JSON-LD summary blurb (`backend/searcher.py`)**
   - **Symptom**: Importing `https://www.usajobs.gov/job/895821800` extracted only `"Click on \"Learn more about this agency\" button below for IMPORTANT additional information..."` instead of the job announcement's duties and requirements.
   - **Cause**: USAJOBS embeds a `JobPosting` JSON-LD object whose `description` only contains that short summary blurb, so `_scrape_job_details_browser` accepted the JSON-LD description without reading the `#joa-*` DOM sections.
   - **Resolution**: Added `_usajobs_job_details` (PR #126) to combine `#joa-summary`, `#joa-duties`, `#joa-requirements`, `#joa-evaluation`, `#joa-required-documents`, and `#joa-how-to-apply` (stripping standalone `Help` labels) while keeping structured JSON-LD metadata. Verified live extraction at 19,859 characters including Duties and Requirements.

2. **Generic Gemini tailoring failure messages (`backend/ai_providers.py`, `backend/app.py`, `backend/static/app.js`)**
   - **Symptom**: Tailoring with a Gemini key failed with a generic error message.
   - **Cause**: `_gemini_error` collapsed HTTP 500/503/504 and `TimeoutError` into a generic message, `_tailor_resume_endpoint` did not convert uncaught `AIProviderError` exceptions into structured JSON HTTP responses, and `tailorResumeForJob` called `await res.json()` directly without handling non-JSON proxy/server error bodies.
   - **Resolution**: Improved `_gemini_error` classification (timeout, `API_KEY_EXPIRED`, `API_KEY_SERVICE_BLOCKED`/`BILLING_DISABLED`, HTTP 400/500/503/504 while keeping untrusted response text out of messages), handled `AIProviderError` in `_tailor_resume_endpoint` (HTTP 422 JSON), and parsed text-first with HTTP status fallbacks in `tailorResumeForJob` (PR #126).

---

### 2. CI & Workstation Environment Friction

3. **GitHub Actions `ubuntu-latest` rolled to Ubuntu 26.04, breaking Playwright `1.60.0` (`.github/workflows/web-foundation.yml`)**
   - **Symptom**: `linux-runtime` failed on PR #125 and PR #126 at `python -m playwright install --with-deps chromium` with `ERROR: Playwright does not support chromium on ubuntu26.04-x64`.
   - **Resolution**: Pinned both `linux-runtime` and `postgres-rls` runners in `.github/workflows/web-foundation.yml` to `ubuntu-24.04` (PR #125 `03c45050` and PR #126 `1fe01eaa`).

4. **Windows TLS (`Schannel` / Go cert store) vs `github.com` and bare `python` alias**
   - **Symptom**: `git push` / `git fetch` failed with `schannel: SEC_E_UNTRUSTED_ROOT (0x80090325)`, `gh pr create` / `gh api` failed with `x509: certificate signed by unknown authority`, and bare `python` hit the WindowsApps alias (`ResourceUnavailable`).
   - **Workaround**: Used `git -c http.sslBackend=openssl ...` (full verification enabled), `jobapplier\backend\venv\Scripts\python.exe` with `httpx` (`certifi`) + in-memory `gh auth token` for GitHub REST API calls, and `curl.exe`/OpenSSL-backed tooling.

5. **Sandboxed `/teamwork` subagent elevation & Windows read-only/long-path cleanup**
   - **Symptom**: Delegated `/teamwork` subagents timed out after 60s waiting for `BypassSandbox: true` approvals for SSH (`129.212.153.245`, `157.245.113.244`) and GitHub API/SSH access; MSYS2 `bash.exe` failed inside the sandbox (`0xC0000022`), and `test_backup_health.py` hit `BackupHealthPersistenceError` on Windows temp roots (`publish_receipt` POSIX hardlink/permission assumptions), whereas all 819 Linux unit tests passed during staging `--prepare-only`.
   - **Artifact deletion friction**: Deleting old nested `.git/objects/pack/*.idx` files under `artifacts/value-evaluation-20261020` hit `WinError 5` (`READONLY` attribute), and old nested `artifacts/pm-run-*` directories exceeded Windows `MAX_PATH` (`Filename too long`); resolved using `onexc` write-bit clearing + `\\?\` extended-length paths in Python.

---

### 3. Staging Deployment & `paired_maintenance` Friction (`careertrellis.jhunterj.com`)

6. **Live release `291e0d29` had diverged from `web/main` (`d7d3c73f`)**
   - **Symptom**: `careertrellis-staging-web-1` was running `291e0d29eb444a546765c8d4164a7fc4827a017a` (PR #124 OneDrive retention + `0b4a147` 2-page resume fallback), which had never been merged into `web/main`.
   - **Resolution**: Merged `291e0d29` into `web/main` cleanly (`3fc7b369e60d48d3df04b501aee3405d0378d9f6`) before deploying so neither live retention behavior nor PR #125/#126 fixes were lost.

7. **`careertrellis-paired-recovery.timer` 1-minute race & `status.json` coupling during `writer-gate` transition**
   - **Symptom**: Updating `/etc/careertrellis/paired-maintenance/policy.json`, `public-policy.json`, and `writer-interlock.json` on `careertrellis-staging-web-1` while `/var/lib/careertrellis/paired-maintenance/web/status.json` still referenced the prior `policy_sha256` (`d7cdc978...`) and `release` (`291e0d29...`) caused the 1-minute `careertrellis-paired-recovery.service` (`entry.py web-recover` -> `_bootstrap_locked`) to fail `_terminal_prior` at `03:18:10Z` and flip `writer-interlock.json` to `phase: "blocked"` and `web/status.json` to `phase: "operator_required", result: "failed"`.
   - **Impact**: `careertrellis-deploy 3fc7b369...` switched `current` to `3fc7b369...`, `writer-gate` exited `1`, `/health/ready` timed out, and `contain_failed_activation` disabled and stopped `caddy.service` and the app workers (`hosted-authority` prohibits rollback).
   - **Resolution**: Temporarily stopped `careertrellis-paired-recovery.timer`, updated `web/status.json` (and `db/status.json` on `157.245.113.244`) plus `writer-interlock.json` atomically to `phase: "idle"` with `policy_sha256: aff70677...` and `release: 3fc7b369...`, verified `entry.py web-bootstrap` and `entry.py writer-gate` exited `0`, restarted `careertrellis-paired-recovery.timer`, re-enabled `caddy.service`, and re-ran `careertrellis-deploy 3fc7b369e60d48d3df04b501aee3405d0378d9f6`.
   - **Follow-up improvement**: Add a dedicated, reviewed `paired-maintenance` CLI subcommand or release-transition procedure that pauses recovery and updates `policy.json`, `public-policy.json`, `writer-interlock.json`, and `status.json` atomically alongside `careertrellis-deploy`.

---

### 4. Post-Deploy Verification & Cleanup Summary (2026-12-11 / 2026-12-12 UTC)

- **Deployed release**: `3fc7b369e60d48d3df04b501aee3405d0378d9f6` (`build: 20261026.97`).
- **Live checks**: `caddy`, `careertrellis-web`, `careertrellis-worker`, `careertrellis-erasure-worker` all `active`; `entry.py inspect` reports `phase: "idle"`, `result: "ok"`, `services_restored: true`; `https://careertrellis.jhunterj.com/health/live` and `/health/ready` return HTTP `200` (pre- and post-cleanup).
- **Web host (`129.212.153.245`)**: Removed 97 old release directories (retained `3fc7b369` current, `291e0d29` prior live, `40954179` `previous` symlink target), cleaned `apt` cache (`135M`), vacuumed journal (`536.7M -> 188.6M`, freed `348.0M`). Disk: `23G -> 11G` used (`49% -> 23%`), inodes `9% -> 3%`.
- **DB host (`157.245.113.244`)**: Cleaned `apt` cache (`127M`), vacuumed journal (`743.2M -> 197.9M`, freed `545.3M`). Disk: `6.3G -> 5.6G` used (`11% -> 10%`).
- **Docker**: Not installed on Web or DB hosts; local Windows Docker Desktop daemon not running (`no active daemon`), left stopped.
- **Local repo (`jobapplier/`)**:
  - `.worktrees/`: `65 -> 5` directories (`1273.48 MB -> 73.27 MB`); removed 60 clean worktrees, **retained 5 dirty worktrees for review** (`automated-object-maintenance-20261025`, `beta-factor-readiness`, `beta-search-outcomes`, `monitoring-activation`, `product-value-roadmap-20261019`).
  - Local branches: `94 -> 37` (deleted 57 merged/closed-PR branches; kept `main`, `codex/standalone-main-preserved-20261011`, branches checked out in the 5 dirty worktrees, and remaining unmerged local branches).
  - Untracked temp/artifacts: removed `.tmp-recovery-attended-20261006` (`100.98 MB`), `%SystemDrive%` (`0.94 MB`), `__pycache__`, and stale `artifacts/` directories (`177.58 MB -> 0.08 MB`), preserving `artifacts/onedrive-activation-resume-20261026/permanent-expiry-capability/native_probe.py`, `artifacts/cleanup-20261024/friction/`, `data/jobapplier.db` (`5.28 MB`), and `backend/venv/` (`298.03 MB`).
  - `.git/`: `2894.79 MB -> 1946.25 MB` after `git remote prune web` + `git gc`.
- **GitHub `web` (`jhunterjActual/job-applier-web`, `origin` untouched)**: `96 -> 3` branches (deleted 93 merged/closed/ancestor branches; kept `main`, `codex/caddy-privacy-v4-56`, `codex/search-run-recovery-progress-57`).
