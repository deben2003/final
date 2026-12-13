# Marketing Operations Backend — Assignment Analysis and Build Plan

Source: `Adobe Scan 12 Dec 2026.pdf` (8 milestones + overview + cross-cutting list).

---

## 1. What the assignment asks for

Build an **API-only backend** for a small marketing team. It must:

1. Store and search customers, with tags, custom attributes and per-channel consent.
2. Authenticate users (4 roles) plus API keys, and keep an audit log.
3. Build segments from rules, manage message templates, import customers from CSV.
4. Run campaigns with a strict lifecycle, audience snapshot, and A/B variants.
5. Send messages through **mocked** email/SMS/push providers, using background workers.
6. Track marketing tasks with dependencies, subtasks, comments and overdue alerts.
7. React to customer events and provider webhooks, with multi-step sequences.
8. Produce analytics (rates, A/B winner, engagement score, time series, reports) and prove it under load.

Hard limits stated in the brief:

- **No frontend.** Everything must be reachable through the API and `/docs`.
- **Stack fixed:** Python 3.11+, FastAPI, SQLAlchemy 2.x, Alembic, asyncio, threading, multiprocessing, pytest.
- **Database:** any relational DB, PostgreSQL recommended.
- **All providers mocked.** No real message leaves the system.
- **Submission:** a Git repository plus a demo.

Two acceptance numbers to hit:

- A 50,000-row CSV import finishes while other endpoints stay responsive.
- Analytics for a campaign with 500,000 messages does not degrade API latency.

---

## 2. What they are really grading

The brief repeats the same pattern in every milestone: a *feature* plus a *non-functional standard*. Read the technical-requirement column as the checklist, and the "Hints" as the vocabulary they want to see you use.

They grade these seven things:

1. **Layering.** routes → services → repositories. Thin handlers. Business rules testable without HTTP.
2. **Correctness under concurrency.** Double launch, two workers claiming the same job, duplicate webhooks, retries. This is the highest-value part.
3. **Database thinking.** Unique constraints and indexes as the real safety net, keyset pagination, `FOR UPDATE SKIP LOCKED`, partial and composite indexes, `EXPLAIN` evidence.
4. **Honest async reasoning.** Which code is async, which is a thread, which is a process, and why.
5. **Written decisions.** "Make design decisions, record them, and be ready to defend them." A decision log is part of the deliverable, not decoration.
6. **Tests.** Services, status transitions, idempotency.
7. **Demo quality.** A seeded database, a script that walks the whole flow, a load-test write-up.

A feature that works but has no test, no index and no written reason will score lower than a smaller feature that has all three. Build fewer things well.

---

## 3. Tech stack

| Need | Choice | Why |
|---|---|---|
| Language | Python 3.12 (3.11 min) | Required. 3.12 is the current stable for local dev. |
| Web | FastAPI + Uvicorn | Required. Gives `/docs` and OpenAPI for free. |
| Validation | Pydantic v2 + `pydantic-settings` | Request/response models and env-based config. |
| ORM | SQLAlchemy 2.x, `AsyncSession` | Required. Async fits the I/O-bound API. |
| DB driver | `asyncpg` for API, `psycopg` (sync) for worker subprocesses | Worker processes must not share an async engine across forks. |
| Database | PostgreSQL 16 (Docker Compose) | `SKIP LOCKED`, partial indexes, JSONB, `date_trunc`. |
| Migrations | Alembic (async template) | Every schema change is a migration. |
| Auth | `PyJWT` (access + refresh), `argon2-cffi` (hash passwords), `secrets`/HMAC-SHA256 for API keys | Modern hashing, no plain-text secrets. |
| Templating | Jinja2 `SandboxedEnvironment` | Safe preview rendering with `StrictUndefined` handling. |
| CSV | stdlib `csv` + `UploadFile` streaming, `anyio.to_thread` | No pandas needed. Keeps the event loop free. |
| Queue | Table-backed queue in Postgres, claimed with `SELECT ... FOR UPDATE SKIP LOCKED` | No Celery, no Redis required. Shows the mechanism directly. |
| Workers | Separate process: `python -m app.workers.runner` (asyncio + `asyncio.Semaphore`) | Bounded concurrent sending, per-channel rate limits. |
| CPU work | `concurrent.futures.ProcessPoolExecutor` | Analytics, engagement score, report generation. Pass IDs, not objects. |
| Threads | `anyio.to_thread.run_sync` for CSV parsing, file writes, Argon2 | Keeps blocking calls off the loop. |
| Rate limiting | Postgres token-bucket table (`auth_rate_limit`), TTL rows | Works across several API instances. Redis is the alternative; state the trade-off. |
| Logging | stdlib `logging` + JSON formatter + `contextvars` request ID middleware | One request ID on every line, per the brief. |
| Lint/format | `ruff` (lint + format), `mypy` | Type hints throughout. |
| Tests | `pytest`, `pytest-asyncio`, `httpx.AsyncClient`, separate test DB, seeded RNG mock provider | Deterministic failures. |
| Local run | `docker-compose.yml` (Postgres only) + `.env.example` | One-command start. |

