# Marketing Operations Backend

API-only backend for a marketing team. Assignment brief in `Adobe Scan 12 Dec 2026.pdf`.
Plan and build order in `ASSIGNMENT-PLAN.md`.

## Stack

Python 3.11+, FastAPI, SQLAlchemy 2.x (async), Alembic, PostgreSQL 16, pytest.

## Run locally

### Database: local PostgreSQL 16 (this machine uses it)

Installed with Homebrew. Start it, then create the role and the two databases once:

```bash
# Start. LC_ALL is needed on macOS, otherwise the server stops at boot.
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@16/bin/pg_ctl \
  -D /opt/homebrew/var/postgresql@16 -l /tmp/mops_pg.log start

# Once only
psql -h 127.0.0.1 -d postgres -c "CREATE ROLE mops LOGIN PASSWORD 'mops' CREATEDB;"
createdb -h 127.0.0.1 -O mops mops
createdb -h 127.0.0.1 -O mops mops_test
```

To start it at login instead: `brew services start postgresql@16`.
Stop it with `pg_ctl -D /opt/homebrew/var/postgresql@16 stop`.

### Database: Docker instead

```bash
docker compose up -d
docker compose exec db createdb -U mops mops_test
```

### API

```bash
# Environment (needs Python 3.11 or newer)
cp .env.example .env
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Schema
alembic upgrade head

# Run
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs and http://127.0.0.1:8000/health.

## Tests

```bash
pytest
```

Tests use `TEST_DATABASE_URL`, database `mops_test`.
When Postgres is not running, database tests skip and the rest still pass.

## Checks

```bash
ruff check . && ruff format --check .
mypy app
pytest
```

## Layout

```
app/core   config, logging, request id, error envelope
app/db     Base, mixins, engine, session dependency
app/api    routers (health, v1/customers)
app/models ORM models and enums
app/schemas request and response models
app/repositories SQL only
app/services business rules
tests      pytest fixtures and tests
alembic    migrations
```

## Endpoints in this phase

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/health/ready` | Readiness, checks the database |
| POST | `/api/v1/auth/register` | First user becomes admin |
| POST | `/api/v1/auth/login` | Access plus refresh token. Rate limited |
| POST | `/api/v1/auth/refresh` | Rotate the refresh token |
| POST | `/api/v1/auth/logout` | Revoke a refresh token |
| GET | `/api/v1/auth/me` | Current user |
| POST | `/api/v1/api-keys` | Issue a key (admin, manager). Shown once |
| GET | `/api/v1/api-keys` | List keys, no secrets |
| DELETE | `/api/v1/api-keys/{id}` | Revoke a key |
| POST | `/api/v1/customers` | Create. 409 on a live email |
| GET | `/api/v1/customers` | List. `q`, `tag`, `channel`+`consent`, `sort`, `cursor`, `limit` |
| GET | `/api/v1/customers/{id}` | One customer |
| PATCH | `/api/v1/customers/{id}` | Update fields, tags, consents |
| DELETE | `/api/v1/customers/{id}` | Soft delete |
| POST | `/api/v1/segments` | Rule-based segment. 422 on a bad rule |
| GET | `/api/v1/segments/{id}/count` | Live count, optional `?channel=` |
| POST | `/api/v1/segments/preview` | Count and sample rules without saving |
| POST | `/api/v1/templates` | Template with version 1 |
| POST | `/api/v1/templates/{id}/versions` | New version, becomes current |
| POST | `/api/v1/templates/{id}/preview` | Render for one customer, report missing variables |
| POST | `/api/v1/imports` | Upload CSV, returns 202 and a job id |
| GET | `/api/v1/imports/{id}` | Job status and counts |
| GET | `/api/v1/imports/{id}/errors.csv` | Download duplicates and invalid rows |
| POST | `/api/v1/campaigns` | Create a draft campaign with segments and variants |
| GET | `/api/v1/campaigns?status=draft` | List campaigns, optional status filter |
| GET | `/api/v1/campaigns/{id}` | Get one campaign |
| PATCH | `/api/v1/campaigns/{id}` | Edit a draft campaign |
| POST | `/api/v1/campaigns/{id}/schedule` | Draft to scheduled, needs a future time |
| POST | `/api/v1/campaigns/{id}/launch` | Freeze the audience and start |
| POST | `/api/v1/campaigns/{id}/pause` | Running to paused |
| POST | `/api/v1/campaigns/{id}/resume` | Paused to running |
| POST | `/api/v1/campaigns/{id}/cancel` | Cancel, from any live status |
| POST | `/api/v1/campaigns/{id}/complete` | Running to completed |
| POST | `/api/v1/campaigns/{id}/clone` | New draft with the same setup |
| GET | `/api/v1/campaigns/{id}/recipients` | The frozen audience snapshot |
| GET | `/api/v1/campaigns/{id}/messages` | Messages, with a count per status |
| GET | `/api/v1/messages/{id}` | One message and every send attempt |
| POST | `/api/v1/messages/run?limit=&campaign_id=` | Claim and send one batch |
| POST | `/api/v1/messages/reclaim-stuck` | Return rows held by a dead worker to the queue |
| POST | `/api/v1/tasks` | Create a task, optionally for a campaign |
| GET | `/api/v1/tasks` | List. `campaign_id`, `status`, `assignee_id`, `overdue` |
| GET | `/api/v1/tasks/{id}` | Task with its dependencies, dependents and comment count |
| PATCH | `/api/v1/tasks/{id}` | Change title, description, priority, assignee or due date |
| POST | `/api/v1/tasks/{id}/status` | Move status. `done` needs every dependency done |
| GET | `/api/v1/tasks/{id}/comments` | Comments, oldest first |
| POST | `/api/v1/tasks/{id}/comments` | Add a comment |
| GET | `/api/v1/tasks/{id}/activity` | Append-only activity log |
| POST | `/api/v1/tasks/{id}/dependencies` | Add "depends on". A cycle is a 409 with its path |
| DELETE | `/api/v1/tasks/{id}/dependencies/{other_id}` | Remove a dependency |
| POST | `/api/v1/task-templates` | Template with items and due-date offsets |
| GET | `/api/v1/task-templates` | List templates |
| GET | `/api/v1/task-templates/{id}` | One template |
| POST | `/api/v1/task-templates/{id}/instantiate` | Make the tasks for a campaign from its launch date |
| GET | `/api/v1/events` | Domain event outbox. `status`, `kind` |
| POST | `/api/v1/events/drain` | Mark pending events dispatched |
| POST | `/api/v1/sequences` | Sequence with ordered steps and delays |
| GET | `/api/v1/sequences` | List sequences |
| GET | `/api/v1/sequences/{id}` | One sequence |
| POST | `/api/v1/sequences/{id}/enroll` | Enroll a customer |
| GET | `/api/v1/sequences/{id}/enrollments` | Enrollments and their next due time |
| POST | `/api/v1/sequences/{id}/enrollments/{customer_id}/stop` | Stop one enrollment |
| POST | `/api/v1/sequences/advance` | Fire every due step once |
| POST | `/api/v1/webhooks/{provider}` | Provider callback. HMAC signed, always 202 |
| GET | `/api/v1/webhooks` | Received callbacks and their outcome |
| POST | `/api/v1/webhooks/process` | Apply stored callbacks |
| GET | `/api/v1/campaigns/{id}/metrics` | Counts and rates, aggregated in SQL |
| GET | `/api/v1/campaigns/{id}/compare` | Counts per variant and the A/B winner |
| GET | `/api/v1/campaigns/{id}/timeseries?interval=day\|week` | Events per UTC day or week |
| POST | `/api/v1/reports` | Start a campaign summary report |
| GET | `/api/v1/reports` | Recent reports |
| GET | `/api/v1/reports/{id}` | One report and its status |
| GET | `/api/v1/reports/{id}/download` | Download the report CSV |
| GET | `/docs` | OpenAPI docs |

