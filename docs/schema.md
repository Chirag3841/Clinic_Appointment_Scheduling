# Schema

Seven tables, all in `schema.sql` (idempotent, and it must work on an empty database). Timestamps are
`timestamptz`. Six tables come from the original brief; `staff_messages` (Clinic Mail) was added afterwards.

## Tables, columns and types

### `users`
| Column | Type | Notes |
|---|---|---|
| id | SERIAL PK | |
| email | TEXT NOT NULL | unique on `lower(email)` |
| password_hash | TEXT NOT NULL | `pbkdf2:sha256` hash |
| name | TEXT NOT NULL | |
| role | TEXT NOT NULL | CHECK `'front_desk'` or `'provider'` |
| created_at | TIMESTAMPTZ NOT NULL | default `now()` |

### `appointments` (slot and appointment in one row)
| Column | Type | Notes |
|---|---|---|
| id | SERIAL PK | |
| provider_id | INTEGER NOT NULL | FK `users(id)`, the scheduling provider |
| start_time, end_time | TIMESTAMPTZ NOT NULL | CHECK `end_time > start_time` |
| status | TEXT NOT NULL | default `'open'`; CHECK one of open, requested, confirmed, checked_in, completed, no_show, cancelled |
| patient_name | TEXT | NULL while `open` |
| patient_contact | TEXT | NULL while `open` |
| cancellation_reason | TEXT | required (non-blank) when cancelled |
| archived_at | TIMESTAMPTZ | NULL means active |
| created_at | TIMESTAMPTZ NOT NULL | default `now()` |

### `appointment_care_team` (supporting providers)
| Column | Type | Notes |
|---|---|---|
| appointment_id | INTEGER NOT NULL | FK `appointments(id)` |
| provider_id | INTEGER NOT NULL | FK `users(id)` |
| assigned_at | TIMESTAMPTZ NOT NULL | default `now()` |
| | | PRIMARY KEY `(appointment_id, provider_id)` |

### `visit_notes`
| Column | Type | Notes |
|---|---|---|
| id | SERIAL PK | |
| appointment_id | INTEGER NOT NULL | FK `appointments(id)` |
| author_id | INTEGER NOT NULL | FK `users(id)`, decides who may edit |
| content | TEXT NOT NULL | CHECK non-blank |
| created_at, updated_at | TIMESTAMPTZ NOT NULL | default `now()` |

### `appointment_events` (append-only timeline)
| Column | Type | Notes |
|---|---|---|
| id | BIGSERIAL PK | |
| appointment_id | INTEGER NOT NULL | FK `appointments(id)` |
| actor_id | INTEGER | FK `users(id)`, who did it |
| event_type | TEXT NOT NULL | see conventions below |
| metadata | JSONB NOT NULL | default `'{}'` |
| created_at | TIMESTAMPTZ NOT NULL | default `now()` |

### `alert_dismissals`
| Column | Type | Notes |
|---|---|---|
| id | SERIAL PK | |
| appointment_id | INTEGER NOT NULL | FK `appointments(id)` |
| dismissed_by | INTEGER NOT NULL | FK `users(id)` |
| dismissed_at | TIMESTAMPTZ NOT NULL | default `now()` |
| window_tier | TEXT NOT NULL | CHECK `'24h'` or `'1h'`; UNIQUE `(appointment_id, window_tier)` |

### `staff_messages` (Clinic Mail)
| Column | Type | Notes |
|---|---|---|
| id | SERIAL PK | |
| sender_id, recipient_id | INTEGER NOT NULL | FK `users(id)` |
| appointment_id | INTEGER | FK `appointments(id)` `ON DELETE SET NULL`; optional link |
| subject, body | TEXT NOT NULL | CHECK non-blank |
| read_at | TIMESTAMPTZ | NULL means unread |
| created_at | TIMESTAMPTZ NOT NULL | default `now()` |

## Relationships
**One-to-many**
* one user (provider) to many appointments (`appointments.provider_id`)
* one appointment to many events, many visit notes, and at most two alert dismissals (one per tier)
* one user to many visit notes (`author_id`), many events (`actor_id`), many alert dismissals
* one user to many messages as sender and many as recipient; one appointment to many messages (optional)

