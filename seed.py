"""Reset the database and load demo data.

    python seed.py          # asks for confirmation
    python seed.py --yes    # no prompt

WARNING: TRUNCATES ALL TABLES. Never run it against a database holding real data.

Demo data (all times are generated relative to "now", so alerts always have something to show):
- 1 front-desk user + 3 providers (same demo password, printed at the end)
- ~20 past appointments over the last 8 weeks (completed / no_show / cancelled, fixed weekly pattern)
- 5 appointments around "now" (completed, checked in right now, confirmed)
- 4 'requested' appointments: within 1h, ~6h, ~20h, and ~30h (outside the 24h window)
  - the 1h one and the 6h one carry a '24h' dismissal, so you can see
        "dismissed stays hidden" (6h) and "dismissed reappears inside 1h" (1h)
- 7 future appointments (open, confirmed, one archived)
- 3 completed appointments with a supporting provider on the care team and visit notes
"""
import random
import sys
from datetime import datetime, timedelta

from psycopg2.extras import Json

import db
from services.auth import hash_password

DEMO_PASSWORD = "Clinic#2026"
USERS = [
    ("frontdesk@clinic.test", "Farah Desai", "front_desk"),
    ("dr.rao@clinic.test", "Dr. Anika Rao", "provider"),
    ("dr.mehta@clinic.test", "Dr. Sameer Mehta", "provider"),
    ("dr.khan@clinic.test", "Dr. Zoya Khan", "provider"),
]
PATIENTS = [
    "Aarav Sharma", "Diya Patel", "Rohan Gupta", "Isha Verma", "Kabir Singh", "Meera Nair",
    "Arjun Reddy", "Sana Qureshi", "Vikram Joshi", "Neha Kapoor", "Imran Ali", "Pooja Iyer",
    "Rahul Bose", "Tara Menon", "Yash Malhotra", "Anaya Das",
]
CANCEL_REASONS = ["Patient felt better", "Patient travelling", "Provider unavailable", "Rescheduled by patient"]

# Statuses an appointment passed through, in order, before reaching its final status.
PATHS = {
    "open": [],
    "requested": ["requested"],
    "confirmed": ["requested", "confirmed"],
    "checked_in": ["requested", "confirmed", "checked_in"],
    "completed": ["requested", "confirmed", "checked_in", "completed"],
    "no_show": ["requested", "confirmed", "no_show"],
    "cancelled": ["requested", "cancelled"],
}

NOW = datetime.now(db.CLINIC_TZ).replace(second=0, microsecond=0)
TODAY = NOW.date()
rng = random.Random(42)  # deterministic demo data


def round5(dt):
    return dt.replace(minute=dt.minute - dt.minute % 5)


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=db.CLINIC_TZ)


def make_contact(patient_name):
    """Return either a 10-digit phone number or an email address matching booking validation."""
    if rng.random() < 0.6:
        return f"{rng.choice(['9', '8', '7'])}{rng.randint(100000000, 999999999)}"
    slug = patient_name.lower().replace(" ", ".")
    return f"{slug}@gmail.com"


def weekday_after(n):
    """The date of the n-th weekday after today."""
    d = TODAY
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def when(a, state):
    """Timestamp at which an appointment entered `state` (never in the future)."""
    s, e = a["start"], a["end"]
    return {
        "requested": min(s - timedelta(days=2), NOW - timedelta(hours=2)),
        "confirmed": min(s - timedelta(days=1), NOW - timedelta(hours=1)),
        "checked_in": s,
        "completed": e,
        "no_show": s + timedelta(minutes=15),
        "cancelled": min(s - timedelta(hours=12), NOW - timedelta(minutes=30)),
    }[state]


