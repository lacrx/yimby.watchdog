# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# Agent Instructions

This repo is the ETL/pipeline layer for civic monitoring. It scrapes meeting agendas, transcribes video, extracts structured data (JSONL), and manages the transcription backlog. It does NOT generate prose analysis or advocacy intelligence — that lives in `yimby.analysis`.

## Architecture

**What actually runs:** the local `civic-pipeline` cron does scraping and extraction: `local --deep --extract-until 4` nightly at 1am, and `local --deep --hot-only` at 6pm Tue–Fri. `escribe-sweep` runs at 4:17, 8:17, 11:17, 14:17 and 21:17 to retry Cloudflare-blocked eScribe downloads. `burn-governor` runs every 15 minutes from 1 to 6 AM, 10 AM to 5 PM, and Friday 6 to 11 AM. It reads `claude-usage` and works the cold queue only while the week is behind pace, on 1 to 8 workers steered to spend the 5-hour window's room by its reset; it waits while the pipeline runs. By day it starts only after 15 idle minutes and stops when the plan is in use elsewhere. Its rules are in `burn_governor.py`.

**Config:** Jurisdiction-specific settings (city name, council roster, feeds, advocacy lens) live in AWS SSM Parameter Store. Local dev uses `config.local.yaml` fallback. `agencies.yaml` is the structural scraper registry (platforms, URLs, bodies). See `config.py` for the loader.

**Key files:**
- `agencies.yaml` — agency registry (platform, base_url, enabled, bodies, lookback)
- `config.py` — SSM/YAML config loader (cached, ~50 lines)
- `config.local.yaml` — local dev config (gitignored)
- `civic-pipeline` — the local orchestrator cron runs (scrape, permits, merge, extract, S3 sync, doctor)
- `escribe-sweep` — retries eScribe downloads blocked by Cloudflare
- `lib/cf_bypass.py` — Playwright session that solves the eScribe Cloudflare challenge
- `pipeline_doctor.py` — post-run diagnostics; `--dry-run` writes nothing
- `civic_utils.py` — shared utilities (PDF extraction, text processing, agency helpers)
- `lib/storage.py` — storage abstraction (local filesystem or S3 via `WATCHDOG_S3_BUCKET`)

## Common Commands

```bash
# Activate venv (required for all commands)
source .venv/bin/activate

# Run full pipeline locally (legacy orchestrator)
./civic-pipeline local --deep --years 1

# Run pipeline with extraction cap (ALWAYS use --extract-until for manual runs)
./civic-pipeline local --extract-until 20

# Fetch building permits (incremental, current year)
python scrapers/etrakit.py fetch                           # Oceanside (eTRAKit)
python scrapers/etrakit.py fetch --year 2025
python scrapers/etrakit.py fetch --full                    # full rescan
python scrapers/arcgis_permits.py fetch                    # Carlsbad (ArcGIS)
python scrapers/arcgis_permits.py fetch --agency carlsbad --full
python scrapers/arcgis_permits.py stats --agency carlsbad  # permit summary

# Fetch planning projects (development plans, density bonus, CUPs, etc)
python scrapers/etrakit.py projects
python scrapers/etrakit.py projects --year 2025

# Run extraction on new documents
python transforms/extract_structured.py

# Merge documents into meetings, then roll up
python transforms/meeting_merge.py
python transforms/monthly_rollup.py

# Build unified housing projects (cross-references all sources)
python transforms/housing_projects.py          # build if stale
python transforms/housing_projects.py --stats  # show match rates + top projects

# Pipeline health checks
python pipeline_preflight.py
python pipeline_doctor.py
python scripts/watchdog_report.py --days 7    # how it ran: runs, errors, new docs, backlog, burn (JSON, read-only)

# Estimate extraction volume for rollout planning
python pipeline_estimate.py                    # tallies since earliest enabled_date
python pipeline_estimate.py --days 14          # last 14 days
python pipeline_estimate.py --csv              # CSV for spreadsheets

```

## Reliability Conventions

Follow these when adding or changing a scraper or pipeline phase. README.md "Reliability Conventions" has the full list.

