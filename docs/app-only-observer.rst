Application-only observation: inactive integration contract
============================================================

This change does not deploy the application or commission a producer. The
tracked full controller has no app-only phase, and the default health route
only returns status, timestamp, build_sha and deployed_sha. Those fields
cannot distinguish a completed app-only update from a rollout in progress,
a failed release or an unrelated old marker. Never synthesize this receipt
from them. No journal, flag, marker, backup or host file is changed here.

GitHub outcome
--------------

The same deploy job, exact main push CI/readiness gates, read-only permissions,
HTTPS origin, request bounds, concurrency and 112-minute observation ceiling
remain. The normal all-role success path still requires both exact SHA fields.
A stale marker alone still waits. Without a producer and explicit v1 opt-in
nothing can emit the new message.

With an approved receipt, the first matching poll emits a fixed error
annotation: "Application updated, backups paused. Full deployment not
verified." It exits nonzero. This intentionally makes the existing job
and workflow fail, not pass, skip, or conclude neutral. Never make a
downstream release depend on the annotation or workflow completion alone.
Repository branch protection is independent; this PR does not enable it.
An observer failure is not a request to retry the deployment.

Any app_only_release field blocks a full success from that response,
even when malformed or contradictory. Missing, invalid, expired or
cross-attempt evidence cannot trigger the early exit. A later conventional
response without the field can still pass. No raw body or journal data is
printed.

Producer prerequisite, subject to separate review and approval
--------------------------------------------------------------

1. Review the actual installed app-only controller and journal schema first.
   The pure function in deploy/app_only_receipt.py takes normalized inputs;
   it neither reads the journal nor claims those field names exist there.
   Only the trusted controller may create current and terminal observations.
   While holding its existing serialization boundary, bind the successful
   main push Cloud readiness run ID and run_attempt to the release attempt
   at admission. Never backfill an older attempt with a later check ID.
2. After the durable APP_COMPLETE_BACKUP_PAUSED transition and readback,
   correlate the exact attempt, SHA, immutable candidate image, readiness
   run and attempt. Require the still-current intentional pause, no failed
   or superseding attempt, and verified healthy API, monitor, scanner and
   Telegram roles on that candidate. A same-source rollback Bridge is not
   a candidate. If any property is missing or unknown, do not publish.
   Revalidate before each short-lived observation; never refresh the
   timestamp of a cached claim. Use integer UTC epoch seconds. See the
   synthetic observation() fixture in test_deployment_observer.py.
3. Expose only the projection (never the private input records) as
   app_only_release on the existing exact HTTPS /health response with
   status ok, the candidate build SHA and a distinct valid prior full
   marker. Require a protected controller-owned handoff that the app
   cannot write, no caching, and atomic invalidation before another attempt,
   failure, rollback, pause change or return to full mode. Do not mount the
   journal, credentials or Docker socket into the API. Attempt hashes are
   correlation tags, NOT signatures. If the origin cannot guarantee trusted
   provenance, do not opt in. No new endpoint or write permission is needed
   by the observer.
4. Only after independent proof of this handoff and explicit rollout
   approval, the non-secret Actions variable AI_TRADER_APP_ONLY_RECEIPTS
   may be set to v1. Check its effective value including inherited settings.
   It is not set by this PR. The consumer requires a receipt observed within
   60 seconds, matching triggering readiness run and attempt, and matching
   current/completed attempt tags. Never shorten the full rollback window,
   mark the old attempt complete by hand, or clear a failure latch.
   Roll back the optional observer path by withdrawing the variable and
   projection; leave the full marker and backup controls unchanged.

Offline verification
--------------------

Run python -m pytest service/server/tests/test_deployment_observer.py -q.
The harness executes the exact inline workflow with a virtual clock and
synthetic responses only. The projector runs on synthetic evidence. There
is no live controller, credential, provider, or real deployment test.

Offline admission boundary
--------------------------

The inactive helper in ``deploy/app_only_admission.py`` uses the existing
trusted pull controller's deployment lock, protected read, strict JSON and
atomic write primitives. It has no CLI, registered caller or HTTP handler.
The installed app-only operator is separate and is not distributed here.
This module must not replace the operator's exact-main and tree checks,
protected check-file validation, image and rollback checks, migration,
pause verification or application readiness logic.

* For a future **new** release, under ``locked(controller)`` instead of a
  second deployment lock, first perform the existing protected admission.
  Pass ``begin`` only the trusted plan's build_sha, tree, immutable
  candidate_image and previous_image, ci_and_readiness name-to-run-ID map,
  and a separately pinned positive readiness_run_id and readiness_run_attempt.
  The run ID must occur exactly once, under the exact workflow name
  ``Cloud readiness (no deployment)``. Before integration verify the installed
  operator's map keys and any explicit trusted translation. Never infer a
  workflow from an ID, position or alias. No fields come from clients.
  A legacy record containing only IDs is insufficient. Do not upgrade it.
