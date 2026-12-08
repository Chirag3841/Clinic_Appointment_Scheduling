# Clinic Appointment Scheduling (DentalSmile)

Flask + raw SQL (`psycopg2`) + PostgreSQL (Supabase) + server-rendered Jinja2 + vanilla JS + Chart.js.
All rules (roles, status moves, overlaps, search/sort/pagination, who can see which appointment) are enforced
on the server.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # fill in DATABASE_URL (Supabase *Session pooler* string) and SECRET_KEY
python db.py init           # create tables (safe to re-run, works on an empty database)
python seed.py              # DELETES ALL DATA, loads demo data (type 'yes')
python app.py               # http://127.0.0.1:5000
```
Demo logins (password `Clinic#2026` for all): `frontdesk@clinic.test`, `dr.rao@clinic.test`,
`dr.mehta@clinic.test`, `dr.khan@clinic.test`.

Seed times are generated relative to the moment you run it, so the alerts and "checked in right now"
demo data are fresh only at that moment. Re-run `python seed.py` shortly before a demo.

## Tests
```bash
python -m unittest tests.test_invariants -v
```
43 tests. They run in a throwaway schema (`clinic_test`) of the database in `DATABASE_URL`, created at the
start and dropped at the end. Your real tables are never touched.

## Deploy (Render + Supabase)
1. Push to GitHub. Render -> New -> Web Service -> pick the repo.
2. Build command `pip install -r requirements.txt`, start command `gunicorn app:app` (or use `render.yaml`).
3. Environment variables: `DATABASE_URL` (Supabase **Session pooler** string, because Render's free tier
   is IPv4-only and Supabase's direct host is IPv6), `SECRET_KEY` (long random string), `CLINIC_TZ`.
4. Create tables and seed once, from your own machine, with `.env` pointing at the same Supabase database:
   `python db.py init && python seed.py --yes`.
5. Free Render services sleep after about 15 minutes idle; the first request afterwards can take up to
   about a minute to wake the app.

## Layout
```
app.py            routes, sessions, error pages (no business rules)
db.py             connection pool + transaction helpers
schema.sql        7 tables, constraints, indexes, append-only trigger
seed.py           demo data
services/         auth, appointments (slots/state machine/care team/notes/search), bulk, alerts,
                  dashboard, messages (Clinic Mail)
templates/ static/ tests/ docs/
```