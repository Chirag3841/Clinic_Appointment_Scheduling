# Schema

Seven tables, all in `schema.sql` (idempotent). Timestamps are `timestamptz`. Six come from the original
brief; `staff_messages` (Clinic Mail) was added afterwards.

| Table | Purpose | Notable constraints |
|---|---|---|
| `users` | accounts | `role IN ('front_desk','provider')`; unique `lower(email)` |
| `appointments` | slot **and** appointment (one row for its whole life) | status `CHECK`; `end > start`; booked rows need `patient_name`; cancelled rows need a non-blank reason; **exclusion constraint**: no two live slots for one provider overlap |
| `appointment_care_team` | supporting providers (many-to-many) | PK `(appointment_id, provider_id)` |
| `visit_notes` | clinical notes | non-blank content; `author_id` drives edit rights |
| `appointment_events` | append-only timeline | `metadata JSONB`; trigger forbids UPDATE/DELETE |
| `alert_dismissals` | hidden alerts | `UNIQUE (appointment_id, window_tier)`; tier `IN ('24h','1h')` |
| `staff_messages` | Clinic Mail between staff | non-blank subject and body; optional `appointment_id` (`ON DELETE SET NULL`); `read_at` NULL means unread |

## The overlap constraint
```sql
EXCLUDE USING gist (provider_id WITH =, tstzrange(start_time, end_time) WITH &&)
WHERE (archived_at IS NULL AND status <> 'cancelled')
```
Ranges are half-open `[start, end)`, so back-to-back slots are allowed. Archived and cancelled slots are
excluded from the check, so they never block rebooking that time. It holds even under concurrent requests,
which a check-then-insert in Python cannot guarantee. Requires `btree_gist`, so `CREATE EXTENSION IF NOT
EXISTS btree_gist` is the first statement in `schema.sql`.

## Order matters in schema.sql
`staff_messages` references `users` and `appointments`, so it is created after both. On a fresh database,
`python db.py init` must succeed from an empty schema, and the test suite relies on that.

## Event conventions
`event_type` is `slot_created`, `slot_edited`, `slot_archived`, `slot_restored`, `status_changed`
(`{from, to, reason?}`), `provider_reassigned`, `care_team_added`, `care_team_removed`, `note_added`,
`note_edited` (`{note_id, previous_content}`), `alert_dismissed` (`{window_tier}`).
Clinic Mail does not write events: message text can mention patients and is kept out of the appointment timeline.

## Indexes
* `users`: unique `lower(email)`
* `appointments`: `(provider_id, start_time)`, `(start_time)`, `(status)`, partial `(start_time) WHERE
  status='requested' AND archived_at IS NULL` (alerts)
* `appointment_care_team`: `(provider_id)`
* `visit_notes`: `(appointment_id, created_at)`
* `appointment_events`: `(appointment_id, created_at, id)`
* `staff_messages`: `(recipient_id, read_at, created_at DESC)` for the inbox and unread count,
  `(sender_id, created_at DESC)` for sent mail

## What breaks first at 100x scale
Today's data is tens of appointments; 100x is still small for Postgres, so the first real problems are in how
the app uses it, in roughly this order:

1. **Patient-name search.** `ILIKE '%term%'` cannot use a B-tree index, so it scans every visible row, and
   it is combined with `COUNT(*)` for pagination. Fix: `pg_trgm` GIN index on `patient_name`, and
   keyset pagination or an estimated count for large result sets.
2. **Per-page overhead queries.** Every page runs the navbar queries (unread mail count, and for front desk
   the alert count) before its own queries. Each checkout also runs a `SET search_path` round trip. Fix: cache
   the badge counts for a few seconds, and drop the `SET` when no custom schema is in use.
3. **Pool size vs. the free tier.** The pool allows 10 connections per process, while the Supabase free tier
   limits total connections. More gunicorn workers multiply that. Fix: size the pool to the plan, or use
   Supavisor transaction mode.
4. **Dashboard aggregates** scan the whole `appointments` table on each load. Fix: restrict to the relevant
   date ranges (indexes support this), cache for a short TTL, or maintain a daily summary table.
5. **`appointment_events` growth.** It is the fastest-growing table and is never updated, so partition it by
   month and keep `(appointment_id, created_at)` for the timeline lookup.
6. **Provider visibility `EXISTS` subquery** on the care-team table runs per row (and per message when
   an appointment chip is shown); the care-team indexes keep it cheap, but it is the first thing to inspect
   with `EXPLAIN` if provider search slows.