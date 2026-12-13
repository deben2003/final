# Decision log

One entry per choice: context, choice, alternatives rejected, cost.

## 1. Keyset pagination, not offset

**Choice.** The customer list pages on `(created_at, id)` and returns an opaque
`next_cursor`.

**Why.** At page 5,000, `OFFSET 100000` makes Postgres read and throw away 100,000 rows.
Cost grows with depth. A keyset page reads the index from the cursor position, so every
page costs the same.

**Cost.** You cannot jump to page N, and an unstable sort column breaks the walk. We sort
on `(created_at, id)` so the pair is always unique, and the cursor is tied to the sort it
was made for.

## 2. Soft delete with a partial unique index

**Choice.** `DELETE` sets `deleted_at`. Live emails are unique through
`CREATE UNIQUE INDEX uq_customers_live_email ON customers (lower(email)) WHERE deleted_at IS NULL`.

**Why.** The brief asks for soft delete and a unique email. A plain unique constraint
would keep the email reserved forever, so a customer who returned could not be added
again. The partial index enforces uniqueness only where it matters: live rows.

**Cost.** Every read must add `deleted_at IS NULL`. That is one predicate, applied in one
repository place.

## 3. Indexes and the filters they serve

| Index | Serves |
|---|---|
| `uq_customers_live_email` (partial, on `lower(email)`) | Duplicate check on create and email change |
| `ix_customers_created_at_id` | Default list order and keyset pages (Postgres scans it backwards for DESC) |
| `ix_customers_email` | Exact email lookup |
| `ix_customers_deleted_at` | `include_deleted` admin views |
| `ix_customers_custom_attributes` (GIN) | Future filters on `custom_attributes` keys |
| `ix_customer_tags_tag` | `?tag=` filter |
| `ix_customer_consents_channel_status` | `?channel=&consent=` filter |

**Why no index for `?q=`.** Search uses `LIKE '%text%'`, which a B-tree cannot serve. The
honest fix is the `pg_trgm` extension plus a GIN trigram index. It is not added yet because
it needs an extension install; measured before/after evidence will go in
`docs/PERFORMANCE.md` when the data is big enough to matter.

## 4. Consent model

**Choice.** One row per `(customer_id, channel)`. No row means consent was never given, so
"no row" is not the same as "revoked". Responses show all three channels, with `not_set`
for a missing row.

**Why.** The campaign launch must exclude anyone without a granted consent. A missing row
must exclude them too. Keeping the third state visible avoids treating "never asked" as
"refused" in reports.

## 5. Where the duplicate check lives

**Choice.** The service checks first and returns a clear `409 EMAIL_CONFLICT`, and the
partial unique index is the real guarantee. A lost race turns an `IntegrityError` into the
same 409.

**Why.** A check alone can race. A constraint alone gives a vague database error.

## 6. Access token plus rotating refresh token

**Choice.** Access token is a signed JWT with a 15 minute life. Refresh token is an opaque
random string with a 7 day life, stored only as a SHA-256 hash, and it rotates on every
use. Using a rotated token again revokes every live refresh token for that user.

**Why.** A short access token limits the damage of a leak and needs no lookup. An opaque
refresh token can be revoked, which a JWT cannot without a blocklist. Rotation plus reuse
detection turns a stolen token into a detectable event.

**Cost.** Reuse detection signs the user out on every device. That is the safe direction:
someone has two copies of a token, and we cannot tell who is the attacker.

## 7. API keys: hash in the database, prefix for lookup

**Choice.** Key format `mops_<random>`. We store `sha256(pepper + key)` and the first 12
characters as `prefix`. The plain key appears once, in the create response.

**Why.** A database leak must not hand out working keys. The prefix lets a request find
its row in one indexed lookup without storing the secret.

**Cost.** A lost key cannot be recovered, only revoked and replaced. `last_used_at` is
written on every authenticated call; that is one small update per request.

## 8. Roles enforced by a dependency factory