def build_events(a, fd_id):
    """(actor_id, event_type, created_at, metadata) rows, oldest first."""
    actor = {"requested": fd_id, "confirmed": fd_id, "checked_in": fd_id,
             "completed": a["provider_id"], "no_show": a["provider_id"], "cancelled": fd_id}
    created_at = min(a["start"] - timedelta(days=7), NOW - timedelta(hours=3))
    events = [(a["provider_id"], "slot_created", created_at, {
        "provider_id": a["provider_id"],
        "start_time": a["start"].isoformat(),
        "end_time": a["end"].isoformat(),
    })]
    prev = "open"
    for state in PATHS[a["status"]]:
        meta = {"from": prev, "to": state}
        if state == "requested":
            meta["patient_name"] = a["patient_name"]
        if state == "cancelled":
            meta["reason"] = a["reason"]
        events.append((actor[state], "status_changed", when(a, state), meta))
        prev = state
    if a["archived"]:
        events.append((a["provider_id"], "slot_archived", NOW - timedelta(days=1), {}))
    return events


def seed():
    with db.transaction() as cur:
        # Demo/test reset only: the append-only guard is switched off for this transaction and back on below.
        cur.execute("ALTER TABLE appointment_events DISABLE TRIGGER appointment_events_no_truncate")
        cur.execute("TRUNCATE alert_dismissals, appointment_events, visit_notes, "
                    "appointment_care_team, appointments, users RESTART IDENTITY CASCADE")
        cur.execute("ALTER TABLE appointment_events ENABLE TRIGGER appointment_events_no_truncate")

        pw_hash = hash_password(DEMO_PASSWORD)
        users = []
        for email, name, role in USERS:
            cur.execute("INSERT INTO users (email, password_hash, name, role) VALUES (%s,%s,%s,%s) "
                        "RETURNING id, name, role", (email, pw_hash, name, role))
            users.append(cur.fetchone())
        fd_id = next(u["id"] for u in users if u["role"] == "front_desk")
        provider_ids = [u["id"] for u in users if u["role"] == "provider"]
        user_names = {u["id"]: u["name"] for u in users}

        # ---- plan the appointments in memory (no provider double-booking) ----
        busy = {pid: [] for pid in provider_ids}
        appts = []

        def add(start, preferred, status, minutes=30, reason=None, archived=False, dismissed=False):
            end = start + timedelta(minutes=minutes)
            for pid in [preferred] + [p for p in provider_ids if p != preferred]:
                if all(end <= s or start >= e for s, e in busy[pid]):
                    busy[pid].append((start, end))
                    booked = status != "open"
                    patient_name = rng.choice(PATIENTS) if booked else None
                    appts.append({
                        "provider_id": pid, "start": start, "end": end, "status": status,
                        "patient_name": patient_name,
                        "patient_contact": make_contact(patient_name) if booked else None,
                        "reason": reason, "archived": archived, "dismissed": dismissed,
                    })
                    return

        # Past 8 weeks (weekdays only). A fixed status pattern per 7-day window, most recent first, so the
        # no-show chart has a believable shape (the chart uses calendar weeks, so exact bars shift a little).
        week_patterns = [
            ["no_show", "completed", "completed"],
            ["completed", "no_show"],
            ["completed", "cancelled", "completed"],
            ["completed", "cancelled"],
            ["completed", "no_show", "completed"],
            ["completed", "completed"],
            ["no_show", "completed", "completed"],
            ["completed", "no_show"],
        ]
        for week, pattern in enumerate(week_patterns):
            days = [TODAY - timedelta(days=d) for d in range(7 * week + 1, 7 * week + 8)]
            days = [d for d in days if d.weekday() < 5]
            chosen = rng.sample(days, len(pattern))
            if week == 0:  # put the first (a no-show) on the most recent weekday: it lands in "this week"
                chosen.sort(reverse=True)
            for day, status in zip(chosen, pattern):
                start = at(day, rng.choice([9, 10, 11, 14, 15, 16]), rng.choice([0, 30]))
                add(start, rng.choice(provider_ids), status,
                    reason=rng.choice(CANCEL_REASONS) if status == "cancelled" else None)

        # Around "now"
        for i, (offset, status) in enumerate([(-240, "completed"), (-120, "completed"),
                                              (-15, "checked_in"), (60, "confirmed"), (180, "confirmed")]):
            add(round5(NOW + timedelta(minutes=offset)), provider_ids[i % 3], status)

        # Unconfirmed ('requested') alerts: <1h, ~6h, ~20h, and ~30h (outside the 24h window)
        add(round5(NOW + timedelta(minutes=40)), provider_ids[0], "requested", dismissed=True)
        add(round5(NOW + timedelta(hours=6)), provider_ids[1], "requested", dismissed=True)
        add(round5(NOW + timedelta(hours=20)), provider_ids[2], "requested")
        add(round5(NOW + timedelta(hours=30)), provider_ids[0], "requested")

        # Future
        add(at(weekday_after(1), 10, 0), provider_ids[0], "open")
        add(at(weekday_after(2), 11, 0), provider_ids[1], "open")
        add(at(weekday_after(3), 14, 0), provider_ids[2], "open")
        add(at(weekday_after(4), 9, 0), provider_ids[0], "open", archived=True)
        add(at(weekday_after(2), 9, 30), provider_ids[1], "confirmed")
        add(at(weekday_after(3), 15, 0), provider_ids[0], "confirmed")
        add(at(weekday_after(5), 10, 30), provider_ids[2], "confirmed")

        # ---- write them ----
        for a in appts:
            cur.execute(
                "INSERT INTO appointments (provider_id, start_time, end_time, status, patient_name, "
                "patient_contact, cancellation_reason, archived_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING id",
                (a["provider_id"], a["start"], a["end"], a["status"], a["patient_name"],
                 a["patient_contact"], a["reason"], NOW - timedelta(days=1) if a["archived"] else None))
            a["id"] = cur.fetchone()["id"]
            for actor_id, event_type, created_at, meta in build_events(a, fd_id):
                cur.execute(
                    "INSERT INTO appointment_events (appointment_id, actor_id, event_type, metadata, created_at) "
                    "VALUES (%s,%s,%s,%s,%s)", (a["id"], actor_id, event_type, Json(meta), created_at))
            if a["dismissed"]:
                cur.execute(
                    "INSERT INTO alert_dismissals (appointment_id, dismissed_by, dismissed_at, window_tier) "
                    "VALUES (%s,%s,%s,'24h')", (a["id"], fd_id, NOW - timedelta(hours=1)))

        # ---- care team + visit notes on a few completed appointments ----
        for i, a in enumerate([a for a in appts if a["status"] == "completed"][:3]):
            other = next(p for p in provider_ids if p != a["provider_id"])
            added_at = a["start"] - timedelta(days=1)
            cur.execute("INSERT INTO appointment_care_team (appointment_id, provider_id, assigned_at) VALUES (%s,%s,%s)",
                        (a["id"], other, added_at))
            cur.execute("INSERT INTO appointment_events (appointment_id, actor_id, event_type, metadata, created_at) "
                        "VALUES (%s,%s,'care_team_added',%s,%s)",
                        (a["id"], fd_id, Json({"provider_id": other, "name": user_names[other]}), added_at))
            for author, text, note_at in [
                (a["provider_id"], "Patient presented with mild symptoms. Advised rest and fluids; review in 2 weeks.",
                 a["end"] + timedelta(minutes=5)),
                (other, "Agree with plan. Reviewed prior records; no contraindications noted.",
                 a["end"] + timedelta(minutes=30)),
            ][: 2 if i == 0 else 1]:
                cur.execute("INSERT INTO visit_notes (appointment_id, author_id, content, created_at, updated_at) "
                            "VALUES (%s,%s,%s,%s,%s) RETURNING id", (a["id"], author, text, note_at, note_at))
                note_id = cur.fetchone()["id"]
                cur.execute("INSERT INTO appointment_events (appointment_id, actor_id, event_type, metadata, created_at) "
                            "VALUES (%s,%s,'note_added',%s,%s)", (a["id"], author, Json({"note_id": note_id}), note_at))

    counts = {}
    for a in appts:
        counts[a["status"]] = counts.get(a["status"], 0) + 1
    print(f"Seeded {len(USERS)} users and {len(appts)} appointments: {counts}")
    print(f"\nDemo password for every account: {DEMO_PASSWORD}")
    for email, name, role in USERS:
        print(f"  {role:<10} {email:<24} {name}")


if __name__ == "__main__":
    if "--yes" not in sys.argv:
        answer = input("This DELETES ALL DATA in the target database and reseeds it. Type 'yes' to continue: ")
        if answer.strip().lower() != "yes":
            sys.exit("Aborted.")
    seed()