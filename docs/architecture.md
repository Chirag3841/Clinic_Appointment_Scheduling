# Architecture

## Diagram 
<img width="1283" height="657" alt="image" src="https://github.com/user-attachments/assets/72f5ee42-8dcd-4bbb-865a-a5410637c329" />


## The moving pieces and where each runs
| Piece | What it is | Where it runs |
|---|---|---|
| Browser | Renders server-sent HTML; a little vanilla JS (password show/hide, inline reply) and Chart.js on the dashboard | The user's device |
| Flask app | Routes, sessions, error pages (`app.py`) and all business rules (`services/`) | Render free web service, started with `gunicorn app:app` |
| PostgreSQL | The only datastore, including constraints and a trigger | Supabase free tier, reached over TLS through the Session pooler |

There is no separate API, no single-page app and no background worker. Pages are rendered on the server, and
things like alerts are computed when a page is viewed, not pushed.

## How they talk
```
browser --HTTPS, signed session cookie--> app.py (routes) -> services/*.py (ALL rules)
                                              -> db.py (psycopg2 pool, raw SQL) --TLS--> PostgreSQL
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
  * `messages.py`: Clinic Mail, internal messages between staff, optionally linked to an appointment.
* **db.py**: a small `ThreadedConnectionPool` (1 to 10 connections). A checkout runs `SET search_path` on a
  new connection, one idle for more than 30 seconds, or one whose schema no longer matches `DB_SCHEMA`, doubling as a health check: a connection the database
  or pooler has silently dropped is discarded (freeing its pool slot) and the checkout is retried once.
  `transaction()` commits on success and rolls back on any exception.
* **templates/ and static/style.css**: a sidebar layout for signed-in users and a split-screen layout for the
  login page. Flash messages are a template block, so the login page shows them inside the form panel.

## Request path: front desk confirms a requested appointment
This is one representative action, end to end.

1. **Browser.** On `/appointments/42` the front-desk user clicks **Confirm**. The browser sends
   `POST /appointments/42/status` with `status=confirmed` and its signed session cookie.
2. **Render.** gunicorn hands the request to Flask.
3. **Who is this?** The `before_request` hook calls `auth.load_current_user()`, which reads `user_id` from
   the session and loads the user into `g.user`.
4. **Route.** `change_status()` is wrapped by `@auth.login_required`; with no user it redirects to the login page.
   Otherwise it calls `appointments.transition_status(g.user, 42, "confirmed", reason=...)`.
5. **Transaction opens.** `db.transaction()` checks a connection out of the pool (a health check runs only if the
   connection is new or has been idle for more than 30 seconds) and starts a transaction.
6. **Lock.** `SELECT ... FROM appointments WHERE id = 42 FOR UPDATE`. A missing row is a 404, and a concurrent
   change to the same appointment has to wait.
7. **May this user see it?** `_require_view()` gives a 403 if not.
8. **May this user do this?** Moving to `confirmed` is allowed for front desk only. A provider gets 403
   "Only front-desk staff can confirm appointments."
9. **Is the move legal?** `requested -> confirmed` is allowed. Anything else is a 400 whose message names the
   allowed next status.
10. **Write.** `UPDATE appointments SET status = 'confirmed'`, then an `INSERT` into `appointment_events` with the
    actor and `{from: "requested", to: "confirmed"}`.
11. **Commit.** Both statements commit together, or neither does (any exception rolls back). The connection
    returns to the pool.
12. **Response.** The route flashes "Status changed to confirmed." and redirects to `/appointments/42`.
13. **Next page view.** `get_appointment_detail()` loads the appointment, care team, notes and events, so the
    timeline shows the new entry. The sidebar badge is recomputed on every render, so this appointment no
    longer counts as an unconfirmed alert.

If step 7, 8 or 9 fails, the exception is a werkzeug 403/400; the transaction rolls back (no event is written),
and `handle_http_error` renders the explanation.

## Authorization (defence in depth)
1. Route decorators (`login_required`, `front_desk_required`) for coarse checks.
2. Service functions re-check the actor's role and ownership on every call (tests call both layers).
3. The database enforces what it can: CHECK constraints, an overlap exclusion constraint, an append-only
   trigger on `appointment_events`.

Visibility rule (`visibility_clause`): front desk sees everything; a provider sees appointments they own
**or** are on the care team of. The same SQL fragment scopes search, schedule, CSV export, the dashboard
**and Clinic Mail** (the appointment picker, linking an appointment to a message, and the appointment chip
and patient name shown in an inbox).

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
| Add note | no | yes | yes |
| Edit note | author only | author only | author only |
| Alerts | yes | no | no |
| Send mail to a colleague | yes | yes | yes |
| Link an appointment to a mail | any | only ones they can see | only ones they can see |
| Mark mail as read | recipient only | recipient only | recipient only |

## Status state machine
```
open --book--> requested --confirm--> confirmed --check in--> checked_in --complete--> completed
                                          |
                                          +--no_show (only once start_time has passed)

cancel: allowed from open / requested / confirmed, reason mandatory.
Rejected (400) from checked_in / completed / no_show / cancelled.
```

## Immutable timeline
`appointment_events` is append-only: no UPDATE/DELETE routes exist, and database triggers reject `UPDATE`,
`DELETE`, and `TRUNCATE`. Every change (slot created/edited/archived/restored, status changes, reassignment, care-team
changes, notes added/edited, alert dismissed) inserts a row in the *same transaction* as the change, so the
timeline cannot disagree with the data. Edited notes keep their previous text inside the event.
Clinic Mail is deliberately not copied into this timeline.

## Clinic Mail
`staff_messages` holds sender, recipient, subject, body, an optional appointment link and a `read_at` time.
There are no edit or delete routes. **Reply** opens an inline form under the message; submitting it goes
through the normal send route with a `reply_to` id, which also marks the original as read, but only if the
current user is its recipient (a forged id is ignored).

## Time
All timestamps are `timestamptz`. "Today", "this week" and display use one clinic timezone (`CLINIC_TZ`,
default `Asia/Kolkata`). HTML `datetime-local` inputs are interpreted in that timezone.

## Deployment
Render free web service runs `gunicorn app:app`. Supabase Postgres via the Session pooler (IPv4, which Render's
free tier needs). Config is via `DATABASE_URL`, `SECRET_KEY`, `CLINIC_TZ`, never in the repository. Session
cookies are HttpOnly, SameSite=Lax, and Secure on Render.

## What I decided not to build
* **None of the brief's stretch ideas:** reminder messages, recurring appointments, patient self-service
  booking, a waitlist, visit-type default durations, rooms or equipment, a printable day sheet, billing
  notes, an email digest. The ten goals came first.
* **No JSON API or single-page front end.** Server-rendered pages keep every rule in one place.
* **No background jobs or push.** Alerts are computed when a page is viewed, so nothing runs if nobody is
  looking. A scheduler would be needed for reminders or digests.
* **No patient accounts, sign-up or password reset.** Staff accounts are seeded.
* **No CSRF tokens and no login rate limiting.** Cookies are `SameSite=Lax`, which blocks most cross-site
  POSTs.
* **No multi-clinic or per-user timezones.** One clinic, one timezone.
* **No real-time updates.** Pages refresh on reload.