**Choice.** `require_role(*roles)` returns a FastAPI dependency. Routes declare it; not one
handler reads `user.role` inside its body.

**Why.** One place to audit. A new route cannot forget the check quietly, because the
dependency is part of the signature and shows in the OpenAPI description.

**Permissions.** viewer reads. marketer reads, creates and updates customers. manager adds
delete and the deleted-customer view. admin adds user creation and sees every API key.

## 9. Audit written in the service layer

**Choice.** `record_audit(...)` is called inside the customer service, in the same
transaction as the change. The route passes an `Actor` value object.

**Why.** Middleware cannot see the target row or the old values. SQLAlchemy events cannot
see the actor. A service call has both, and it rolls back with the change, so a failed
write never leaves an audit row.

**Cost.** Every new write path must call it. The tests check that a failed create leaves
zero rows, and that create, update and delete each leave one.

## 11. Segment rules are data, compiled through a whitelist

**Choice.** A rule is a tree of `{op, children}` groups and
`{field, operator, value}` leaves, stored as JSONB. `app/segment_rules.py` turns it into
SQLAlchemy conditions. Fields and operators come from dicts, so an unknown name raises
`422 INVALID_RULE`. Values are bound as parameters.

**Why.** The brief forbids raw SQL from users. A whitelist makes an injection attempt
fail at the compiler, before any SQL exists. It also gives one place to check what a rule
may touch.

**Limits.** Depth 3, 25 children per group, 100 leaves per segment. Custom attribute keys
must match `[a-zA-Z0-9_]{1,40}`. Numeric operators cast the JSON value to `numeric`.

**Cost.** Adding a field means editing the compiler. That is on purpose: it forces a
review of the new filter and its index.

**Known gap.** Rule filters combine with `?q=` search, which still uses `LIKE '%text%'`.
The `pg_trgm` index is the fix once the table is large. Counts are computed live on every
call; a cached count will be added only when a measured problem appears.

## 12. Template versions are immutable

**Choice.** `templates` points at `current_version_id`. Sending a template always names a
version id, so a later edit cannot change what an old campaign sent. Rendered with
Jinja2 `SandboxedEnvironment`.

**Why.** The brief asks for version history and reusable content. Immutable rows plus one
pointer give history for free and make previews reproducible.

**Missing variables.** Preview returns `200` with `missing_variables` and the text
`[[missing:name]]` where the value would go. It does not fail, because the preview is
where a marketer should see the gap. Sending, in phase 5, must treat a missing variable
as a failure, not as an empty string.

**Cost.** Every edit adds a row. Old versions are never deleted, so storage grows with
edits, which is acceptable at this size.

## 13. CSV import: tracked job, chunked work, duplicates reported

**Choice.** The upload is streamed to disk in a worker thread. The request returns `202`
with a job id. A background task opens the file, reads rows in chunks (500 by default),
validates, inserts per chunk and commits. Duplicates inside the file and against live
customers are counted and written to a downloadable CSV. Bad rows are counted as errors
and skipped.

**Why.** Blocking file work on the event loop would stall every other endpoint. A tracked
job gives the caller progress and a report. Detecting duplicates in SQL, per chunk, keeps
the check O(rows) instead of O(rows squared).

**Cost.** The file read still runs in a thread, so one import uses one thread slot. Jobs
run in the API process for now; phase 5 moves message sending to a separate worker. If the
process dies mid-import, the job stays `running`. A stale-job sweeper is on the list for
phase 5.

## 14. Imports are additive, never destructive

**Choice.** An existing live email is skipped and reported as a duplicate. The import does
not update or delete customers.

**Why.** A CSV mistake must not overwrite good customer data. An explicit update mode can
come later with its own permission and report.

## 10. Login rate limit in Postgres

**Choice.** A fixed-window counter table, incremented with one
`INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`. Key is `login:<ip>:<email>`.
Default 5 attempts per 60 seconds.

**Why.** Several API instances share the database, so a counter in process memory would
be wrong. One statement is atomic, so two parallel attempts cannot both read a low count.

