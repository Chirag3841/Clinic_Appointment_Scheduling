# Submission

## Links

- **GitHub repository:** https://github.com/Chirag3841/Clinic_Appointment_Scheduling
-  **Live application:** https://dentalsmile-clinic-appointment-scheduling.onrender.com

## Notes for the reviewer

- **Slow first load.** The app runs on Render's free tier, which sleeps after about 15 minutes idle. The first
  request after that can take up to a minute while it wakes. Please wait and reload; it is not broken.
- **Demo data is relative to "now".** `seed.py` creates appointments around the moment it is run, so the
  unconfirmed alerts and "checked in right now" examples are freshest right after seeding.
  Last seeded: December 10, 2026 (Asia/Kolkata).
- **A quick tour (about 3 minutes).**
  1. Sign in as front desk. The sidebar **Alerts** badge shows unconfirmed appointments within 24 hours; one
     is inside the final hour, which is the "reappears after dismissal" rule.
  2. Open any appointment: the **timeline** at the bottom lists every change with the actor, and cannot be edited.
  3. **Appointments**: search by patient name, filter, sort, page through results.
  4. **Schedule, Generate recurring slots**: the result lists created and skipped slots.
  5. Sign in as a provider: only that provider's and care-team appointments are visible; try opening
     another provider's appointment URL and you get a 403 with a reason.
- **Extra feature beyond the brief:** Clinic Mail (internal messages between staff, with an inline reply).
  It is not one of the ten goals. A review found it first leaked patient names to users without access;
  this was fixed (see `docs/decisions.md`, decision 10).
- **Tests:** `python -m unittest tests.test_invariants -v`. They need a real PostgreSQL (the overlap constraint
  and the append-only trigger are part of what is tested) and run in a throwaway schema that is dropped
  afterwards, so real data is never touched.
-  **Git history.** Most of the initial application was generated and committed early, and later commits
  capture the review fixes, UI improvements, provider-filter scoping, and documentation updates as each was done.
- **AI use** is described in `docs/ai-prompts.md`, including the outputs that were wrong.

## Demo credentials

| Role | Email | Password |
|------|-------|----------|
| Front desk | `frontdesk@clinic.test` | `Clinic#2026` |
| Provider | `dr.rao@clinic.test` | `Clinic#2026` |
| Provider | `dr.mehta@clinic.test` | `Clinic#2026` |

A third provider, `dr.khan@clinic.test`, uses the same password.

## Stack

| Layer | What you used | Why |
|-------|---------------|-----|
| Frontend | Server-rendered Jinja2 HTML, CSS, a little vanilla JS, Chart.js from a CDN | No build step and one deployable; every rule stays on the server, so the browser can never be the only line of defence. |
| Backend | Python 3 with Flask, raw SQL through psycopg2 (no ORM), gunicorn | Every query is visible and explainable. Locking (`SELECT ... FOR UPDATE`), JSONB and the exclusion constraint are plain SQL. Business rules live in `services/`. |
| Database | PostgreSQL on Supabase | The brief's hardest rules map to Postgres features: an exclusion constraint prevents double-booking even under concurrent requests, a trigger makes the timeline append-only, and `FILTER` aggregates feed the dashboard. |
| Hosting | Render free web service plus Supabase free database | Both are free, and Flask serves pages and API from one service, so there is nothing separate to deploy for the browser side. |

## Goal checklist

| # | Goal | Status | Notes |
|---|------|--------|-------|
| 1 | Accounts and roles | Done | Email and password login (`services/auth.py`). Front desk vs provider is enforced by route decorators and again in the service layer; `RbacTests`. |
| 2 | Appointment slots | Done | Create, edit (only while open), book (same row becomes the appointment), archive, restore, reassign. Archive is refused for live appointments (requested, confirmed, checked in) so a patient never vanishes from the schedule (decision 13). The create form takes start time and duration (editing an open slot takes start and end time); the bulk generator also takes a duration. |
| 3 | Visit notes | Done | Providers add visit notes: the owning provider, or a supporting provider on the care team. Front desk gets a 403 and can only read notes. Only the author can edit a note (403 for everyone else). Every add and edit is written to the timeline. |
| 4 | Appointment status | Done | One function, `transition_status()`, checks who (403) then legality (400 with the allowed next status). No-show is allowed once the start time has passed (decision 14). Cancel only from open, requested or confirmed, and the reason is required. |
| 5 | Care team | Done | Many-to-many `appointment_care_team`. Every provider's lists, search, CSV and dashboard include appointments they own or support. |
| 6 | Finding appointments | Done | Patient name search, provider, status and date filters, sort by time, status or provider, pagination with the total. All in SQL, with a whitelist for sort columns. |
| 7 | Bulk availability and CSV | Done | Generates a weekly pattern for up to 92 days and 2,000 slots per run (Monday to Friday, 10 to 6, in 30-minute slots for two months is 688) using multi-row INSERTs. It reports which slots were created and which were skipped (overlap with an existing slot, or already in the past). Single-day CSV export, limited to what the user may see. |
| 8 | Dashboard | Done | Four headline numbers, tables by provider and by status, and an 8-week no-show-rate line chart. |
| 9 | History you cannot rewrite | Done | `appointment_events` is written in the same transaction as every change, and database triggers reject `UPDATE`, `DELETE`, and `TRUNCATE`, so even front desk or a direct SQL session cannot change it. |
| 10 | Unconfirmed alerts | Done | Requested appointments starting within 24 hours, with a badge for front desk. A 24h dismissal is ignored inside the last hour so the alert reappears. Overdue requested appointments stay listed for 12 hours past their start time until confirmed or cancelled. |

## How much time did you actually spend?

About 14 hours total over 5 days: ~4 hours designing and prompting, ~4 hours reviewing and fixing generated code, ~3 hours testing and debugging, and ~3 hours on UI polish, documentation, and deployment.
See `docs/plan.md` for the session-by-session table.

## What would you do next, with another 12 hours?

1. Collapse the bulk generator's result into a scrollable summary: a two-month run lists hundreds of slots.
2. Add CSRF tokens to every form and rate-limit login attempts.
3. Show validation errors inline next to the form instead of on a separate error page.
4. Add a week-grid calendar view of a provider's day, which is how front desks actually think.
5. Build the stretch idea with the best value: an email digest of tomorrow's unconfirmed appointments.
6. Add basic monitoring so a sleeping or failing free-tier host is noticed.

## What are you least happy with in this codebase, and why?

- **`services/appointments.py` does too many jobs** (slots, state machine, care team, notes, search) in about 500
  lines. It should be split into separate modules.
- **Errors appear on a separate page** instead of beside the field, which is poor for a front desk working fast.
- **Clinic Mail was added after the plan** and shipped with an access-control hole that review caught. Features
  added late get less design time.
- **Every page runs extra queries** for the sidebar badges (unread mail, and alerts for front desk).
- **The first commit contains most of the application**, so the git history does not show the order of building.
