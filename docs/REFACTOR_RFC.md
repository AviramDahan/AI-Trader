# AI-Trader refactor RFC

Status: proposed; this PR changes documentation only. Baseline:
`e294710179a38a07f139ea8d7f68802e1eff1d4b` (main, 2026-12-12).
[Draft #187](https://github.com/AviramDahan/AI-Trader/pull/187) is a separate
first batch of improvements; this plan does not presume it is merged.

## Decision

Keep one deployable application with explicit worker roles and modular
boundaries. Refactor along stable seams, not as a rewrite or a service split.
First record current behavior, then introduce typed boundaries around read
paths and pure decisions, then migrate stateful writers one at a time.
The first implementation PR should establish reproducible fixtures and
runtime contracts, with no changes in production behavior.

This is a static, risk-based review, not a claim of an outage, performance
baseline, verified profitability, or end-to-end live delivery. At this snapshot
the tree has 879 tracked paths, including 334 Python and JavaScript test files.
Examples of concentration: scanner_engine.py (2,432 nonempty lines),
news_pipeline.py (2,539), database.py (1,994), and the React ScannerDashboard
(618). These figures identify seams to inspect; they are not goals to minimize.

## Architecture: current evidence and target responsibilities

| Area | Current seam | Target contract |
| --- | --- | --- |
| Process and API | [cloud_runtime.py](../service/server/cloud_runtime.py), [main.py](../service/server/main.py), [routes_scanner.py](../service/server/routes_scanner.py) | Composition layer owns configuration and process roles; FastAPI handlers validate inputs and call domain services. No scheduler or provider I/O from a read-only handler. |
| Market observations | [scanner_engine.py](../service/server/scanner_engine.py), [stock_scanner.py](../service/server/stock_scanner.py), [market_intel.py](../service/server/market_intel.py) | Distinguish quote, completed bar, and simulated entry mark. Observation carries source, observed-at UTC, published timestamp where applicable, freshness reason, and quality. Repository atomically rejects older writes. |
| Paper ledger | [scanner_engine.py](../service/server/scanner_engine.py), [database.py](../service/server/database.py), [entry_strategy_execution.py](../service/server/entry_strategy_execution.py), [operation_mode.py](../service/server/operation_mode.py) | Separate admission, fill decision and persistence. Pure decision plus one transactional state transition with durable event ID. Compare state on replay rather than recomputing old inputs. |
| News | [news_pipeline.py](../service/server/news_pipeline.py), [news_events](../service/server/news_events), [news_evidence.py](../service/server/news_evidence.py) | Normalize provider evidence, identify event and version, project editorial outcome, and dispatch as distinct stages. Preserve source/attribution and distinguish exact replay, correction and new event. |
| Inference | [ai_routing.py](../service/server/ai_routing.py), [ai_provider.py](../service/server/ai_provider.py), [news_call_context.py](../service/server/news_call_context.py) | Explicit router result types for success, retryable transport issue, terminal provider/quality issue, budget denial and deliberate hold. Keep model output separate from billing metadata and trusted source data. |
| Delivery | [news_events/control.py](../service/server/news_events/control.py), [scanner_engine.py](../service/server/scanner_engine.py), [news_publication_receipts.py](../service/server/news_publication_receipts.py) | One writer per topic, durable claims and receipts, explicit ambiguous outcome, and last-moment publication policy checks. |
| Dashboard | [ScannerDashboard.tsx](../service/frontend/src/ScannerDashboard.tsx), [signalPresentation.ts](../service/frontend/src/signalPresentation.ts), [readPoller.ts](../service/frontend/src/readPoller.ts) | API read DTOs, selectors and view/poller state separated. Monotonic quote updates and explicit unknown, stale, disabled, retained and verified zero states. |
| Release & research | [ci.yml](../.github/workflows/ci.yml), [cloud-readiness.yml](../.github/workflows/cloud-readiness.yml), [Dockerfile](../Dockerfile), [research](../research) | Exact-commit verification, separate code and runtime data, deterministic research snapshots, reproducible dependency baselines and documented rollback per role. |

## Order of implementation

| ID / priority | Proposed PR and owner boundary | Acceptance and dependencies |
| --- | --- | --- |
| A0 / P0 | Behavior inventory; fixture harness. Record startup modes, routes, output schemas and roles. Snapshot existing paper fill decisions, canonical/legacy news, alert and admin read shapes. Use synthetic clocks, fixtures and provider stubs. | Run twice with the same seed and immutable fixture data; compare normalized results, excluding generated timestamps/IDs only by explicit rule. At minimum compare paper ledger totals, event/receipt counts and key API contracts. Separate organic live output from test assertions. Reuse #187 isolation if merged. |
| A1 / P0 | Test and release containment. Cover no deployment credentials or production database during collection; make test discovery explicit and independently gate CI/Pages/Cloud Readiness. Keep Linux and Windows-supported entry points documented separately. | Deliberately synthetic environment/file canaries are never read, Tests use disposable Postgres schemas, container input audit excludes generated data while preserving SQL modules. All gates attach to the exact commit. No live smoke from a feature branch. |
| A2 / P1 | Market observation seam. Normalize UTC timestamps, preserve provider/source metadata, mark completed intervals and reject malformed observations. Use an atomic conditional compare/write and truthful unchanged vs updated counts. | Older and same-timestamp refresh cannot regress a newer stored quote; race two writes in Postgres and replay under SQLite fixtures. Reject off-grid bars at ingestion without moving paper cursors. Preserve source-specific fallback policy and clearly label fallback. Requires A0. |
| A3 / P1 | Paper execution seam. Extract a pure transition function around the existing fill contract with transactional order/position/ledger writes and identified side effects. Separate provider timing and configuration from entry/exit policy. | Golden replay reconciles ID, position, realized proceeds/fees, and fills; duplicate/reordered events cannot change totals, and legacy/unverified values remain unverified. Tested same-bar ordering, partial exits and restart handling. No rule, allocation or leverage changes. Requires A0/A2. |
| A4 / P1 | News identity, timeline and evidence. Keep provider data immutable, introduce a normalization contract for signed quantities, Unicode and precision timestamps. Separate identity from revision and age gating. | Exact duplicate yields no new analysis/publication; distinct signed values or substantive corrections retain independent versions, future-dated rejected input cannot mutate existing evidence; archived timing corrections stay admissible when intended. Preserve old keys during comparison. Requires A0. |
| A5 / P1 | Delivery state machine. Separate claim, attempt, acknowledged receipt, definitely retryable rejection and unknown outcome. Enforce one publisher, current mode/time gate and non-news compatibility. | Fault injection in disposable fixtures before I/O, after mock acceptance and before persistence, lease expiry and stale worker retry. No second automatic send under ambiguous acceptance; expose unknown for reconciliation, never falsely claim sent. Preserve explicit retry-after handling. Requires A0 and stable event keys from A4; can land independent state tests sooner. |
| A6 / P1 | AI boundary. Type stage inputs and provider outcomes; keep budget checks, provider telemetry, checkpointing and acceptance separate. Deduplicate first-draft and bounded correction only under existing policy. | Known malformed telemetry must not crash a valid result or invent cost; failure retains original stage classification. Checkpoint resume preserves attribution and logical repair budget. Assert exact fallback and configured rate policy with mock providers. Requires A0; parallel with A2/A4. |
| A7 / P2 | Dashboard projection and UX. Batch lookups by page/ID, preserve all active positions, paginate historical lists only after projection parity. Share the freshness policy with the quote endpoint and treat browser response order explicitly. | At 1/100/500 fixtures, add query-count and latency baseline; goal no per-row SQL for lookups and at least 50 percent fewer queries at 500 compared with recorded baseline, without contract drift. Newer quotes win in both arrival orders; unknown never rendered as zero. Exercise Desktop and Telegram Mini App transitions. Requires A2/A4; parity before pagination. |
| A8 / P2 | Observability and documentation. Distinguish producer heartbeat, fresh provider inputs, queue progress, editorial hold and failed delivery. Publish measured refresh/evidence age and isolation runbooks; keep old docs as explicitly historical. | Inject stale feed with recent process heartbeat, held vs terminal outcomes, and malformed timestamp fixtures; one bad row cannot hide other alerts. Record per-stage lag, attempts, abandoned claims, cache observation age and statement counts without raw source secrets. Requires health contract from A0 and stable semantics from A5/A6. |

## Unchanged invariants and checks

- Paper simulation only. No broker connectivity, real orders, sizing or
  strategy policy changes, or retroactive reconstruction of historical fills.
- Existing trading modes and news cutoffs remain authoritative. Compare
  presentation, logging and timestamps separately from economic outputs.
- One active sender/ledger writer; shadow computation has no network sends
  or accounting writes. Preserve site paths, deep links, Hebrew/RTL and
  authorization boundaries.
- Validate in the existing SQLite unit, PostgreSQL readiness, and browser or
  synthetic UI lanes; do not substitute one for another. Never copy real
  database, environment, keys, or Telegram sessions into fixtures.
- Baseline and accepted targets are separate. Targets here are proposed gates,
  not measured production improvements. Keep status counts explicit and
  retain checksums/diffs for comparisons.

## Rollout and rollback

1. For each implementation PR, stage characterization tests first, then keep
   old and new readers behind an adapter with offline parity until ready.
2. For schema-dependent work, use expand/contract. Add reversible structures
   first; preserve old readings and compatible writers through transition.
   Exercise restore and rollback with disposable data before adopting any
   writer. Do not rename/drop existing columns or rewrite history during rollout.
3. Compare old/new reads on synthetic or approved scrubbed replay; when agreed,
   canary a single role. Stop on unaccounted ledger delta, newer timestamp
   regression, duplicate event/receipt, compatibility failure, or unexplained
   lag/error regression. Prefer switching back to the previous compatible code
   over a destructive data rollback. Never replay unknown delivery as a rollback.
4. Each implementation PR has its own review and release gate. This planning PR
   starts no CI manual job, migration, rollout, or service restart.

## Decisions before implementation

- Approve the source-specific freshness matrix and define how stale data is
  shown. Until then preserve conservative current gates.
- Choose operator reconciliation policy for ambiguous sends; default proposed
  behavior is no automatic replay after an unknown acknowledgment.
- Confirm the supported migration/rollback window and exact source of truth
  between legacy and canonical projections. Keep both pending evidence.
- Agree target query/latency budgets after recording fixture and representative
  baselines; do not optimize by excluding active positions or evidence.
- Choose what historical research tables to retain and which artifacts can be
  regenerated reproducibly; no deletion or sharing is part of this RFC.

## Evidence and failure cases to add to A0

- **Canonical delivery reconciliation:** inspect the transaction split between
  `news_events/engine.py:Pipeline.queue` and
  `news_events/runtime.py:queue_outbox`. A durable pending delivery is not the
  same as an outbox linkage. Characterize the restart after pending delivery and
  before linkage, then represent duplicate, policy suppression and actual
  linkage as distinct outcomes. Candidate contract: a stable logical delivery
  key links the projected version to its outbox row in one transactional
  boundary, or a deterministic reconciler repairs only missing links without
  replaying historical items.
- **Fenced late results:** exercise the success and error branches in
  `news_pipeline.py:_analyze_news_jobs` with a concurrent source revision and
  verify neither branch overwrites the newer version. Require the current
  version, expected phase and ownership token when applying a result.
- **Writer concurrency:** `scanner_engine.py:store_quote` feeds both the
  one-minute and five-minute paths. Treat the read-before-upsert comparison as
  a testable race, not as a production incident. Verify the newest admissible
  observation wins regardless of completion order, including mixed timestamp
  formatting. Make every changed/unchanged/invalid case countable.
- **Release trigger caution:** an eventual merge to main can activate normal
  automated workflows even for Markdown-only changes. Verify and plan the
  release process before merge rather than assuming docs imply no deploy.

## Sequencing and migration constraints from the detailed review

- After the characterization harness, split off three independently reviewable
  fixes ahead of larger module moves: A2a atomic observation writes, A4a stale
  analysis-result fencing, and A5a canonical delivery reconciliation. Start A8
  instrumentation alongside the harness. A5b lease/ack changes depend on a
  compatible schema/rollback plan, not a paper-ledger rewrite.
- In A2a, observation time is currently text. Compare normalized instants rather
  than lexical timestamps. Test two DB connections, equivalent offsets,
  subsecond ordering and malformed legacy values. Equal instants retain the
  stored row unless a separate rule is approved. A successful unchanged read
  is neither a write failure nor evidence of a new observation. In A2/A3,
  shadow-count bad bars before recovery decisions, not only at the fill function.
- In A5, distinguish continuous failback from an operator switch with workers
  stopped, and inspect `news_events/cutover.py`, `news_events/watch.py` and
  `news_events/integrity.py` together. Validate logical event/version/topic/epoch
  linkage; preserve dispatch semantics for digest, SEC and multipart journals.
  Record only a verified acknowledgment by the current owner. A send in flight
  at a cutoff cannot be recalled. An older worker must never reinterpret a new
  unknown outcome as an automatic retry. Confirm that public and private
  notification paths each satisfy their own contract.
- Start with existing schema-neutral data paths. `migrations.py` supports
  versions 5 through 7, while cloud runtime expects version 7 and automatic
  deployment rejects schema changes. For any later additive migration, verify
  compatible images and formats for both forward and backward restore, and
  enable the new writer only after separately approved migration. The trading
  snapshot intentionally does not restore delivery history: it is not an outbox
  rollback. Preserve the independent writer/accounting/role/pacing lock scopes.
- In A4, inventory differing legacy and canonical URL normalization before
  versioning identities. Compare candidate collisions and splits offline; never
  re-key published receipts in place. Replace global count comparisons used
  to infer ingest disposition with an explicit result from the transaction
  only after baseline parity. In A6, share attempt accounting rather than
  layering a generic retry over paths with different budgets. Separate wall
  time and monotonic latency, and recheck evidence age after inference.
- In A1, a package move must update the Docker context allowlist and then pass
  positive imports in the non-root image as well as negative synthetic artifact
  canaries. Compare PostgreSQL shard inventory hashes and counts. Do not launch
  the Windows supervisor for offline tests; use fake process/network adapters.
  Split test dependencies from runtime pins with a separate compatibility PR.
- In A7/A8, verify route reachability before moving legacy React code. Measure
  query scaling and establish API/projection parity before splitting endpoints.
  Preserve export schema and privacy options before removing duplicate research
  helpers. Historical cleanup is a separate policy and is not proposed here.