- Never swallow errors into "no data". Log `ERROR: ...` and return nonzero; `run_with_timeout` in `civic-pipeline` propagates the rc and logs the failure.
- A listing that parses 0 meetings is a failure: print `ERROR: <agency>: listing parsed 0 meetings` and exit 3.
- Record cancelled meetings with `cancelled: true` instead of skipping them; mark duplicate rows with `superseded_by`.
- Use `civic_utils.RECHECK_DAYS` for any "keep rechecking for docs" window. Don't hard-code day counts.
- Validate downloads (`%PDF` magic) before writing to `data/`; `download_pdf` already does this.
- Every failure is recorded twice: the `ERROR: ...` text line as before, and a JSON record in `data/pipeline/errors.jsonl` carrying the run id. Write one with `civic_utils.log_failure()`, or `python3 -m civic_log fail --agency <slug> --phase <desc> --rc <n>` from shell. Never add a third place that records failures; `preflight-health.json` reads errors.jsonl.
- With `SENTRY_DSN` set, every `log_failure` also goes to the factory's GlitchTip, one issue per agency and phase. Pass a phase's log with `--log-tail <file>` (shell) or `detail=` (Python); the tail goes to GlitchTip only, never errors.jsonl. A failure the doctor must not judge a run by (escribe-sweep, S3) uses `civic_log report` / `civic_utils.report_failure`, which sends to GlitchTip and writes nothing locally. A caught exception the code survives goes through `civic_utils.report_exception`, once per raise site per process. A shell WARNING that the pipeline survives uses `phase_warning` in civic-pipeline, which keeps the line's text and adds the record.
- **A fixture is either a DOCUMENT fetch or a LISTING fetch, and the two get opposite checks.** `save_failure_fixture` records which in `phase`; a fixture captured before 2026-11-22 has none and falls back to the response Content-Type. Never guess: `replay_failure.py` and `fixtures.py add` both refuse a fixture whose kind is unknown rather than pick one. The first real fixture the pipeline ever produced was a Del Mar meeting-cancellation `.docx`, and the listing-parser-for-everything version of the replay reported `REPLAY FAIL: listing parsed 0 items` for it. Nothing was broken.
- `fixtures/` is the committed regression corpus, and `python3 scripts/fixtures.py check` is the gate, exit 1 on any mismatch. A listing fixture must parse the exact count in `expect_items`; a document fixture must still classify as the `expect_document` label and verdict it was promoted with. Promote a real failure with `scripts/fixtures.py add <failure-fixture>`; re-record a listing expectation with `--expect N` once the parser is fixed, and re-add a document fixture when its verdict legitimately changes, so every bug fixed becomes a permanent regression case. `.github/workflows/fixtures.yml` runs `check` on every push, so this is a gate rather than a habit.
- A failed HTTP exchange also saves a fixture under `data/pipeline/failures/<run_id>/`, and `python3 scripts/replay_failure.py <fixture>` replays it offline. Exit 0 is usable, 3 is broken, **4 is a valid document of a type the pipeline does not support, which is a decision and not a bug**, and 2 means the fixture itself is unusable. Keeping 4 separate from 3 is the point: an agent told "broken" about an intact `.docx` will go and rewrite a working parser. Since 2026-11-28 `download_pdf` keeps a readable `.docx` as `<stem>.docx` plus its text as `<stem>.txt`, so a `.docx` replays as 0; `.doc`, `.xlsx` and `.pptx` are still 4. Credentials are redacted at capture time by `civic_utils.REDACT_HEADERS`: add to that set before adding a header to a fixture, because fixtures sync to a versioned S3 bucket where an overwrite does not remove the old object.
- **The doctor reports only silent failures, to GlitchTip.** A failure that raises already reaches GlitchTip. So `pipeline_doctor.py` does not re-read errors.jsonl or the ERROR lines. It checks for data that silently stopped: quiet agencies, stale permits, the coverage gap, stalled extraction and a lapsed sign-in. It still applies its safe self-heals: skip markers, splits and date backfill. At the end, `report_findings` sends each `loss` or `unknown` finding to GlitchTip as its own issue. The fingerprint masks digits, so a moving date stays one issue. **Adding a finding means adding a pattern with its reason** to `scripts/alert_triage.py`. Without one, the finding is `unknown` and is sent, which is the loud direction on purpose. `tests/test_alert_triage.py` holds the class of every shape the doctor can emit.
- The venv lives at `.venv`. If the repo is moved or renamed, fix it or console scripts like `yt-dlp` break on stale shebangs. Rewrite the old path in `.venv/bin/*` and `.venv/pyvenv.cfg`, or rebuild from `pip freeze` output (requirements.txt omits optional transcription packages like faster-whisper).

## Where to Find New Sources

`sources/san-diego-county/` lists every public body in the county with its agenda page, ranked by YIMBY value. Read it before adding an agency or body to `agencies.yaml`, and update its `stored` column in the same change.

