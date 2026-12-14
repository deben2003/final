# Marketing Operations Backend

API-only backend for a marketing team. This codebase implements **Milestone 1
(Foundation and Customer Management)** and **Milestone 2 (Authentication and Access
Control)**.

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
app/api    routers (health, v1/auth, v1/api-keys, v1/customers)
app/models ORM models and enums
app/schemas request and response models
app/repositories SQL only
app/services business rules
tests      pytest fixtures and tests
alembic    migrations
```

## Endpoints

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

# 3. List customers with keyset pagination
curl "http://127.0.0.1:8000/api/v1/customers?limit=2&sort=newest" \
  -H "Authorization: Bearer $TOKEN"
curl "http://127.0.0.1:8000/api/v1/customers?limit=2&cursor=<next_cursor>" \
  -H "Authorization: Bearer $TOKEN"
```

Index and design choices: `docs/DECISIONS.md`.