Every customer route needs `Authorization: Bearer <access_token>` or `X-API-Key: <key>`.

```bash
# 1. First user is the admin
curl -X POST http://127.0.0.1:8000/api/v1/auth/register \
  -H 'content-type: application/json' \
  -d '{"email":"you@example.com","password":"correct-horse-battery","full_name":"You"}'

# 2. Log in and keep the access token
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'content-type: application/json' \
  -d '{"email":"you@example.com","password":"correct-horse-battery"}'
```

Pagination example:

```bash
curl "http://127.0.0.1:8000/api/v1/customers?limit=2&sort=newest"
curl "http://127.0.0.1:8000/api/v1/customers?limit=2&cursor=<next_cursor>"
```

Segment rule example:

```json
{
  "op": "AND",
  "children": [
    {"field": "tags", "operator": "has", "value": "vip"},
    {"field": "custom_attributes.plan", "operator": "eq", "value": "pro"}
  ]
}
```

CSV import needs an `email` column. Optional: `first_name`, `last_name`, `phone`,
`tags` (split on `;`), `email_consent` / `sms_consent` / `push_consent`
(`granted` or `revoked`), and `custom.<key>` columns.

Campaign launch example:

```json
{
  "name": "Spring sale",
  "channel": "email",
  "segment_ids": ["<segment id>"],
  "exclude_segment_ids": ["<segment id>"],
  "scheduled_at": "2026-12-20T09:00:00Z",
  "variants": [
    {"name": "A", "weight": 50, "template_version_id": "<version id>"},
    {"name": "B", "weight": 50, "template_version_id": "<version id>"}
  ]
}
```

