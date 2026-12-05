# Architecture

## Shape
A single Flask app. Browsers talk to server-rendered Jinja2 pages; there is no client-side framework and no
JSON API. Vanilla JS is limited to Chart.js on the dashboard.

```
browser -> app.py (routes) -> services/*.py (ALL rules) -> db.py (psycopg2, raw SQL) -> PostgreSQL (Supabase)
```

* **app.py** parses forms and query strings, calls one service function, flashes a message, redirects. It
  holds no business rules. One `HTTPException` handler turns every 400/403/404 into a page (or JSON) that
  states *why*.
* **services/** hold every rule, so a rule cannot be bypassed by crafting a request:
  * `auth.py`: password hashing (`pbkdf2:sha256`), `g.user` loading, `login_required`, `front_desk_required`.
  * `appointments.py`: slots, archive/restore, reassign, the status state machine, care team, visit notes,
    the visibility rule, and search/filter/sort/pagination.
  * `bulk.py`: recurring generator with collision report, single-day CSV export.
  * `alerts.py`: 24h / 1h unconfirmed alerts and tiered dismissal.
  * `dashboard.py`: KPIs, breakdowns, 8-week no-show rate.
* **db.py**: one short-lived connection per call or per `transaction()` block. `transaction()` commits on
  success and rolls back on any exception.

## Authorization (defence in depth)
1. Route decorators (`login_required`, `front_desk_required`) for coarse checks.
2. Service functions re-check the actor's role and ownership on every call (tests call both layers).
3. The database enforces what it can: CHECK constraints, an overlap exclusion constraint, an append-only
   trigger on `appointment_events`.

Visibility rule (`visibility_clause`): front desk sees everything; a provider sees appointments they own
**or** are on the care team of. The same SQL fragment scopes search, schedule, CSV export and dashboard.

| Action | Front desk | Provider (owner) | Provider (care team) |
|---|---|---|---|
| Create slot | any provider | self only | self only |
| Edit slot (only while `open`) | yes | yes | no |
| Book (open -> requested) | yes | no | no |
| Confirm / Cancel | yes | no | no |
| Check in / No-show | yes | yes | no |
| Mark completed | no | yes | no |
| Reassign provider | yes | no | no |
| Archive / restore, manage care team | yes | yes | no |
| Add note | yes | yes | yes |
| Edit note | author only | author only | author only |
| Alerts | yes | no | no |

## Status state machine
```
open --book--> requested --confirm--> confirmed --check in--> checked_in --complete--> completed
                                          |
                                          +--no_show (only once start_time has passed)

cancel: allowed from open / requested / confirmed, reason mandatory.
Rejected (400) from checked_in / completed / no_show / cancelled.
```
`transition_status()` locks the row (`SELECT ... FOR UPDATE`), checks *who* (403) then *whether legal* (400,
with a message listing the allowed next status), updates, and inserts the event, all in one transaction.

## Immutable timeline
`appointment_events` is append-only: no UPDATE/DELETE routes exist, and a database trigger rejects both
statements. Every change (slot created/edited/archived/restored, status changes, reassignment, care-team
changes, notes added/edited, alert dismissed) inserts a row in the *same transaction* as the change, so the
timeline cannot disagree with the data. Edited notes keep their previous text inside the event.

## Time
All timestamps are `timestamptz`. "Today", "this week" and display use one clinic timezone (`CLINIC_TZ`,
default `Asia/Kolkata`). HTML `datetime-local` inputs are interpreted in that timezone.

## Deployment
Render free web service runs `gunicorn app:app`. Supabase Postgres via the Session pooler (IPv4). Config is
via `DATABASE_URL`, `SECRET_KEY`, `CLINIC_TZ`. Session cookies are HttpOnly, SameSite=Lax, and Secure on Render.
