Offline deployment timing report
================================

This is a read-only calculator, not an attestation, deployment command, or
permission to access a host. Run locally with Python 3.11 and one sanitized
UTF-8 JSON object on stdin (at most 32 KiB). It reads no files or environment
credentials, makes no requests and never changes a release or backup.
Do not paste a complete workflow payload, journal, command output, logs,
configuration, customer data, or recovery contents into this tool or CI.

The minimum input projects the two successful main push workflow records for one
commit. Include the optional observer only when its exact target SHA is known
from the triggering readiness run or explicit observer evidence. Do not infer
it from the current branch tip or from a workflow_run checkout. Example from
GitHub runs 42509855347, 42509855440 and 42510534908 on 8 November 2026::

  python3 -I -B scripts/deployment_timing_report.py < timing.json

.. code-block:: json

  {
    "checks": [
      {"name":"CI","head_sha":"85f5e37d131ea4480ec7509f5f73aaab41c3d1a0",
       "head_repository":{"full_name":"AviramDahan/AI-Trader"},
       "event":"push","head_branch":"main","conclusion":"success",
       "created_at":"2026-11-08T18:24:27Z","updated_at":"2026-11-08T18:29:42Z"},
      {"name":"Cloud readiness (no deployment)","head_sha":"85f5e37d131ea4480ec7509f5f73aaab41c3d1a0",
       "head_repository":{"full_name":"AviramDahan/AI-Trader"},
       "event":"push","head_branch":"main","conclusion":"success",
       "created_at":"2026-11-08T18:24:27Z","updated_at":"2026-11-08T18:32:41Z"}
    ],
    "observer":{"target_sha":"85f5e37d131ea4480ec7509f5f73aaab41c3d1a0","conclusion":"success",
                "created_at":"2026-11-08T18:32:43Z","updated_at":"2026-11-08T18:47:12Z"}
  }

This yields 494 seconds of parallel gates, 869 seconds of observer workflow and
871 seconds from final gate to observer completion. It took 1,365 seconds
from first check creation to successful observer workflow end.
Those include queue and cleanup. They do NOT show server duration, readiness
marker write time, or a checkpoint hit. A failed or cancelled observer gives
only its own workflow duration. No host success is inferred from it.

Optional host projections
-------------------------

Use only previously authorized evidence from a single deployment. See the
synthetic, executable example in
``service/server/tests/test_deployment_timing_report.py``. Preserve original
UTC clocks (Z or +00:00, up to six fractional digits). Keep only these fields:

* ``journal``: sha, attempt_id, new_image, phase, started_at, updated_at from
  deployment-attempt.json. The journal overwrites intermediate phases. Only
  COMPLETE yields an interval to journal completion. ROLLED_BACK is terminal
  failure, never success; ROLLBACK_DEFERRED and COMMITTING are not terminal.
* ``request``: state, requested_at, observed_at and spec (request_id, build_sha,
  image_id) from the same backup request. Only FAILED and VERIFIED_COMPLETE
  have final observation data; omit pending requests. For VERIFIED_COMPLETE
  include proof.success_at and proof.managed_request (request_id, build_sha,
  predeploy, started_at, finished_at). The post-lock managed interval is not
  the entire request window. Rejoins can increase the observation delay.
* ``candidate_startup``: only for an independently attributed candidate daemon
  event within that verified attempt. Supply sha, attempt_id, image_id and at
  from the correlated container and UTC event records, plus the logged backup
  value. For resumed_verified_predeploy include new_snapshot_created=false.
  startup_checkpoint_unavailable reports an exception, not proof of another
  export. Normal false returns can be silent. If uncertain, omit this object.
  A bare daemon log or same-SHA rollback Bridge is not candidate evidence.

Missing windows remain null. Never add overlapping intervals or substitute
the observer timeout for deployment time. Gates to journal start includes
timer wait and preparation. Request start to managed start includes launch
and contention. Backup observation to journal completion includes drain,
migration, health and commit. None isolates those components. The parser
does not verify image capabilities, encrypted delivery, rollback, service
health or release identity; all normal controls remain mandatory.

Unknown keys, duplicate JSON keys, mixed IDs or inconsistent clocks return
exit 2 without echoing the input. Omit unrelated or uncorrelated evidence
rather than inventing a missing timestamp. Do not combine different reruns.