**Cost.** A fixed window can allow up to twice the limit across a window boundary. A
sliding window or token bucket is the next step. `docs/DECISIONS.md` keeps this honest
rather than pretending it is exact.

## 15. Campaign status lives in one transition table

**Choice.** `CAMPAIGN_TRANSITIONS` in `app/models/campaign.py` lists every legal move.
One service helper, `_assert_transition`, checks it and raises `409` with the allowed next
states. No route and no trigger repeats the rule.

**Why.** The lifecycle has seven states and an `if` chain would drift from the docs. A
table is the whole rule in one place, easy to read and to test.

**Cost.** A new state means editing the table and the database `CHECK` constraint in a
migration. That is on purpose: an unknown status must fail loudly.

## 16. Launch freezes the audience in one transaction, split by a stable hash

**Choice.** `POST /campaigns/{id}/launch` locks the campaign row with `SELECT ... FOR
UPDATE`, builds the audience with one `INSERT ... SELECT`, and sets `running` in the same
transaction. The query needs live consent for the campaign channel and removes members of
exclude segments. Variants are picked by `md5(campaign_id || ':' || customer_id)` modulo
100 against cumulative weights ordered by variant name. Preferences and a copy of the email
go into `campaign_recipients`.

**Why.** Two launch presses must not send twice, and later edits to a segment must not
change who was in the campaign. The hash is a pure function, so the split can be recomputed
for an audit and it never moves. Postgres runs the same md5 expression.

**Cost.** The snapshot is a full copy, so a very large segment takes space and one long
insert. That is the price of a stable audience. A 0-recipient launch returns `409` and
leaves the campaign in `draft`.

## 17. Only drafts can be edited, and cancel does not touch messages yet

**Choice.** `PATCH /campaigns/{id}` and variant/segment changes work only in `draft`, else
`409 CAMPAIGN_NOT_EDITABLE`. Clone makes a new draft with the same config, variants and
segment links, and no recipients.

**Why.** A running campaign with a changed audience is impossible to reason about. Clone
gives the safe way to make a variant of a started campaign.

**Cost.** To change a scheduled campaign you cancel it or clone it. Cancelling sets the
status now; moving queued `messages` to `cancelled` lands in phase 5 with the message
table, because those rows do not exist yet.

## 18. One message per recipient and variant, with a NULLS NOT DISTINCT key

**Choice.** `messages` carries `UNIQUE (campaign_id, customer_id, variant_id)` with
`NULLS NOT DISTINCT`. Launch writes one `queued` row per snapshot row with
`INSERT ... SELECT ... ON CONFLICT DO NOTHING`.

**Why.** A retried launch or a retried worker must not send twice. The database enforces
this, so no `if` check can race with it. Without `NULLS NOT DISTINCT`, two rows with a
null variant would both be allowed, because Postgres treats nulls as different values.

**Cost.** A customer can have at most one message per campaign and variant. That is the
intent. The message id uses a database default (`gen_random_uuid()`) because a Python
default would give every row of the `INSERT ... SELECT` the same id.

## 19. Claim with FOR UPDATE SKIP LOCKED, retry only what can succeed

**Choice.** The sender selects due rows with `FOR UPDATE SKIP LOCKED`, sets them to
`sending` with a worker id and a lock time, commits, then sends one by one. Attempts are
append-only rows. A retryable failure goes back to `queued` with
`base * 2^(n-1)` seconds plus jitter; after `WORKER_MAX_ATTEMPTS` it becomes `dead`. A
bounce or a permanent error is `failed` at once. Rows stuck in `sending` can be returned to
the queue by `POST /messages/reclaim-stuck`.

**Why.** `SKIP LOCKED` lets several workers share the table without stepping on each
other, and the lock is short: the transaction ends before the provider call. Retrying a
permanent error only wastes quota, so the result says whether a retry can help.