**Many-to-many**
* appointments and supporting providers, through `appointment_care_team`. An appointment can have any number
  of supporting providers, and a provider can support any number of appointments. The scheduling provider
  stays in `appointments.provider_id`, not in this table.

## Which rules live where
**In the database** (cannot be bypassed by any client):
* primary keys, foreign keys, unique `lower(email)`
* `role`, `status` and `window_tier` value lists; `end_time > start_time`
* a booked appointment must have a patient name; a cancelled one must have a non-blank reason
* **no two live slots for one provider overlap** (exclusion constraint, below)
* `appointment_events` rejects UPDATE and DELETE (trigger)
* one alert dismissal per appointment and tier; non-blank notes, subjects and bodies

**In the application** (`services/`), because they need the user, the clock or several rows:
* who may do what (RBAC) and who may see which appointment (visibility)
* which status moves are legal, and the time rules: no-show only after the start time, cancel only before check-in
* edit a slot only while it is open; archive rules; reassignment rules
* the 24h / 1h alert window and when a dismissal is ignored
* only a note's author may edit it; the owner cannot also be a supporting provider
* writing the event in the same transaction as the change

## The overlap constraint
```sql
EXCLUDE USING gist (provider_id WITH =, tstzrange(start_time, end_time) WITH &&)
WHERE (archived_at IS NULL AND status <> 'cancelled')
```
Ranges are half-open `[start, end)`, so back-to-back slots are allowed. Archived and cancelled slots are
excluded from the check, so they never block rebooking that time. It holds even under concurrent requests,
which a check-then-insert in Python cannot guarantee. It needs `btree_gist`, so `CREATE EXTENSION IF NOT EXISTS
btree_gist` is the first statement in `schema.sql`. `staff_messages` is created after `users` and
`appointments` because it references them.

## What I deliberately denormalised
* **Patient details live on the appointment row** (`patient_name`, `patient_contact`); there is no `patients`
  table. Slots turn into appointments on the same row and the brief never asks for patient records, so a
  separate table would add joins and a matching step. The cost is that the same patient repeats across rows.
* **The current status is stored on the appointment** even though it could be derived from the events. Search,
  filters, the dashboard and the alert index need it without replaying history.
* **`cancellation_reason` is stored both on the appointment and in the event.** The row answers "why was this
  cancelled?" quickly; the event keeps the record.
* **Events keep snapshots in `metadata`** (patient name when booked, provider names on reassignment, the
  previous text of an edited note). The timeline stays accurate even if a name later changes.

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

1. **Bulk slot generation.** It uses multi-row INSERTs of 100 rows each, so a 700-slot run is about 16
   statements instead of about 1,400, and round trips no longer grow with every slot. What is left is the
   per-run limit (2,000 slots) and the time to render a very long result page. Fix at larger scale: run
   generation as a background job and page the result.
2. **Patient-name search.** `ILIKE '%term%'` cannot use a B-tree index, so it scans every visible row, and
   it is combined with `COUNT(*)` for pagination. Fix: a `pg_trgm` GIN index on `patient_name`, and
   keyset pagination or an estimated count.
3. **Per-page overhead queries.** Every page runs the sidebar queries (unread mail, and for front desk the
   alert count) before its own, and each checkout runs a `SET search_path` round trip. Fix: cache the badge
   counts for a few seconds, and skip the `SET` when no custom schema is in use.
4. **Pool size vs the free tier.** The pool allows 10 connections per process, while Supabase limits total
   connections, and more gunicorn workers multiply that. Fix: size the pool to the plan, or use transaction mode.
5. **Dashboard aggregates** scan the whole `appointments` table on each load. Fix: restrict to date ranges,
   cache for a short time, or keep a daily summary table.
6. **`appointment_events` growth.** It is the fastest-growing table and is never updated, so partition it by
   month and keep `(appointment_id, created_at)` for the timeline lookup.
7. **The visibility `EXISTS` subquery** on the care-team table runs per row (and per message when an
   appointment chip is shown). The index keeps it cheap, but it is the first thing to inspect with `EXPLAIN`
   if provider search slows.