The campaign starts as `draft`. `POST /launch` copies the live audience, with consent for
the campaign channel and without excluded segments, into `campaign_recipients`. Variant
weights must add up to 100. A variant splits the audience by a stable hash of the campaign
and the customer, so the same customer always gets the same variant.

Message flow after launch:

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/messages/run?campaign_id=<id>" \
  -H "Authorization: Bearer $TOKEN"
curl "http://127.0.0.1:8000/api/v1/campaigns/<id>/messages?status=dead" \
  -H "Authorization: Bearer $TOKEN"
```

To drain the whole queue from a separate process, run the worker:

```bash
python -m app.workers.runner                        # empty the queue, then exit
python -m app.workers.runner --keep-polling         # stay up for new work
python -m app.workers.runner --limit 50 --campaign <id>
```

The worker returns rows held by a dead worker to the queue at the start, then sends batch
after batch until a claim finds nothing. Stop it with Ctrl+C or `SIGTERM`; the current
batch finishes first.

Launch writes one `queued` message per recipient. The sender claims a batch with
`FOR UPDATE SKIP LOCKED`, checks consent again, and calls a mock provider. The mock result is
seeded by message id and attempt number, so it is the same on every run. Transient failures
return to `queued` with exponential backoff; the last attempt moves them to `dead`. A
bounce or a permanent error is final. When no live message is left, the campaign becomes
`completed`. A claimed row that a cancel or another worker moved out of `sending` is left
alone and counted as `ignored`, never as `cancelled`.

Tasks carry the work around a campaign. Comments are written once. The activity log is
append-only: a database trigger rejects `UPDATE` and `DELETE` on `task_activity`. A
dependency is rejected with `409 TASK_DEPENDENCY_CYCLE` and the cycle path, and a task
cannot become `done` while a dependency is open.

A task template item has `due_offset_days`. Applying a template to a campaign sets
`due = base + offset days`. The base is the campaign launch date, then its schedule, then
the current time; a `base_date` in the request wins. A negative offset plans work before
the launch.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/task-templates/<id>/instantiate \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"campaign_id":"<id>"}'
```

Applying the same template to the same campaign twice creates no duplicates.

Domain events go into `domain_events` in the same transaction as the change. A new
customer writes `customer.signed_up`. A provider callback that arrives twice is stored
once: `event_id` is unique. Callbacks are accepted and stored first, then applied by
`POST /webhooks/process`.

```bash
SECRET=local-dev-only-webhook-secret
BODY='{"event_id":"evt-1","type":"delivered","message_id":"<id>"}'
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print $2}')
curl -i -X POST http://127.0.0.1:8000/api/v1/webhooks/mock \
  -H "X-Signature: sha256=$SIG" -H 'content-type: application/json' -d "$BODY"
```

Engagement is a ladder: `queued < sent < delivered < opened < clicked`. A lower rank
never replaces a higher one, so a late `delivered` after `opened` changes nothing.
`bounced` and `unsubscribed` sit above the ladder and end it; an unsubscribe also revokes
consent for that channel.

Sequence enrollments keep their own state: `current_step` is the next step and
`next_run_at` is when it is due. `POST /sequences/advance` fires each due step once and
moves the cursor, so no coroutine waits between steps.

Metrics come from one `messages` query with `FILTER (WHERE ...)` per counter, not a loop over
rows. Rates use the nearest base: delivery over sent, opens and clicks over delivered (or
sent when nothing is delivered yet). `engagement_score` is
`100 * (0.1 * delivery + 0.4 * open + 0.5 * click)`.

The A/B winner needs exactly two variants and at least `AB_MIN_SAMPLE` (default 1000) sends
per variant. Then it runs a two-sided two-proportion z-test on open rate at 95%. The answer
says why: `significant`, `sample_too_small`, `no_significant_difference` or
`needs_exactly_two_variants`.

Timeseries buckets are UTC days or weeks, so the result does not depend on the database
server timezone. A bucket with no rows is not listed.

A report is a row first and a CSV after. `POST /reports` returns `202` at once; the file is
built in a separate process that gets only the report id, the campaign id and the output
path. The child opens its own database connection, so no session crosses the process
boundary.

Index and design choices: `docs/DECISIONS.md`.
