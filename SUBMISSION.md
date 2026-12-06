# Submission: Clinic Appointment Scheduling (DentalSmile)

* **Live URL:** [[https://your-app.onrender.com]]
* **Repository:** [[https://github.com/your-username/your-repo]]
* **Stack:** Flask, raw SQL (psycopg2), PostgreSQL (Supabase), Jinja2, vanilla JS, Chart.js. Hosted on Render (free).

## Demo accounts
Password for all three: `Clinic#2026`

| Role | Email |
|---|---|
| Front desk | `frontdesk@clinic.test` |
| Provider | `dr.rao@clinic.test` |
| Provider | `dr.mehta@clinic.test` |

(`dr.khan@clinic.test` also exists.)

## Render sleep note
Free Render web services sleep after about 15 minutes without traffic. The first request after that can take
up to roughly a minute while the app wakes up; please wait and reload. Demo data is generated relative to
the moment it was seeded, so the alerts and "checked in right now" examples are freshest right after seeding.

## Goal checklist
| # | Goal | Where | Verified by |
|---|---|---|---|
| 1 | Accounts and roles | `services/auth.py`, login/logout, route + service RBAC | `RbacTests` |
| 2 | Slots (create/edit/book/archive/restore/reassign) | `services/appointments.py`, `slots.html`, `appointment_detail.html` | `RbacTests`, `StateMachineTests` |
| 3 | Visit notes (author-only edits) | `add_note` / `edit_note` | `test_only_note_author_can_edit` |
| 4 | Status rules | `transition_status` | `test_illegal_moves_return_400_with_reason` and others |
| 5 | Care team | `add/remove_care_team_member`, `visibility_clause` | `CareTeamTests` |
| 6 | Finding appointments (search/filter/sort/paginate) | `search_appointments`, `appointments.html` | `SearchAndCsvTests` |
| 7 | Bulk availability and CSV | `services/bulk.py` | `BulkTests`, `test_csv_export` |
| 8 | Dashboard (KPIs, breakdowns, 8-week no-show chart) | `services/dashboard.py`, `dashboard.html` | `test_dashboard_numbers_and_chart_data` |
| 9 | Immutable history | `appointment_events` + DB trigger | `test_events_are_immutable_in_the_database` |
| 10 | Unconfirmed alerts (24h / 1h) | `services/alerts.py`, `alerts.html`, sidebar badge | `AlertTests` |
| Extra | Clinic Mail (internal messages, inline reply, access-controlled) | `services/messages.py`, `messages.html` | `MessageTests` |

Run the tests: `python -m unittest tests.test_invariants -v` (37 tests, throwaway schema, real PostgreSQL).

## Honest self-critique
[[REWRITE THIS IN YOUR OWN WORDS. The points below are true of the project today.]]

* **No CSRF tokens.** Cookies are `SameSite=Lax`, which blocks most cross-site POSTs, but a token would be better.
* **No login rate limiting or password reset.** Accounts are seeded only; there is no sign-up.
* **Only the owning provider can mark an appointment completed.** This follows the brief literally, but front
  desk cannot finish a visit if the provider is unavailable.
* **Alerts cover requested appointments starting in the next 24 hours only.** One that already started and is
  still unconfirmed no longer alerts.
* **Single clinic, single timezone.**
* **Clinic Mail was added after the roadmap** and its first version leaked patient names to users without
  access. That was found in review and fixed (see `docs/decisions.md`, decision 10). It has no search,
  attachments or delete.
* **Errors show on a separate error page** rather than inline next to the form (except on the login page).
* **Each page runs a few extra queries** for the sidebar badges; fine at this size (see `docs/schema.md`).
* **Tests run against a real PostgreSQL**, so they need a database with permission to create a schema.
* [[Add your own: what you would do differently, and what you are least sure about.]]

## Process notes
Hours are in `docs/plan.md` and AI use is in `docs/ai-prompts.md`.
[[After you test the live site, add one honest line: what you tested, as whom, and on what date.]]