Redis and Celery are deliberately **not** used. The brief asks you to implement the machinery, not to install it. Say this in your decision log.

---

## 4. Architecture

```
app/
  main.py                # app factory, routers, middleware, exception handlers
  core/
    config.py            # pydantic-settings Settings
    security.py          # JWT encode/decode, password hash, API key HMAC
    logging.py           # JSON formatter + request-id contextvar
    errors.py            # AppError hierarchy -> one error envelope
    pagination.py        # keyset cursor encode/decode
  db/
    session.py           # async engine + get_session() yield dependency
    base.py              # DeclarativeBase, naming convention, mixins
    types.py             # JSONB helpers, utc timestamps
  models/                # one module per aggregate
  schemas/               # request/response Pydantic models
  repositories/          # SQL only. No business rules.
  services/              # business rules. No HTTP, no SQL text.
  api/
    deps.py              # current_user, require_role(...), api_key_auth, db
    v1/                  # routers, thin
  workers/
    runner.py            # worker loop: claim -> send -> mark
    scheduler.py         # due campaigns, overdue tasks, sequence steps
    providers/           # EmailProvider base + MockEmail/Sms/Push
  analytics/             # aggregation queries + process-pool jobs
  imports/               # CSV streaming, validation, error report
alembic/versions/
tests/
scripts/seed.py
scripts/demo.sh          # full walkthrough with curl
scripts/load_test.py     # locust or a small async driver
docs/DECISIONS.md        # the decision log
```

Rule that keeps this clean: **repositories do not import services. Services do not import FastAPI.** That makes the domain testable with a plain session.

---

## 5. Build order (what to write first)

Do not build milestone by milestone in file order. Build **one vertical slice per phase**, then widen. Phase 1 is the slice: one table, one endpoint, one test, one migration — working end to end before you add a second table.

### Phase 0 — Skeleton (half a day)

Files, in this order:

1. `pyproject.toml` — deps, ruff, mypy, pytest config.
2. `docker-compose.yml` — Postgres 16 on `127.0.0.1:5432`.
3. `.env.example`, `.gitignore` (must ignore `.env`).
4. `app/core/config.py` — `Settings` with `DATABASE_URL`, `JWT_SECRET`, `API_KEY_PEPPER`, `MOCK_FAILURE_RATE`.
5. `app/core/logging.py` + `RequestIdMiddleware`.
6. `app/core/errors.py` — `AppError`, `NotFound`, `Conflict`, `Forbidden`, `ValidationFailed`, plus one exception handler that returns:
   ```json
   {"error": {"code": "EMAIL_CONFLICT", "message": "...", "request_id": "..."}}
   ```
7. `app/db/session.py` — `create_async_engine`, `async_sessionmaker`, `get_session()` that yields and rolls back on exception.
8. `app/db/base.py` — `Base` with `id` (UUID), `created_at`, `updated_at`, `deleted_at`.
9. `app/main.py` — `create_app()`, `/health`, `/docs`.
10. `alembic init -t async alembic` and point `env.py` at `Base.metadata`.
11. `tests/conftest.py` — test DB, transactional fixture, `AsyncClient`.

