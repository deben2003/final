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
| `ix_customers_custom_attributes` (GIN) | Filters on `custom_attributes` keys |
| `ix_customer_tags_tag` | `?tag=` filter |
| `ix_customer_consents_channel_status` | `?channel=&consent=` filter |

**Why no index for `?q=`.** Search uses `LIKE '%text%'`, which a B-tree cannot serve. The
honest fix is the `pg_trgm` extension plus a GIN trigram index. It is not added yet because
it needs an extension install; the trigram index is the documented next step once the table
is large enough for it to matter.

## 4. Consent model

**Choice.** One row per `(customer_id, channel)`. No row means consent was never given, so
"no row" is not the same as "revoked". Responses show all three channels, with `not_set`
for a missing row.

**Why.** Anyone without a granted consent for a channel must be excluded from that channel.
A missing row must exclude them too. Keeping the third state visible avoids treating
"never asked" as "refused" in later reporting.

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
delete and the deleted-customer view. admin adds API key issuance and user creation.

## 9. Audit written in the service layer

**Choice.** `record_audit(...)` is called inside the customer service, in the same
transaction as the change. The route passes an `Actor` value object.

**Why.** Middleware cannot see the target row or the old values. SQLAlchemy events cannot
see the actor. A service call has both, and it rolls back with the change, so a failed
write never leaves an audit row.

**Cost.** Every new write path must call it. The tests check that a failed create leaves
zero rows, and that create, update and delete each leave one.

## 10. Login rate limit in Postgres

**Choice.** A fixed-window counter table, incremented with one
`INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`. Key is `login:<ip>:<email>`.
Default 5 attempts per 60 seconds.

**Why.** Several API instances share the database, so a counter in process memory would
be wrong. One statement is atomic, so two parallel attempts cannot both read a low count.

**Cost.** A fixed window can allow up to twice the limit across a window boundary. A
sliding window or token bucket is the next step. This log keeps that honest rather than
pretending it is exact.
