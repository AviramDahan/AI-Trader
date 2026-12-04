Evidence-based publication gate
===============================

The gate evaluates the original headline and retained facts after the
existing translation, evidence, assignment, freshness and duplicate checks
have established a publication candidate. It has no model calls. A factual
decision carries an excerpt, a reason and the intended audience.

* Direct news reports a concrete, timely change for its intended audience.
* An hourly item adds a documented fact with lower urgency. The existing
  hourly-only Yahoo rule and separate analyst and earnings topics apply.
* A confident hold removes known noise, confirmed misassignment or unusable
  source material. The article and the reason remain available to operators.
* Undecided broad news gets an automatic check for an explicit economic
  result or completed company action in the original headline. A match can
  enter the hourly digest. If evidence is still insufficient, the completed
  news job retains the reason and leaves the outbox empty. A source update
  that changes the article's retained facts can be evaluated through normal
  ingestion. This check adds no model calls or periodic review queue.

The news-only Phase 1 publisher uses
``TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED``, which defaults to false. Enable it
together with the hourly digest in the existing translation-only flow. A
gate-created summary is versioned, rechecked at dispatch and cancelled when
the gate is disabled. Evaluation uses retained source snapshots and
recorded receipts, with no new provider fetches.

Attributed central-bank remarks from the same source hour can share a short
bulletin. The first queued remark gives related remarks 18 minutes to arrive.
Primary rate decisions retain their immediate route. Repeated GDP forecasts
for the same fiscal period and value use the version with the explicit prior
value when available. Distinct periods, changed forecasts and new source
detail remain eligible.

General news, watchlist news and specialist topics served by the same
publisher share a bounded, versioned record of confirmed sends. Direct
notices and summaries use the real Telegram destination and active audience
when matching a repeat. The record retains hashes of original evidence and
is updated in the same transaction as the delivery acknowledgement. It
recognizes repeated source copy despite relay prefixes, basic wording
variants or a different publisher. A new figure, period, correction,
different audience or missing delivery proof keeps the ordinary route.

Recognized remarks from a named company appearance can also share a short
bulletin. The existing material-event checks keep independently important
decisions and announcements on their ordinary route.

Evaluation
----------

1. Freeze samples from direct receipts, acknowledged digest members, older
   digest candidates and retained articles without a linked receipt. Report
   these cohorts separately. A digest page receipt alone does not prove its
   candidate articles were shown.
2. Label original source material before scoring. Distinguish urgent,
   useful, noise, uncertain and specialist material. Separate calibration
   and evaluation samples. Record repeat event families explicitly and
   include synthetic pairs that put near-miss wording on both sides.
3. Compare useful items held or demoted, known noise removed or promoted,
   specialist route retention and the number of undecided items separately.
4. Exercise delivery in an isolated database with a mocked sender before
   connecting a gate. Verify one decision, reason persistence, topic
   binding, specialty and watchlist routes, duplicate revisions, hourly
   membership and restart/rollback. An unavailable decision cannot be used
   as a confident hold.

Use a fresh evaluation sample after tuning. Investigate confirmed missed
useful items and wrong specialist routes before rollout. Small samples and
multiple updates from one event provide limited evidence about recall.
Confirm the effect on real digest contents as well as the direct feed.

Improve the evidence before widening the filter
------------------------------------------------

The editorial priority is a new fact with a direct consequence for an
issuer, sector or market covered by the channel. A large price move,
dramatic wording or a frequent source does not establish that consequence.
Formal proposals keep proposal status. An inquiry is an action by the
authority and does not establish wrongdoing.

The title can announce a new development, summarize an old one, or mention a
company as background. A stronger candidate should establish the affected
entity, the action or reported measurement, the current period, and whether
the source describes a proposal, an attributed report, or a completed action.
Use evidence from the existing reader and translation stage. Record exact
source excerpts and bind the decision to the retained article version.

Actual figures must accompany an earnings outcome, and comparisons should
keep actual, consensus and prior values separate. For watchlist stories,
evidence must identify the watched company as the affected subject. Decode
regulator and issuer wording from the relevant passage. For short or
ambiguous sources, keep the existing delivery decision during evaluation.

Extend the benchmark with compact data bulletins, formal policy proposals,
new regulatory actions and multi-company stories. Choose samples by event
family and day so follow-ups on the same event do not inflate coverage.
Validate independently labeled direct and confirmed hourly cohorts before
making the final routing decision.

The benchmark reports both approaches to undecided items. With the current
delivery path retained, an undecided item is unchanged. In an evidence-only
projection, it would wait. Compare withheld useful and specialist items
against withheld noise to measure the cost of a tighter policy.

Watchlist evidence
------------------

Tie the action to the verified watched issuer. Verify the actor for company
announcements and the explicit recipient for a regulatory request. A cited
company or a relay ticker alone cannot establish the tie. A quantified
investment in new capacity can be immediate. An actual product release or
a quantified supply commitment can go to the hourly digest.

Preserve the source's distinction among a request for information, an
announced investigation and a statement about its scope. A statement by
an identified source about sworn testimony remains attributed. Retain
source wording that says an investment is conditional or a deal is proposed
and return review if the material change cannot be established.

Run the offline evaluation with a frozen sample and matching labels::

    python diagnostics/news_publication_gate_benchmark.py sample.json labels.json

The sample has a cases array. The annotation contains sample_sha256 and a
labels map keyed by label_id. Add --output for a private case-level report.
