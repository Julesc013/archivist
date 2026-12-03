# GUI connection and job recovery

The Jobs page follows durable job IDs independently of its bounded history page.
Polling updates existing controls; keyboard focus, open details and scroll are
retained while their records remain visible. Older completed history can be
paged without changing the identity of an active or awaited operation.

A read response has a five-second deadline covering response headers and JSON
body. A missed deadline marks the view stale. Abort is requested when the browser
supports it; an underlying read that does not stop remains counted, and another
read of the same URL does not accumulate behind it. At most 16 underlying read
requests are outstanding. Reloading or restarting the local service is an
operator recovery action; stale status does not imply a worker stopped.

Mutation responses have a 15-second deadline. If acknowledgement is lost, the
operation may already have been accepted. The interface reports the outcome as
unconfirmed and never automatically repeats the write. Inspect the durable job
record and current workspace before making a new request. Cancelling a browser
request does not cancel a backend job.

Coordinator responses, worker checkpoints and actual byte/entry updates describe
different evidence. Unknown paths or idle counters do not establish no I/O, a
dead drive or a particular wait cause. Activity provides compact status; Details
and events retrieves bounded recorded evidence when requested.

These are browser/service response bounds, not deadlines for a blocked kernel,
storage controller or tape drive to stop.

## Lost submission acknowledgement

Before submitting, the browser records an opaque idempotency key, action,
workspace and timestamp in session storage when available. It does not store
arguments, approval tokens or the session authentication token. WebCrypto, when
available, adds a SHA-256 fingerprint of canonical arguments for matching after
reload; it is optional and does not replace backend validation or authorization.
Without it, matching protection is limited to exact arguments in the open tab.

If acknowledgement is lost, the browser looks up the key without a POST. A
matching accepted job is followed by durable ID. An absent lookup remains
inconclusive: the original request could still commit. Jobs lists unconfirmed
receipts with a Check acceptance action. Browser-storage failure is reported
as a limitation; keep the tab open to retain its in-memory receipt.

A known matching new submission is stopped until acceptance is resolved or the
operator explicitly allows one separate request after reviewing the duplicate-
work consequence. This allowance does not submit anything, cancel the original
or discard its receipt. It is consumed by one later matching submission, whose
normal preflight/approval still applies. Unrelated arguments remain usable.
There are at most 64 retained receipts per tab; reconcile rather than silently
evicting unresolved evidence.