Check: `docker compose up -d`, `alembic upgrade head`, `pytest`, `curl /health`, open `/docs`. Do not continue until this is green. Every later phase depends on it.

### Phase 1 — Customers (Milestone 1)

- `models/customer.py`: `Customer`, `CustomerTag`, `CustomerConsent`, `custom_attributes JSONB`.
- **Unique email that ignores soft-deleted rows:** partial unique index
  `CREATE UNIQUE INDEX uq_customer_email_live ON customers (lower(email)) WHERE deleted_at IS NULL;`
  This is the trap in the hints. A normal unique constraint would block re-adding a deleted customer.
- `repositories/customer_repo.py`: `get`, `list_filtered`, `create`, `soft_delete`, `bulk_upsert`.
- `services/customer_service.py`: normalise email, raise `Conflict` on duplicate.
- `api/v1/customers.py`: `POST`, `GET /{id}`, `PATCH`, `DELETE` (soft), `GET /` with `?q=&tag=&consent=&sort=&cursor=&limit=`.
- **Keyset pagination** on `(created_at, id)`. Return `next_cursor`. Offset pagination is only for admin/report screens, if at all.
- Indexes: `(lower(email))` partial, `(created_at DESC, id DESC)` for the list, GIN on `custom_attributes`, `(customer_id, channel)` on consent. Justify each in `docs/DECISIONS.md`.
- Allergy to avoid: filtering in Python. Every filter must be a SQL expression.
- `scripts/seed.py` — 5,000 realistic customers, tags, mixed consent. You will use this in every later phase.

### Phase 2 — Auth, RBAC, audit (Milestone 2)

- `models/user.py`, `api_key.py`, `audit_log.py`, `refresh_token.py`.
- Argon2 for passwords (run in a thread). JWT access 15 min, refresh 7 days, refresh token stored **hashed** with `rotated_from` / `revoked_at` so rotation and logout work.
- API key: issue once, return plain text once, store `sha256(pepper + key)` only.
- `api/deps.py`: `require_role("admin", "manager")` factory. No `if user.role ==` inside handlers.
- Audit: write in the **service layer** (one helper called by create/update/delete). Middleware cannot see the target; SQLAlchemy events cannot see the actor. Note this trade-off.
- Rate limit: `auth_rate_limit` table, sliding window over `(key, window_start)`, applied to `/auth/login` and `/auth/refresh`.
- Add auth to every router from now on. Retrofitting auth later costs a day.

### Phase 3 — Segments, templates, CSV import (Milestone 3)

- `models/segment.py`: store rules as JSONB tree `{op: "AND"|"OR", children: [{field, operator, value}]}`.
- `services/segment_compiler.py`: **whitelist** fields (`tags`, `consent.email`, `custom_attributes.plan`, `created_at`, …) and operators (`eq, ne, in, gt, lt, between, exists`). Build SQLAlchemy expressions. Never `text()` with user input.
- Member count: `SELECT count(*)` on the compiled query, cached for 60 s.
- `models/template.py` + `template_version.py`: immutable versions, `current_version_id` on the template.
- Preview: sandboxed Jinja2, missing variable → 422 listing the missing names.
- `models/import_job.py` + `import_row_error.py`. `POST /imports` returns `202` with `job_id` immediately. The job is a queue row; the worker streams the file, validates in chunks of 500, detects duplicates inside the file **and** against the DB, commits in batches, writes an error CSV to `storage/imports/{job_id}.csv`.
- `GET /imports/{job_id}` (status, counts), `GET /imports/{job_id}/errors.csv`.
- Blocking work: file read and CSV parse in `anyio.to_thread`. Prove it with the 50k acceptance test.

### Phase 4 — Campaigns (Milestone 4)

- State machine in **one table**, not in `if` statements:
  `draft → scheduled → running → (paused ↔ running) → completed | cancelled`, `failed` allowed from `running`.
  `ALLOWED = {(from, to), ...}` and one `transition(campaign, to)` service function. Illegal move → 409.