**Cost.** Sending happens after the claim commit, so a crash leaves rows in `sending`
until the sweeper runs. That is the known trade-off of a short lock; the sweeper is the
answer. The batch is processed one message at a time on one session, because a single
AsyncSession cannot be shared by parallel tasks. Throughput therefore comes from several
workers, and the token bucket limits calls per second for each channel.

## 20. Consent is checked twice, and cancel stops the queue

**Choice.** Launch filters by `consent_granted(channel)`. Right before the provider call
the sender runs the same predicate again. If consent is gone, the row becomes `skipped`
and no attempt is recorded. Cancelling a campaign sets its `queued` messages to
`cancelled`; rows already in `sending` finish their attempt.

**Why.** A customer can unsubscribe between launch and send. Reusing one predicate means
the audience and the sender can never disagree. A cancel that leaves the queue running
would send a message for a cancelled campaign.

**Cost.** One extra query per message. An in-flight send cannot be unsent, so cancel is
not a hard stop; the window is one provider call.

## 21. The worker is a separate process, and a lost claim is not a cancel

**Choice.** `python -m app.workers.runner` owns the send loop: it returns stuck rows to the
queue, claims a batch, sends it, and claims again until a claim finds nothing. One token
bucket lives for the whole run, so the per-channel rate is not reset per batch. A row that
is no longer `sending` when the worker locks it is left as it is and counted as `ignored`;
a row that is gone entirely has no status and no campaign.

**Why.** The API process must not block on provider calls, and a loop is easier to run and
to read than a chain of one-shot requests. After the claim commit a cancel, a reclaim or a
second worker can move the row first. The row's own status is the truth, so reporting a
made-up `cancelled` would hide a real send and would mark the campaign done for the wrong
reason.

**Cost.** A worker that loses every race sends nothing and logs it. The loop stops on an
empty queue, so `--keep-polling` is needed for a long-lived process.

## 22. Task dependencies are checked for cycles, and the activity log is append-only

**Choice.** Adding a dependency locks `task_dependencies`, reads the whole edge table, and
runs a breadth-first search from the new prerequisite to the task. A hit is
`409 TASK_DEPENDENCY_CYCLE` with the chain in `details.path`. Two concurrent adds cannot
both pass, because the lock is held until the commit. `task_activity` rejects `UPDATE` and
`DELETE` with a database trigger, created by both the migration and `create_all`.

**Why.** A cycle makes "done" impossible for every task in it, so the rule must live where
the edge is written, not in the UI. A short lock costs little at this table size and is
simpler than a serializable transaction. An audit log that can be edited is not an audit
log, so the guard sits in the database, below any service or script.

**Cost.** The cycle check reads every edge, which is fine for a plan of tens of tasks and
would need a scoped query at a much larger size. Dependencies must stay inside one
campaign, because a cross-campaign plan has no single owner. Activity rows are stamped in
the app so rows written in one transaction still have an order.

## 23. Template due dates start from the launch date, and applying twice is safe

**Choice.** `task_template_items.due_offset_days` is added to a base date. The base is the
request's `base_date`, else the campaign `launched_at`, else `scheduled_at`, else now.
Tasks created from a template keep `template_id`, and a partial unique index on
`(campaign_id, template_id, title)` makes a second apply skip the rows it already made.

**Why.** Campaign work is planned around the send, so the send is the natural anchor. A
negative offset lets a checklist say "proof the copy two days early". Without the unique
index, a double press on "apply" would double the checklist, and a retried request would
do the same.

**Cost.** The base date is copied into each task, so changing a campaign's schedule later
does not move tasks that already exist. That is on purpose: the tasks were committed to.

## 24. Domain events live in an outbox written with the change

**Choice.** `record_event(...)` adds a `domain_events` row in the caller's transaction.
`customer.signed_up` is written next to the customer insert. A new customer therefore
always has exactly one signup event, and a rejected insert leaves none. `POST
/events/drain` claims pending rows with `FOR UPDATE SKIP LOCKED` and marks them
dispatched; a real handler plugs in there.

**Why.** Writing to a broker inside a request would either send an event for a change that
rolled back, or commit a change whose event was lost. The outbox makes both impossible.
The lock keeps two drainers from taking the same row.

