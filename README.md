# Clinic Appointment Scheduling (DentalSmile)

A small multi-provider clinic system where **front-desk staff** manage availability and bookings,
**providers** see their own day and log what happened at each visit, and appointments drifting toward a
no-show are flagged before the slot is wasted.

All rules (roles, status moves, overlaps, search, who can see which appointment) are enforced **on the
server**; the interface only hides buttons for convenience.

| | |
|---|---|
|  **Live app** | https://dentalsmile-clinic-appointment-scheduling.onrender.com (free tier: the first request after idle can take up to a minute) |
| **Stack** | Flask, raw SQL (`psycopg2`), PostgreSQL (Supabase), server-rendered Jinja2, vanilla JS, Chart.js |
| **Hosting** | Render (app) + Supabase (database), free tiers |

## Demo logins

Password for every account: `Clinic#2026`

| Role | Email |
|---|---|
| Front desk | `frontdesk@clinic.test` |
| Provider | `dr.rao@clinic.test` |
| Provider | `dr.mehta@clinic.test` |
| Provider | `dr.khan@clinic.test` |

## What it does (the 10 goals)

| # | Goal | Where it lives |
|---|---|---|
| 1 | Accounts and roles (front desk, provider), enforced server-side | `services/auth.py`, `services/appointments.py` |
| 2 | Appointment slots: create, edit while open, book, archive and restore | `services/appointments.py` |
| 3 | Visit notes: added and edited only by the provider who wrote them | `services/appointments.py` |
| 4 | Status machine: Requested, Confirmed, Checked In, Completed, plus No Show and Cancelled with rules | `services/appointments.py` (`transition_status`) |
| 5 | Care team: one scheduling provider plus any number of supporting providers | `services/appointments.py` |
| 6 | Appointment list: server-side search, filters, sorting, pagination with total count | `services/appointments.py` (`search_appointments`) |
| 7 | Bulk recurring slot generation (reports created and skipped) and single-day CSV export | `services/bulk.py` |
| 8 | Dashboard: headline numbers, breakdown by provider and status, 8-week no-show rate chart | `services/dashboard.py` |
| 9 | Append-only timeline of every change (enforced by a database trigger) | `schema.sql`, `appointment_events` |
| 10 | Unconfirmed alerts with count badge, dismissible, reappear in the final hour | `services/alerts.py` |

Extra: **Clinic Mail** (`services/messages.py`), a small staff-to-staff inbox that can link an appointment
only if the recipient is allowed to see it.

### Appointment lifecycle

```
open --book--> requested --confirm--> confirmed --check in--> checked_in --complete--> completed
                    |                     |
                    |                     +--(after start time)--> no_show
                    +---- cancel (with reason, only before check-in) ----> cancelled
```

Any other move is rejected by the server with a message explaining why.
Check-in is only allowed on the day of the appointment (clinic timezone).

### Who can do what

| Action | Front desk | Provider |
|---|---|---|
| Create a slot | for any provider | for themselves only |
| Book a patient into a slot | yes | no |
| Confirm / cancel | yes | no |
| Check in | yes | own appointments |
| Complete | no | own appointments |
| Mark no-show | yes | own appointments |
| Reassign to another provider | yes | no |
| Manage care team | yes | own appointments |
| Add / edit visit notes | no | author only (owner or care team) |
| See alerts and badge | yes | no |
| See appointments | all | own and care-team only |

## Repository structure

```
clinic-appointment-scheduling/
├── app.py                  Flask routes, sessions, error pages (no business rules)
├── db.py                   connection pool, transaction helpers, schema init
├── schema.sql              7 tables, constraints, indexes, append-only trigger
├── seed.py                 demo data, generated relative to "now"
├── requirements.txt        flask, psycopg2-binary, python-dotenv, gunicorn, tzdata
├── render.yaml             optional Render blueprint
├── .env.example            environment variables template (copy to .env)
├── SUBMISSION.md           links, credentials, goal checklist
│
├── services/               all business rules live here
│   ├── auth.py             login, password hashing, current user
│   ├── appointments.py     slots, status machine, care team, notes, search
│   ├── bulk.py             recurring slot generator, day CSV export
│   ├── alerts.py           unconfirmed-appointment alerts and dismissals
│   ├── dashboard.py        KPIs, breakdowns, weekly no-show rate
│   └── messages.py         Clinic Mail (staff inbox)
│
├── templates/              Jinja2 pages
│   ├── base.html, _macros.html, error.html, login.html
│   ├── dashboard.html, slots.html, bulk.html
│   ├── appointments.html, appointment_detail.html
│   └── alerts.html, messages.html
│
├── static/
│   └── style.css
│
├── tests/
│   └── test_invariants.py  55 tests (RBAC, state machine, alerts, bulk, search, CSV, messages)
│
└── docs/
    ├── architecture.md     moving pieces, request path, what was not built
    ├── schema.md           tables, constraints, denormalisation, scaling limits
    ├── plan.md             sessions, estimates vs actual, cuts
    ├── decisions.md        decisions taken and reversed, with reasons
    └── ai-prompts.md       prompts used, including ones that went wrong
```

## How a request flows

```
Browser --> Flask route (app.py) --> service function (services/*.py) --> PostgreSQL
              parses input            checks role, state, overlap         constraints + trigger
              renders template        writes data + timeline event        in ONE transaction
```

Every state change writes its `appointment_events` row in the same transaction as the change itself, so
the timeline can never disagree with the data. The database also enforces what must never break:
no overlapping active slots per provider (exclusion constraint) and no updates, deletes or truncates on
the timeline (triggers).

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then fill in the values below
python db.py init                  # create tables (safe to re-run)
python seed.py                     # DELETES ALL DATA, loads demo data (type 'yes', or use --yes)
python app.py                      # http://127.0.0.1:5000
```

### Environment variables

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string (Supabase **Session pooler** URL; URL-encode special characters in the password) |
| `SECRET_KEY` | long random string used to sign sessions |
| `CLINIC_TZ` | clinic timezone, for example `Asia/Kolkata` |
| `CLINIC_OPEN` / `CLINIC_CLOSE` | optional opening hours, default `10:00 am` and `08:00 pm`; slots outside them are rejected. The clinic is open all 7 days |
| `DB_SSLMODE` | optional, set to `disable` for a local PostgreSQL without SSL |

Never commit `.env`; it is listed in `.gitignore`.

> Seed times are relative to the moment you run it, so the alerts and "checked in right now" demo data
> are only fresh at that moment. Re-run `python seed.py --yes` shortly before a demo.

## Tests

```bash
python -m unittest tests.test_invariants -v
```

55 tests. They run in a throwaway schema (`clinic_test`) of the database in `DATABASE_URL`, created at the
start and dropped at the end, so your real tables are never touched.

## Deploy (Render + Supabase)

1. Create the Supabase project and copy the **Session pooler** connection string
   (Render's free tier is IPv4-only and Supabase's direct host is IPv6).
2. Push to GitHub. In Render: New, Web Service, pick the repo (or use `render.yaml`).
3. Build command `pip install -r requirements.txt`, start command `gunicorn app:app`.
4. Set `DATABASE_URL`, `SECRET_KEY` and `CLINIC_TZ` in the Render dashboard.
5. Create tables and seed once, from your machine, with `.env` pointing at the same database:
   `python db.py init && python seed.py --yes`.
6. Free Render services sleep after about 15 minutes idle; the first request afterwards can take up to a
   minute to wake the app.

## Documentation

Design reasoning is in [`docs/`](docs/): start with [`decisions.md`](docs/decisions.md) for the trade-offs
and [`architecture.md`](docs/architecture.md) for the big picture.