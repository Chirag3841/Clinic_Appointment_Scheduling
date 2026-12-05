# Submission: Clinic Appointment Scheduling

* **Live URL:** <<FILL IN: your Render URL>>
* **Repository:** <<FILL IN: https://github.com/<you>/clinic-appointment-scheduling>>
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
| 1 | Accounts and roles | `services/auth.py`, `app.py` login/logout, route + service RBAC | `RbacTests` |
| 2 | Slots (create/edit/book/archive/restore/reassign) | `services/appointments.py`, `slots.html`, `appointment_detail.html` | `RbacTests`, `StateMachineTests` |
| 3 | Visit notes (author-only edits) | `add_note` / `edit_note` | `test_only_note_author_can_edit` |
| 4 | Status rules | `transition_status` | `test_illegal_moves_return_400_with_reason` and others |
| 5 | Care team | `add/remove_care_team_member`, `visibility_clause` | `CareTeamTests` |
| 6 | Finding appointments (search/filter/sort/paginate) | `search_appointments`, `appointments.html` | `SearchAndCsvTests` |
| 7 | Bulk availability and CSV | `services/bulk.py` | `BulkTests`, `test_csv_export` |
| 8 | Dashboard | `services/dashboard.py`, `dashboard.html` | `test_dashboard_numbers_and_chart_data` |
| 9 | Immutable history | `appointment_events` + DB trigger | `test_events_are_immutable_in_the_database` |
| 10 | Unconfirmed alerts (24h / 1h) | `services/alerts.py`, `alerts.html`, navbar badge | `AlertTests` |

Run the tests: `python -m unittest tests.test_invariants -v` (30 tests, throwaway schema).

## Honest self-critique
<<REVIEW AND REWRITE IN YOUR OWN WORDS. Draft based on what is known:>>

* **No CSRF tokens.** Cookies are `SameSite=Lax`, which blocks most cross-site POSTs, but a token would be better.
* **No login rate limiting or password reset.** Accounts are seeded only; there is no sign-up.
* **A new DB connection per query.** Fine at this size and simple to read; it would be the first thing to fix
  under load (see `docs/schema.md`).
* **Single clinic timezone**, single clinic.
* **Only the owning provider can mark an appointment completed.** Follows the brief literally, but it means
  front desk cannot finish a visit if the provider is unavailable.
* **Alerts cover requested appointments starting in the next 24 hours only.** One that already started and is
  still unconfirmed no longer alerts.
* **UI is deliberately plain**, with minimal CSS and no client-side validation beyond HTML attributes.
  Errors show on a separate error page rather than inline next to the form.
* **Not yet checked on the live deployment by the assistant that wrote this**: tests and seed were run against
  a local Postgres. <<Update this line after you test the live URL as front desk and two providers.>>
* **Timing and AI-use details** are in `docs/plan.md` and `docs/ai-prompts.md`: fill in the actual hours.
