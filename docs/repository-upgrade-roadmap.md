# AI-Trader engineering review and upgrade roadmap

Baseline: `origin/main` at `e294710` (December 12, 2026). The tracked tree
contains 879 files. The review mapped the full tree, then sampled operational
entry points and tests by subsystem. It was not a line-by-line audit of every
asset, historical report, vendored file, or experiment. No production access.

## Review map

| Area | Evidence inspected | Main recommendation |
| --- | --- | --- |
| FastAPI, SQLite/PostgreSQL and worker roles | `service/server/config.py`, `database.py`, `cloud_runtime.py`, `tests_pg/conftest.py` | Isolate pytest before collection; exercise the real PostgreSQL compatibility gates separately. |
| News, model routing and Telegram | `news_pipeline.py`, `news_quality.py`, `news_events/control.py`, `scanner_engine.py` and news test fixtures | Fence the actual send path and reconcile ambiguous delivery without blindly replaying. Preserve signed numbers/Unicode and reject implausible source timestamps. |
| Quote and paper execution | `scanner_engine.py`, `operation_mode.py`, `test_scanner_engine.py` | Make the timestamp check atomic, distinguish unchanged from written, and reject off-grid five-minute inputs at the provider boundary. No strategy or fill-policy changes in this PR. |
| Dashboard and Mini App | `ScannerDashboard.tsx`, `readPoller.ts`, `signalPresentation.ts`, `scannerNavigation.ts`, frontend synthetic tests | Preserve monotonic quote timestamps and distinguish stale, unknown and disabled from empty. |
| CI, packaging and deployment | `.github/workflows/`, `Dockerfile`, `.dockerignore`, `deploy/`, `scripts/readiness_pg_shards.py` | Gate Pages upload on regression tests. Review allowlist packaging with synthetic canaries in a disposable context; preserve exact-commit release gates. |
| Research, diagnostics and docs | `research/README.md`, comparison fixtures and tests, `diagnostics/`, and local paper operations docs | Keep research runs reproducible/offline, label historical data separately, and document the current fork's entry points rather than upstream defaults. |

## Implemented in this change

- Use the existing frontend regression suites before uploading the Pages
  artifact, so an independent Pages run cannot skip them.
- Queue a fresh dashboard read after restarting before an old abort settles.
  A new synthetic regression reproduced the missing immediate read first.
- Link filled signals to the visible open or historical trade, not a nonexistent
  signal card. Preserve the Mini App flag without passing unrelated query data.
- Set test-only environment defaults before pytest collects application
  modules. A subprocess test uses a disposable checkout with fake credentials
  and sentinel paths, confirms the deployment .env is ignored and .env.example
  is readable, and preserves opt-in TEST_POSTGRES_URL.
- Document local validation and its limits in `service/README.md`.

## Next PRs, in order

1. **Reliable observations:** use an atomic conditional quote upsert on normalized
   observation time; compare both response streams before updating the UI. Keep
   source-specific age policy and tested distinctions between a fallback bar,
   an observed quote and a synthetic entry price. Test repeated, delayed and
   concurrent quotes plus off-grid input without altering paper fills.
2. **Reliable notification delivery:** use explicit claimed/dispatching states
   and compare-and-set updates, keep unknown acknowledgments from auto-replay,
   and re-check mode, cutoff and source timestamp immediately before dispatch.
   Test mocked ACK-then-crash and clock advancement. Handle preserved historic
   notices and replay behavior before enabling any transition.
3. **Data-correct presentation:** show unknown vs verified zero and disabled/
   news-only vs disconnected. Retain loaded contiguous news pages across polls;
   batch dashboard related lookups and add query budgets before paginating
   closed/history rows. Never truncate active positions.
4. **Packaging and evidence:** verify allowed build inputs with canaries in an
   isolated Docker build; add CI regression for synthetic config/test discovery.
   Validate PostgreSQL migrations/rollback and Docker on a disposable Linux
   runner. Keep native publisher, archive, and production deployment unchanged.

## Release gate

Review both behavior and test scope before merging. Require CI and Cloud
Readiness green at the exact candidate SHA. PostgreSQL, container and any
end-to-end live delivery claims are not verified locally by this change.
Do not deploy or enable real trading from this branch.
