Application-only observation: inactive integration contract
============================================================

This change does not deploy the application or commission a producer. The
tracked full controller has no app-only phase, and the tracked health route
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