**Cost.** The event is only as fresh as the drain. Nothing retries a failed handler yet;
the `failed` status and `last_error` column are there for that step. Draining currently
marks rows and logs a count, so it is a seam, not a delivery system.

## 25. Webhooks: verify first, store once, apply in rank order

**Choice.** `POST /webhooks/{provider}` checks `X-Signature` (HMAC-SHA256 over the raw
bytes), inserts the payload with `ON CONFLICT (event_id) DO NOTHING`, and answers `202`
with `duplicate: true` on a replay. `message_id` has no foreign key, so a callback about a
message we no longer hold is still stored. `POST /webhooks/process` applies the ladder
`queued < sent < delivered < opened < clicked`, with `bounced` (90) and `unsubscribed` (91)
above it. A lower rank is recorded as `ignored` and changes nothing. An unsubscribe also
sets that channel's consent to `revoked`, in the same transaction.

**Why.** A provider retries and reorders. A unique `event_id` makes the retry free, and a
rank makes the reorder harmless. The receiver does no slow work, so a provider timeout
cannot lose the event. A foreign key would turn a normal late callback into a `500`.

**Cost.** Processing is a second call, so delivery state lags until it runs. The rank is
stored next to the status because comparing ranks in SQL is cheaper than a `CASE` ladder.
`failed` is not set today: an unexpected error in one row stops the loop after the rows
before it are committed.

## 26. Sequence state is rows, and a scheduler moves it

**Choice.** `sequence_enrollments` holds `current_step` and `next_run_at`. `POST
/sequences/advance` selects active due enrollments with `SKIP LOCKED`, writes one
`sequence.step_due` event per step, moves the cursor, and marks the enrollment `completed`
after the last step.

**Why.** A coroutine that sleeps for three days does not survive a deploy. Rows do. A
retried advance is safe because the cursor moves only after the event row is written, in
one transaction.

**Cost.** The step is fired as an event, not as a send. Turning `sequence.step_due` into a
message is the job of the phase 8 consumer. Delays are whole days, so all steps are due at
the same clock time as the enrollment.

## 27. Analytics counts in SQL, and a winner only with enough sample

**Choice.** `app/repositories/analytics_repo.py` runs one statement per question.
Campaign metrics and variant metrics count with `FILTER (WHERE ...)`; the timeseries is one
`UNION ALL` of four `date_trunc` groups. The z-test runs in Python because it needs maths,
not rows. `ab_winner` refuses to name a leader below `AB_MIN_SAMPLE` sends per arm, and
again when `|z| < 1.96`.

**Why.** Pulling every message row to count it would move the work to the API process and
grow with the campaign. `FILTER` lets Postgres answer every counter from one pass. The
minimum sample stops a 20-recipient test from "winning", which is the most common way an
A/B report misleads.

**Cost.** Four scans of the campaign's messages per timeseries call, one per event type.
An `EXPLAIN ANALYZE` baseline is not written yet, because the tables are still small here.
Buckets are UTC on purpose: `date_trunc` alone follows the server timezone, which made a
"day" start at 18:30 UTC on this machine.

## 28. Reports run in a process pool and get only ids

**Choice.** `POST /reports` writes a `queued` row and returns `202`. A background task marks
it `running`, hands `{campaign_id, database_url, output_path}` to a process pool, and
records the outcome on the row. The child opens its own engine, aggregates, writes the CSV
to a `.part` file and renames it. One pool serves every report in the process; a broken
pool is dropped and rebuilt on the next call.

**Why.** Aggregation and file work should not hold the event loop, and a process gets its
own CPU. Passing ids only means nothing ORM-bound is pickled and no connection is shared
with the API process — the failure mode the plan warns about.

**Cost.** The child reads committed data only; a report requested in the same transaction as
its campaign sees zeros. That is why the report test runs the real pool but cannot show the
campaign numbers. A timeout or a dead pool marks the row `failed`, so no report stays
`running` for ever.