- `models/campaign.py`, `campaign_segment.py` (include/exclude), `campaign_variant.py` (name, weight, template_version_id), `campaign_recipient.py` (the snapshot).
- **Launch** is one transaction, with `SELECT ... FOR UPDATE` on the campaign row so two presses cannot both launch:
  1. Re-check status is `scheduled`/`draft`.
  2. Compile the segment query with live consent for the channel, minus exclusions.
  3. `INSERT INTO campaign_recipients SELECT ...` — materialise the audience inside the transaction.
  4. Assign variants by a deterministic hash of `(campaign_id, customer_id)` so the split is stable and reproducible.
  5. Create one `message` row per recipient with a unique key, set status `queued`.
  6. Set `running`, commit. Partial state cannot exist.
- Consent rule lives in **one** SQL predicate used by both the snapshot and the sender. If a customer unsubscribes mid-send, the sender re-checks consent before `sent`.
- Clone: copies config, template references, variant split; resets status to `draft`, clears recipients, messages, schedule.
- Pause/resume/cancel: status change plus cancel sets queued messages to `cancelled`.

### Phase 5 — Messaging engine (Milestone 5)

- `models/message.py`: `(campaign_id, customer_id, variant_id)` **unique** — this is the idempotency guarantee, not an `if` check.
- `models/message_attempt.py` for each retry, and a dead-letter state `dead`.
- Claim loop:
  ```sql
  SELECT id FROM messages
  WHERE status = 'queued' AND next_attempt_at <= now()
  ORDER BY next_attempt_at
  FOR UPDATE SKIP LOCKED LIMIT :batch
  ```
  then `UPDATE ... SET status='sending', worker_id=..., locked_at=now()`.
- Recovery: a sweeper moves rows stuck in `sending` for more than N minutes back to `queued`. This answers "what if the worker dies between sending and sent".
- Providers: `class Provider(Protocol)` with `async def send(msg) -> ProviderResult`. Mock returns deterministic outcomes from a **seeded** RNG: `MOCK_FAILURE_RATE`, `MOCK_BOUNCE_RATE`, transient vs permanent errors.
- Concurrency: `asyncio.Semaphore(N)` per channel plus a token-bucket rate limiter (messages/sec per channel). State clearly that a semaphore bounds concurrency, a rate limiter bounds throughput, and you need both.
- Retry: exponential backoff with jitter, max 5 attempts, then `dead`. Retry only transient + rate-limit errors.
- Delivery semantics: claim **at-least-once attempt, at-most-once effect** via the unique key. Write that sentence down.
- `docs/ASYNC-MODEL.md`: table of what runs where (API async, CSV/hash in threads, analytics in processes, sender in a separate asyncio process).

### Phase 6 — Tasks (Milestone 6)

- `models/task.py`, `task_comment.py`, `task_activity.py` (append-only), `task_dependency.py`, `task_template.py`.
- Cycle detection: DFS on `(task_id, depends_on_id)` before insert. Reject with 409 and the path.
- `done` transition blocked while any dependency is not `done`.
- Templates: `task_template` + `task_template_item` with `due_offset_days`; instantiate relative to campaign launch date.
- Overdue checker: scheduler job, idempotent (unique `(task_id, kind, day)` on the notification table) so two workers cannot spam.
- Workload endpoint: one `GROUP BY assignee` query with counts by status. No Python loop.

### Phase 7 — Events and webhooks (Milestone 7)

- `models/event.py`, `sequence.py`, `sequence_step.py`, `sequence_enrollment.py`, `webhook_event.py`.
- Domain events: services emit `CustomerSignedUp`, `MessageDelivered`, `MessageOpened`, `Unsubscribed` into an `outbox`/`event` table inside the same transaction. Handlers react. Signup code never calls the messaging code.
- Sequences are **persisted state**: `(enrollment_id, current_step, next_run_at)`. The scheduler advances them. Never a long-running coroutine.
- Webhook receiver: HMAC signature check, `event_id` unique constraint for idempotency, store raw payload, then enqueue processing and return `202` fast.
- Out-of-order: treat status as a **rank** (`queued < sent < delivered < opened < clicked`, plus terminal `bounced`/`unsubscribed`). Only move forward. A late `delivered` after `opened` is ignored.
- Mock webhook simulator: a script that replays realistic event batches, including duplicates and reordering, to prove the rules.