* The helper refuses redirects and independently checks the current GitHub
  run over verified HTTPS, including repository, workflow ID and path, branch,
  push event, exact SHA, successful conclusion and exact attempt. It binds
  these pins and a fresh 128-bit attempt to ONE private, cross-version fence.
  Write the returned attempt_id, started_at and readiness_run_attempt into
  the new protected journal before REPLACING, and verify the durable readback.
  Use the same lock throughout. The fence is not the journal. A crash between
  writes cannot promote the old journal: it lacks that exact new attempt.
* Before any replacement, failure, rollback, pause change or full takeover,
  all operator paths must withdraw publication and invalidate the fence
  under the same lock. A new begin tombstones the old binding before lookup.
  A failed precondition must never trigger an unbound replacement. A failure
  in observation is not a reason to bypass or obstruct emergency rollback.
* For each proposed projection, re-read trusted current state and the
  durable terminal record under lock. Pass ``receipt`` the current input
  described above plus operator_checks_verified=true only after independent
  verification of all original source, roles, backup/pause, rollback and
  migration checks. The terminal projection must carry its own original
  build_sha, tree, candidate_image, previous_image, ci_and_readiness, phase,
  completed_at and the three persisted ticket fields. Normalize timestamps
  to integer UTC seconds from timezone-aware records, never from file mtimes.
  Do not splice fields from the fence into old evidence. The helper checks
  the current run again and calls the existing redacting projector.
* Missing or ambiguous data, a busy lock, changed workflow, rerun, network
  error, quota exhaustion, storage fault or any exception means NO receipt.
  Never retain the previous response as a fallback. This is not an API
  poller: a future trusted publisher must bound issuance and GitHub usage
  outside the public request path. Do not issue GitHub calls per /health hit.

The offline tests use a disposable directory, native Linux flock and atomic
writes, a substitute for root-only metadata reads, and synthetic GitHub
responses. Real installed adapters, invalidation hooks, protected publication
and network behavior remain unverified. No activation is part of this change.

Dormant API receiver
--------------------

The API-only setting ``AI_TRADER_APP_ONLY_HEALTH_MODE`` is absent by default.
Absent or empty retains the four-field response with no publication I/O.
An unknown nonempty mode returns a null app_only_release. The only supported
mode, ``v1``, is **not commissioned**. It is independent of GitHub's observer
opt-in. No setting, mount, permission or rollout is supplied here.

For a future reviewed integration the Linux API needs a dedicated local
directory mounted read-only at ``/run/ai-trader-health``. Mount the directory,
not an individual file: a file bind can pin a superseded inode. Never use
the worker-writable runtime volume or expose the controller's private state.
Only a trusted publisher can write here. The directory and its single
publication ``release.json`` must be root-owned, not writable by group or
other, and readable by the API. Verify the effective mount and API identity;
a read-only filesystem flag alone does not establish publisher provenance.
Use an atomic same-directory rename with durable file and directory sync.

The receiver reopens and checks the current file on each request, with a
4096-byte bound. It sends Cache-Control: no-store when commissioned. There
are three publication states; the file format is a **proposed handoff**,
not a description of an existing operator:

* Before every replacement, retry, failure, rollback, pause transition or
  full takeover under the shared deployment lock, withdraw any previous
  publication, including conventional mode, using
  ``{"version":1,"state":"WITHHELD"}``. This returns app_only_release=null,
  as do missing, untrusted, changed, malformed or expired files. The observer
  cannot accept either a degraded or a full release on this response.
* Only the exact fresh redacted receipt from the admission helper is valid
  for a paused release. Its SHA must match the API build and differ from
  a valid previous full marker. No restamping. The GitHub observer checks
  its own triggering run and attempt. Its degraded outcome remains nonzero.
* **Only after** the full controller's durable COMPLETE and independent
  full verification, the publisher may hand back conventional mode with
  exactly ``{"version":1,"state":"CONVENTIONAL","build_sha":"<full SHA>"}``.
  The API omits the optional field only if the record, build and full marker
  all match. It cannot write a marker or approve a release. Handback remains
  in effect until the next mandatory withdrawal. An absent file is never
  handback. Do not disable the receiver to bypass a pending handback.

Keep this off until both a trusted, non-caching endpoint and protected
publisher are proven. Verify every deployment path, including backup resume,
participates in shared-lock withdrawal. Do not assume an earlier one-off
operator is the next release path. Test rollback and full handback separately
before activation. Native file tests use a temporary directory, synthetic
owner and read-only flags, FastAPI's test client and the exact observer;
they cannot establish any of these host properties.