## Data Layout

All data lives in `data/` (gitignored). Structure per agency:
```
data/{agency_slug}/
  documents/          # Raw scraped text (agendas, staff reports)
  doc-index.json      # Document metadata index
  state.json          # Scraper state (last-seen markers)
  permits/            # Building permits + planning projects ({platform}-permits-{year}.jsonl)
data/structured/      # Extracted JSONL (meetings-combined, all-records)
data/structured/housing-projects.json  # Unified housing projects (cross-ref all sources)
data/exports/         # Parquet files for DuckDB queries
data/transcripts/     # Transcripts: free host captions (fetch_captions.py, nightly) or Whisper
```

Permits and planning projects are standalone structured data (type, description, status, dates) — they do NOT go through `claude -p` extraction. Meeting documents do. Building permits use `{platform}-permits-{year}.jsonl` (e.g. `etrakit-permits-2026.jsonl`, `arcgis-permits-2023.jsonl`), planning projects use `{platform}-projects-{year}.jsonl`. `housing_projects.py` cross-references permits, planning projects, HCD APR filings, and meeting extractions into a unified entity per named project.

## Platform Scraper Modules

Each scraper in `scrapers/` implements a platform adapter, chosen by the `platform` field in `agencies.yaml`. Supported meeting platforms: `legistar_html`, `legistar_odata`, `escribe`, `civicplus`, `civicclerk`, `granicus`, `swagit`, `carlsbad_cms`, `laserfiche`, `primegov`, custom HTML. Permit platforms (dispatched by `permits.platform`): `etrakit` (Oceanside), `arcgis` (Carlsbad; generic for any ArcGIS Feature Service).

eTRAKiT hosts are chosen per run, not trusted: each command tries `permits.base_url` then each `permits.mirrors` entry and uses the first that returns our newest stored permit unchanged. A fallback is an `etrakit host` record in errors.jsonl (degraded); no qualifying host exits 1 (loss). A mirror's `tls_name` verifies its certificate against another name, for an origin carrying the public name's cert. If the city moves eTRAKiT, add the new host as a mirror; a stale copy listed there is skipped by itself. The doctor flags any permit agency with no newly applied permit in `permits.stale_days` (default 14) as loss; `permits.known_stale: "<reason>"` turns that into a note (Carlsbad's ArcGIS feed, frozen since 2024-01-14).

`civic_utils.py` provides shared helpers: `load_agencies()`, `agency_data_dir()`, `permit_jsonl_files()`, PDF-to-text, content hashing.

## Related Projects
- `yimby.analysis`: downstream analysis — executive summaries, council member profiles, leadership grading. Reads from this repo's `data/` directory
- `stoside.data`: municipal fiscal intelligence, budget/CIP/vote history

## Knowledge Base Repos (upstream, read-only)

Two external repos own all reusable knowledge — articles for context and Claude Code skills for session-level tooling. Fetch articles from them as needed; skills are handled by the Claude Code system, not by pipeline code.

- **`lacrx/policy-knowledge-docs`** — policy articles and skills. Articles: CA housing law enforcement, PRA strategy, fiscal productivity analysis, crash data methodology. Skills: `draft-pra-request`, `fetch-policy-bundle`, `evaluate-crash-study`.
- **`lacrx/agent-knowledge-docs`** — engineering articles and skills. Articles: AWS deployment, Fargate, SDK patterns, testing. Skills: `scaffold-fastapi`, `provision-fargate-task`, `ecr-push-deploy`, etc.

### Fetching Articles

Both KBs use the same discovery flow. Fetch articles for context during planning and implementation — not skills, which are loaded by Claude Code automatically.

```
gh api repos/lacrx/{repo}/contents/{path}?ref=main -H "Accept: application/vnd.github.raw+json"
```

1. Fetch `QUICK-REF.md` first. Find the row matching the task's topic.
2. Extract the article path from the matched row and fetch it.
3. If no match, fetch `TOPIC-INDEX.md` and retry.
4. If still no match, continue without KB.

### When to Fetch Which

- **Engineering KB** (`agent-knowledge-docs`): infrastructure, deployment, cloud services, testing patterns, frameworks. Fetch once during planning.
- **Policy KB** (`policy-knowledge-docs`): housing law, land use, transit, municipal governance, advocacy, PRA strategy. Fetch **whenever relevant** — during extractions, analysis, drafting, evaluation, or any policy-adjacent work.
- **Skip both**: GIS/spatial analysis, pure data pipeline code that doesn't touch infrastructure or policy.