### Phase 8 — Analytics and hardening (Milestone 8)

- Aggregations in SQL (`date_trunc`, `FILTER (WHERE ...)`) over `messages`, one query per campaign, not a Python loop.
- Engagement score + report generation in a `ProcessPoolExecutor`, passing only IDs. Result written to a `report` row with a file path.
- `GET /campaigns/{id}/metrics`, `/compare`, `/timeseries?interval=day`, `/reports/{id}/download`.
- A/B winner: minimum sample size (e.g. 1,000 per variant) plus a two-proportion z-test, else "not significant".
- `EXPLAIN (ANALYZE, BUFFERS)` before/after for the heavy query. Keep the output in `docs/PERFORMANCE.md`.
- `scripts/load_test.py` for the two acceptance numbers, plus the latency evidence.
- Test suite last pass: services, transitions, idempotency (same webhook twice, same launch twice, worker restart).

---

## 6. Suggested schedule

| Phase | Milestones | Time |
|---|---|---|
| 0–1 | Skeleton + Customers | Day 1–2 |
| 2 | Auth, RBAC, audit | Day 3 |
| 3 | Segments, templates, import | Day 4–5 |
| 4 | Campaigns | Day 6–7 |
| 5 | Messaging engine | Day 8–9 |
| 6 | Tasks | Day 10 |
| 7 | Events, webhooks | Day 11 |
| 8 | Analytics, load test, docs | Day 12–13 |
| — | Demo polish, seed data, README | Day 14 |

If time is short, cut depth in Phases 6 and 7 (they are the most self-contained) and protect Phases 4, 5 and 8. Those carry the most grading weight.

---

## 7. Decisions to write down (docs/DECISIONS.md)

Write one short entry per item: context, choice, rejected alternative, cost.

1. Offset vs keyset pagination — why keyset, what it costs.
2. Partial unique index for soft-deleted emails.
3. Async API + sync worker subprocesses, and why not one shared engine.
4. Table-backed queue over Celery/Redis.
5. At-least-once delivery with a unique send key = at-most-once effect.
6. Audit written in the service layer, not middleware or ORM events.
7. Rate-limit counter in Postgres, and where it would move with Redis.
8. Consent enforced in one SQL predicate shared by snapshot and sender.
9. Webhook status as a rank, not last-write-wins.
10. Process pool for analytics; IDs passed, not objects.
11. Consent/segment rule whitelist; no raw SQL from users.

---

## 8. What the final working output looks like

A single Git repo. `docker compose up -d && alembic upgrade head && python scripts/seed.py` gives a populated system, and `uvicorn app.main:app` serves `/docs` with every endpoint grouped by milestone.

A demo run, about five minutes:

1. `POST /auth/login` as admin → access + refresh token. Wrong role on `POST /customers` → 403. Six failed logins → 429.
2. `POST /imports` with a 50,000-row CSV → `202` in under a second. `GET /imports/{id}` moves `queued → running → completed` while `GET /customers` keeps answering. `GET /imports/{id}/errors.csv` downloads the rejected rows.
3. `POST /segments` `{plan = pro AND consent.email = true}` → live member count.
4. `POST /templates` + `POST /templates/{id}/preview?customer_id=...` → rendered HTML, then a new version.
5. `POST /campaigns` → add two variants 50/50 → `POST /launch` twice quickly: the first wins, the second gets 409, and `campaign_recipients` holds one frozen audience.
6. Worker logs show bounded concurrent sends, one deliberately failing then retrying, one bouncing, one going dead after retries.
7. Post the same webhook `event_id` twice → one state change. Post `opened` before `delivered` → no regression.
8. `POST /customers/{id}/unsubscribe` mid-send → remaining queued messages for that customer become `skipped`.
9. `GET /campaigns/{id}/metrics` → delivery/open/click/bounce/unsubscribe rates and the A/B winner with a sample-size note.
10. `pytest` green; `docs/PERFORMANCE.md` shows the 50k import and the 500k-message analytics numbers; `docs/DECISIONS.md` answers every "why".

That is the submission: a working API, a seeded demo, two measured acceptance results, and a written defence of every choice.
