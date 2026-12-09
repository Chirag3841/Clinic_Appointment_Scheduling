"""Server-side invariant tests (Flask test client + service layer).

    python -m unittest tests.test_invariants -v

They need DATABASE_URL (from .env). To protect your real data they run in a THROWAWAY schema called
`clinic_test`, which is created fresh at the start and dropped at the end: your real tables are never touched.
"""
import os
import unittest
from datetime import date, datetime, time, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import psycopg2  # noqa: E402

import db  # noqa: E402
from services import alerts, appointments as appts, bulk, messages  # noqa: E402
from services.auth import hash_password  # noqa: E402
from werkzeug.exceptions import BadRequest, Forbidden  # noqa: E402

TEST_SCHEMA = "clinic_test"
PASSWORD = "pw-for-tests"
UTC = timezone.utc


def setUpModule():
    os.environ.pop("DB_SCHEMA", None)
    with db.transaction() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE; CREATE SCHEMA {TEST_SCHEMA}")
    os.environ["DB_SCHEMA"] = TEST_SCHEMA
    db.init_schema()


def tearDownModule():
    os.environ.pop("DB_SCHEMA", None)
    with db.transaction() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE")


def fmt_local(dt):
    return dt.astimezone(db.CLINIC_TZ).strftime("%Y-%m-%dT%H:%M")


class BaseCase(unittest.TestCase):
    """Fresh users for every test: 1 front desk, providers A and B, and a logged-out client."""

    def setUp(self):
        from app import app
        app.config["TESTING"] = True
        self.app = app
        with db.transaction() as cur:
            # Demo/test reset only: the append-only guard is switched off for this transaction and back on below.
            cur.execute("ALTER TABLE appointment_events DISABLE TRIGGER appointment_events_no_truncate")
            cur.execute("TRUNCATE alert_dismissals, appointment_events, visit_notes, appointment_care_team, "
                        "appointments, users RESTART IDENTITY CASCADE")
            cur.execute("ALTER TABLE appointment_events ENABLE TRIGGER appointment_events_no_truncate")
            h = hash_password(PASSWORD)
            ids = []
            for email, name, role in [("fd@t.test", "Front Desk", "front_desk"),
                                      ("a@t.test", "Dr A", "provider"), ("b@t.test", "Dr B", "provider")]:
                cur.execute("INSERT INTO users (email, password_hash, name, role) VALUES (%s,%s,%s,%s) RETURNING id",
                            (email, h, name, role))
                ids.append(cur.fetchone()["id"])
        self.fd_id, self.a_id, self.b_id = ids
        self.fd = {"id": self.fd_id, "role": "front_desk"}
        self.pa = {"id": self.a_id, "role": "provider"}
        self.pb = {"id": self.b_id, "role": "provider"}
        # A base time far enough ahead that nothing here is ever "in the past", and always inside clinic
        # hours (11:00 clinic time), so slots created through the service layer pass the opening-hours rule.
        base_day = (datetime.now(db.CLINIC_TZ) + timedelta(days=10)).date()
        self.t0 = datetime.combine(base_day, time(11, 0), tzinfo=db.CLINIC_TZ)

    # ---- helpers
    def client_as(self, email):
        c = self.app.test_client()
        r = c.post("/login", data={"email": email, "password": PASSWORD})
        self.assertEqual(r.status_code, 302, "login failed")
        return c

    def make_appt(self, provider_id, start, minutes=30, status="open", patient="Pat Ient", reason=None):
        end = start + timedelta(minutes=minutes)
        with db.transaction() as cur:
            cur.execute("""INSERT INTO appointments (provider_id, start_time, end_time, status, patient_name,
                           patient_contact, cancellation_reason) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (provider_id, start, end, status, None if status == "open" else patient,
                         None if status == "open" else "555-0100", reason))
            appt_id = cur.fetchone()["id"]
            appts._log_event(cur, appt_id, self.fd_id, "slot_created", {})
        return appt_id

    def status_of(self, appt_id):
        return db.fetch_one("SELECT status FROM appointments WHERE id = %s", (appt_id,))["status"]

    def events_of(self, appt_id):
        return db.fetch_all("SELECT * FROM appointment_events WHERE appointment_id = %s ORDER BY id", (appt_id,))

    def post_status(self, client, appt_id, status, reason=""):
        return client.post(f"/appointments/{appt_id}/status", data={"status": status, "reason": reason})


# --------------------------------------------------------------------- RBAC
class RbacTests(BaseCase):
    def test_provider_cannot_create_slot_for_another_provider(self):
        c = self.client_as("a@t.test")
        r = c.post("/slots", data={"provider_id": self.b_id,
                                   "start_time": fmt_local(self.t0), "duration": "30"})
        self.assertEqual(r.status_code, 403)
        self.assertIn(b"only create slots for themselves", r.data)
        self.assertEqual(db.fetch_one("SELECT COUNT(*) AS n FROM appointments")["n"], 0)

    def test_provider_can_create_own_slot_and_front_desk_any(self):
        pa = self.client_as("a@t.test")
        r = pa.post("/slots", data={"provider_id": self.a_id, "start_time": fmt_local(self.t0),
                                    "duration": "30"})
        self.assertEqual(r.status_code, 302)
        fd = self.client_as("fd@t.test")
        r = fd.post("/slots", data={"provider_id": self.b_id, "start_time": fmt_local(self.t0),
                                    "duration": "30"})
        self.assertEqual(r.status_code, 302)

    def test_provider_cannot_reassign_but_front_desk_can(self):
        appt = self.make_appt(self.a_id, self.t0)
        pa = self.client_as("a@t.test")
        r = pa.post(f"/appointments/{appt}/reassign", data={"provider_id": self.b_id})
        self.assertEqual(r.status_code, 403)
        # the service itself also refuses (defence in depth)
        with self.assertRaises(Forbidden):
            appts.reassign_provider(self.pa, appt, self.b_id)
        fd = self.client_as("fd@t.test")
        r = fd.post(f"/appointments/{appt}/reassign", data={"provider_id": self.b_id})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(db.fetch_one("SELECT provider_id FROM appointments WHERE id=%s", (appt,))["provider_id"], self.b_id)
        self.assertIn("provider_reassigned", [e["event_type"] for e in self.events_of(appt)])

    def test_only_note_author_can_edit(self):
        appt = self.make_appt(self.a_id, self.t0, status="confirmed")
        appts.add_care_team_member(self.fd, appt, self.b_id)
        # front desk cannot add visit notes (providers only)
        self.assertEqual(
            self.client_as("fd@t.test").post(f"/appointments/{appt}/notes", data={"content": "fd note"}).status_code,
            403,
        )
        note_id = appts.add_note(self.pa, appt, "original")
        for who, email in [("front desk", "fd@t.test"), ("care-team provider", "b@t.test")]:
            r = self.client_as(email).post(f"/notes/{note_id}/edit", data={"content": "hacked"})
            self.assertEqual(r.status_code, 403, who)
        self.assertEqual(db.fetch_one("SELECT content FROM visit_notes WHERE id=%s", (note_id,))["content"], "original")
        r = self.client_as("a@t.test").post(f"/notes/{note_id}/edit", data={"content": "updated"})
        self.assertEqual(r.status_code, 302)
        ev = [e for e in self.events_of(appt) if e["event_type"] == "note_edited"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["metadata"]["previous_content"], "original")

    def test_provider_cannot_confirm_or_cancel(self):
        appt = self.make_appt(self.a_id, self.t0, status="requested")
        pa = self.client_as("a@t.test")
        self.assertEqual(self.post_status(pa, appt, "confirmed").status_code, 403)
        self.assertEqual(self.post_status(pa, appt, "cancelled", "nope").status_code, 403)
        self.assertEqual(self.status_of(appt), "requested")

    def test_provider_cannot_see_unrelated_appointment(self):
        appt = self.make_appt(self.b_id, self.t0, status="confirmed")
        self.assertEqual(self.client_as("a@t.test").get(f"/appointments/{appt}").status_code, 403)
        self.assertEqual(self.client_as("fd@t.test").get(f"/appointments/{appt}").status_code, 200)

    def test_provider_cannot_book_and_alerts_are_front_desk_only(self):
        appt = self.make_appt(self.a_id, self.t0)
        pa = self.client_as("a@t.test")
        r = pa.post(f"/appointments/{appt}/book", data={"patient_name": "X", "patient_contact": "1"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(pa.get("/alerts").status_code, 403)

    def test_login_required(self):
        c = self.app.test_client()
        for path in ["/dashboard", "/slots", "/appointments", "/alerts", "/appointments/export?date=2026-01-01"]:
            self.assertEqual(c.get(path).status_code, 302, path)


# ------------------------------------------------------------ state machine
class StateMachineTests(BaseCase):
    def test_illegal_moves_return_400_with_reason(self):
        fd = self.client_as("fd@t.test")
        pa = self.client_as("a@t.test")

        requested = self.make_appt(self.a_id, self.t0, status="requested")
        r = self.post_status(pa, requested, "completed")  # owner is allowed 'completed' but the move is illegal
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"Illegal status change", r.data)
        self.assertIn(b"requested", r.data)

        future = self.make_appt(self.a_id, self.t0 + timedelta(hours=1), status="confirmed")
        r = self.post_status(fd, future, "no_show")
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"before the appointment", r.data)

        in_progress = self.make_appt(self.a_id, self.t0 + timedelta(hours=2), status="checked_in")
        r = self.post_status(fd, in_progress, "cancelled", "changed my mind")
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"Cannot cancel", r.data)

        confirmed = self.make_appt(self.a_id, self.t0 + timedelta(hours=3), status="confirmed")
        r = self.post_status(fd, confirmed, "cancelled", "   ")
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"reason is required", r.data)

        open_slot = self.make_appt(self.a_id, self.t0 + timedelta(hours=4))
        self.assertEqual(self.post_status(fd, open_slot, "checked_in").status_code, 400)
        self.assertEqual(self.post_status(fd, requested, "open").status_code, 400)
        self.assertEqual(self.post_status(fd, requested, "bogus").status_code, 400)

        for appt, expected in [(requested, "requested"), (future, "confirmed"), (in_progress, "checked_in"),
                               (confirmed, "confirmed"), (open_slot, "open")]:
            self.assertEqual(self.status_of(appt), expected)

    def test_failed_transition_writes_no_event(self):
        appt = self.make_appt(self.a_id, self.t0, status="requested")
        before = len(self.events_of(appt))
        # the owner may complete in general, but requested -> completed is illegal
        self.assertEqual(self.post_status(self.client_as("a@t.test"), appt, "completed").status_code, 400)
        self.assertEqual(len(self.events_of(appt)), before)
        # front desk is not allowed to mark completed at all (only the owning provider)
        self.assertEqual(self.post_status(self.client_as("fd@t.test"), appt, "completed").status_code, 403)
        self.assertEqual(len(self.events_of(appt)), before)

    def test_no_show_allowed_after_start_by_owner_and_front_desk(self):
        past = datetime.now(UTC) - timedelta(hours=3)
        a1 = self.make_appt(self.a_id, past, status="confirmed")
        a2 = self.make_appt(self.a_id, past - timedelta(hours=2), status="confirmed")
        self.assertEqual(self.post_status(self.client_as("a@t.test"), a1, "no_show").status_code, 302)
        self.assertEqual(self.post_status(self.client_as("fd@t.test"), a2, "no_show").status_code, 302)
        self.assertEqual(self.status_of(a1), "no_show")

    def test_full_happy_path_logs_every_step(self):
        fd, pa = self.client_as("fd@t.test"), self.client_as("a@t.test")
        appt = self.make_appt(self.a_id, datetime.now(UTC) + timedelta(minutes=2))  # still bookable, and today, so check-in is allowed
        r = fd.post(f"/appointments/{appt}/book", data={"patient_name": "Pat", "patient_contact": "555"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.post_status(fd, appt, "confirmed").status_code, 302)
        self.assertEqual(self.post_status(pa, appt, "checked_in").status_code, 302)
        self.assertEqual(self.post_status(pa, appt, "completed").status_code, 302)
        self.assertEqual(self.status_of(appt), "completed")
        moves = [(e["metadata"]["from"], e["metadata"]["to"]) for e in self.events_of(appt)
                 if e["event_type"] == "status_changed"]
        self.assertEqual(moves, [("open", "requested"), ("requested", "confirmed"),
                                 ("confirmed", "checked_in"), ("checked_in", "completed")])
        # a final status cannot move again
        self.assertEqual(self.post_status(fd, appt, "cancelled", "late").status_code, 400)

    def test_cancel_records_reason_and_event(self):
        appt = self.make_appt(self.a_id, self.t0, status="requested")
        self.assertEqual(self.post_status(self.client_as("fd@t.test"), appt, "cancelled", "Patient travelling").status_code, 302)
        row = db.fetch_one("SELECT status, cancellation_reason FROM appointments WHERE id=%s", (appt,))
        self.assertEqual((row["status"], row["cancellation_reason"]), ("cancelled", "Patient travelling"))
        self.assertEqual(self.events_of(appt)[-1]["metadata"]["reason"], "Patient travelling")

    def test_events_are_immutable_in_the_database(self):
        appt = self.make_appt(self.a_id, self.t0)
        with self.assertRaises(psycopg2.Error):
            db.execute("UPDATE appointment_events SET event_type = 'x' WHERE appointment_id = %s", (appt,))
        with self.assertRaises(psycopg2.Error):
            db.execute("DELETE FROM appointment_events WHERE appointment_id = %s", (appt,))

    def test_edit_only_while_open(self):
        appt = self.make_appt(self.a_id, self.t0)
        pa = self.client_as("a@t.test")
        new = {"start_time": fmt_local(self.t0 + timedelta(hours=1)), "end_time": fmt_local(self.t0 + timedelta(hours=2))}
        self.assertEqual(pa.post(f"/appointments/{appt}/edit", data=new).status_code, 302)
        appts.book_slot(self.fd, appt, "Pat", "555")
        r = pa.post(f"/appointments/{appt}/edit", data=new)
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"Only open slots can be edited", r.data)

    def test_overlap_rejected_but_cancelled_and_archived_do_not_block(self):
        fd = self.client_as("fd@t.test")
        first = self.make_appt(self.a_id, self.t0)
        clash = {"provider_id": self.a_id, "start_time": fmt_local(self.t0 + timedelta(minutes=15)),
                 "duration": "45"}
        r = fd.post("/slots", data=clash)
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"overlaps", r.data)
        appts.transition_status(self.fd, first, "cancelled", "no longer needed")
        self.assertEqual(fd.post("/slots", data=clash).status_code, 302)  # cancelled slot no longer blocks
        # archived slot doesn't block either
        second = self.make_appt(self.a_id, self.t0 + timedelta(hours=5))
        appts.archive_slot(self.fd, second)
        self.make_appt(self.a_id, self.t0 + timedelta(hours=5))
        # restoring it now collides, and says so
        with self.assertRaises(BadRequest):
            appts.restore_slot(self.fd, second)

    def test_archive_and_restore_keep_history(self):
        appt = self.make_appt(self.a_id, self.t0)
        appts.archive_slot(self.pa, appt)
        self.assertIsNotNone(db.fetch_one("SELECT archived_at FROM appointments WHERE id=%s", (appt,))["archived_at"])
        appts.restore_slot(self.pa, appt)
        self.assertEqual([e["event_type"] for e in self.events_of(appt)], ["slot_created", "slot_archived", "slot_restored"])
        live = self.make_appt(self.a_id, self.t0 + timedelta(hours=2), status="confirmed")
        with self.assertRaises(BadRequest):
            appts.archive_slot(self.fd, live)


# ------------------------------------------------------------- care team
class CareTeamTests(BaseCase):
    def test_care_team_member_sees_appointment_and_it_is_logged(self):
        appt = self.make_appt(self.b_id, self.t0, status="confirmed")
        pa = self.client_as("a@t.test")
        self.assertEqual(pa.get(f"/appointments/{appt}").status_code, 403)
        self.assertEqual(appts.search_appointments(self.pa)["total"], 0)
        appts.add_care_team_member(self.fd, appt, self.a_id)
        self.assertEqual(pa.get(f"/appointments/{appt}").status_code, 200)
        self.assertEqual(appts.search_appointments(self.pa)["total"], 1)
        appts.remove_care_team_member(self.pb, appt, self.a_id)  # the owner may remove
        self.assertEqual(appts.search_appointments(self.pa)["total"], 0)
        self.assertEqual([e["event_type"] for e in self.events_of(appt)][-2:], ["care_team_added", "care_team_removed"])

    def test_care_team_rules(self):
        appt = self.make_appt(self.a_id, self.t0)
        with self.assertRaises(BadRequest):
            appts.add_care_team_member(self.fd, appt, self.a_id)  # owner is not "supporting"
        appts.add_care_team_member(self.fd, appt, self.b_id)
        with self.assertRaises(BadRequest):
            appts.add_care_team_member(self.fd, appt, self.b_id)  # duplicate
        with self.assertRaises(Forbidden):
            appts.add_care_team_member(self.pb, appt, self.b_id)  # supporting provider cannot manage the team

    def test_reassign_removes_new_owner_from_care_team(self):
        appt = self.make_appt(self.a_id, self.t0)
        appts.add_care_team_member(self.fd, appt, self.b_id)
        appts.reassign_provider(self.fd, appt, self.b_id)
        n = db.fetch_one("SELECT COUNT(*) AS n FROM appointment_care_team WHERE appointment_id=%s", (appt,))["n"]
        self.assertEqual(n, 0)


# ----------------------------------------------------------------- alerts
class AlertTests(BaseCase):
    def test_24h_dismissal_reappears_inside_final_hour(self):
        start = self.t0
        appt = self.make_appt(self.a_id, start, status="requested")
        ids = lambda now: [r["id"] for r in alerts.get_active_alerts(self.fd, now=now)]

        self.assertEqual(ids(start - timedelta(hours=30)), [])          # outside the 24h window
        self.assertEqual(ids(start - timedelta(hours=5)), [appt])       # inside the window
        self.assertEqual(alerts.dismiss_alert(self.fd, appt, now=start - timedelta(hours=5)), "24h")
        self.assertEqual(ids(start - timedelta(hours=5)), [])           # dismissed: hidden
        self.assertEqual(ids(start - timedelta(hours=2)), [])           # still hidden before the last hour
        self.assertEqual(ids(start - timedelta(minutes=30)), [appt])    # REAPPEARS inside the final hour
        self.assertEqual(alerts.count_active_alerts(self.fd, now=start - timedelta(minutes=30)), 1)
        self.assertEqual(alerts.dismiss_alert(self.fd, appt, now=start - timedelta(minutes=30)), "1h")
        self.assertEqual(ids(start - timedelta(minutes=20)), [])        # dismissed again: stays hidden
        tiers = [r["window_tier"] for r in db.fetch_all("SELECT window_tier FROM alert_dismissals ORDER BY id")]
        self.assertEqual(tiers, ["24h", "1h"])

    def test_confirmed_or_archived_appointments_do_not_alert(self):
        a = self.make_appt(self.a_id, self.t0, status="requested")
        b = self.make_appt(self.a_id, self.t0 + timedelta(hours=1), status="confirmed")
        now = self.t0 - timedelta(hours=3)
        self.assertEqual([r["id"] for r in alerts.get_active_alerts(self.fd, now=now)], [a])
        appts.transition_status(self.fd, a, "confirmed")
        self.assertEqual(alerts.get_active_alerts(self.fd, now=now), [])
        with self.assertRaises(BadRequest):
            alerts.dismiss_alert(self.fd, b, now=now)  # nothing to dismiss
        with self.assertRaises(Forbidden):
            alerts.get_active_alerts(self.pa, now=now)


# ------------------------------------------------------------------- bulk
class BulkTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.day = (datetime.now(db.CLINIC_TZ) + timedelta(days=14)).date()

    def local(self, hh, mm=0):
        return datetime.combine(self.day, time(hh, mm), tzinfo=db.CLINIC_TZ)

    def test_skips_colliding_slots_and_reports_both(self):
        existing = self.make_appt(self.a_id, self.local(10, 30))                # blocks 10:30
        self.make_appt(self.a_id, self.local(11, 0), status="cancelled", reason="x")  # cancelled: no block
        archived = self.make_appt(self.a_id, self.local(11, 30))
        appts.archive_slot(self.fd, archived)                                    # archived: no block
        report = bulk.generate_slots(self.fd, self.a_id, self.day, self.day, {self.day.weekday()},
                                     time(10, 0), time(12, 0), 30)
        created = [r["start"].astimezone(db.CLINIC_TZ).strftime("%H:%M") for r in report["created"]]
        skipped = [(r["start"].astimezone(db.CLINIC_TZ).strftime("%H:%M"), r["reason"]) for r in report["skipped"]]
        self.assertEqual(created, ["10:00", "11:00", "11:30"])
        self.assertEqual(skipped, [("10:30", "overlaps an existing open slot")])
        self.assertIsNotNone(existing)
        # running it again creates nothing new: everything now collides
        again = bulk.generate_slots(self.fd, self.a_id, self.day, self.day, {self.day.weekday()},
                                    time(10, 0), time(12, 0), 30)
        self.assertEqual((len(again["created"]), len(again["skipped"])), (0, 4))

    def test_bulk_rbac_and_validation(self):
        args = (self.day, self.day, {self.day.weekday()}, time(10, 0), time(11, 0), 30)
        with self.assertRaises(Forbidden):
            bulk.generate_slots(self.pa, self.b_id, *args)
        self.assertEqual(len(bulk.generate_slots(self.pa, self.a_id, *args)["created"]), 2)
        with self.assertRaises(BadRequest):
            bulk.generate_slots(self.fd, self.a_id, self.day, self.day - timedelta(days=1), {0}, time(10), time(11), 30)
        with self.assertRaises(BadRequest):
            bulk.generate_slots(self.fd, self.a_id, self.day, self.day, set(), time(10), time(11), 30)

    def test_bulk_page_reports_created_and_skipped(self):
        self.make_appt(self.a_id, self.local(10, 0))
        r = self.client_as("fd@t.test").post("/slots/bulk", data={
            "provider_id": self.a_id, "date_from": self.day.isoformat(), "date_to": self.day.isoformat(),
            "weekdays": [str(self.day.weekday())], "start_time": "10:00", "end_time": "11:00", "duration": "30"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Created: 1", r.data)
        self.assertIn(b"Skipped: 1", r.data)
        self.assertIn(b"overlaps an existing open slot", r.data)

    def test_two_month_schedule_exceeding_old_500_cap(self):
        report = bulk.generate_slots(
            self.fd, self.a_id, self.day, self.day + timedelta(days=60),
            {0, 1, 2, 3, 4}, time(10, 0), time(18, 0), 30,
        )
        self.assertGreater(len(report["created"]), 500)
        self.assertEqual(len(report["skipped"]), 0)


# ----------------------------------------------------------- search / csv
class SearchAndCsvTests(BaseCase):
    def test_search_filter_sort_paginate(self):
        for i in range(12):
            self.make_appt(self.a_id, self.t0 + timedelta(hours=i), status="confirmed", patient=f"Alice {i:02d}")
        self.make_appt(self.a_id, self.t0 + timedelta(hours=20), status="requested", patient="Bob 100%")
        self.make_appt(self.b_id, self.t0 + timedelta(hours=1), status="confirmed", patient="Alice Other")

        res = appts.search_appointments(self.fd, q="alice")
        self.assertEqual((res["total"], len(res["rows"]), res["pages"]), (13, 10, 2))
        self.assertEqual(len(appts.search_appointments(self.fd, q="alice", page=2)["rows"]), 3)
        self.assertEqual(appts.search_appointments(self.fd, q="alice", page=99)["page"], 2)  # clamped
        self.assertEqual(appts.search_appointments(self.fd, q="%")["total"], 1)             # only the literal '%'
        self.assertEqual(appts.search_appointments(self.fd, q="A_ice")["total"], 0)         # '_' is not a wildcard
        self.assertEqual(appts.search_appointments(self.fd, status="requested")["total"], 1)
        self.assertEqual(appts.search_appointments(self.fd, provider_id=self.b_id)["total"], 1)
        day = (self.t0).astimezone(db.CLINIC_TZ).date()
        self.assertGreater(appts.search_appointments(self.fd, date_from=day, date_to=day)["total"], 0)
        self.assertEqual(appts.search_appointments(self.fd, date_from=day + timedelta(days=60))["total"], 0)

        by_time = appts.search_appointments(self.fd, sort="start_time", direction="desc")["rows"]
        self.assertTrue(all(by_time[i]["start_time"] >= by_time[i + 1]["start_time"] for i in range(len(by_time) - 1)))
        by_provider = [r["provider_name"] for r in appts.search_appointments(self.fd, sort="provider")["rows"]]
        self.assertEqual(by_provider, sorted(by_provider))
        with self.assertRaises(BadRequest):
            appts.search_appointments(self.fd, sort="patient_name; DROP TABLE users")
        with self.assertRaises(BadRequest):
            appts.search_appointments(self.fd, status="weird")

    def test_provider_search_is_scoped_on_the_server(self):
        self.make_appt(self.a_id, self.t0, patient="Mine", status="confirmed")
        self.make_appt(self.b_id, self.t0, patient="Theirs", status="confirmed")
        c = self.client_as("a@t.test")
        page = c.get("/appointments?q=").data
        self.assertIn(b"Mine", page)
        self.assertNotIn(b"Theirs", page)
        # even asking explicitly for the other provider's rows returns nothing
        self.assertNotIn(b"Theirs", c.get(f"/appointments?provider_id={self.b_id}").data)

    def test_csv_export(self):
        local_day = self.t0.astimezone(db.CLINIC_TZ).date()
        self.make_appt(self.a_id, self.t0, status="confirmed", patient="=HYPERLINK(\"http://evil\")")
        self.make_appt(self.b_id, self.t0, status="confirmed", patient="Plain Name")
        r = self.client_as("fd@t.test").get(f"/appointments/export?date={local_day.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.mimetype == "text/csv")
        text = r.data.decode()
        self.assertIn("patient_name", text.splitlines()[0])
        self.assertIn("Plain Name", text)
        self.assertNotIn(",=HYPERLINK", text)      # formula neutralised
        self.assertIn("'=HYPERLINK", text)
        # a provider's export contains only their own rows
        mine = self.client_as("a@t.test").get(f"/appointments/export?date={local_day.isoformat()}").data.decode()
        self.assertNotIn("Plain Name", mine)
        self.assertEqual(self.client_as("fd@t.test").get("/appointments/export?date=nonsense").status_code, 400)


# ----------------------------------------------------------------- messages
class MessageTests(BaseCase):
    def test_provider_cannot_link_or_see_an_appointment_they_cannot_access(self):
        secret = self.make_appt(self.b_id, self.t0, status="confirmed", patient="Secret Patient")
        a = self.client_as("a@t.test")
        # the compose picker never offers it ...
        self.assertNotIn(b"Secret Patient", a.get("/messages").data)
        self.assertEqual([r["id"] for r in messages.list_recent_appointments(self.pa)], [])
        # ... and a crafted request that links it anyway is refused
        r = a.post("/messages/send", data={"recipient_id": self.fd_id, "subject": "hi", "body": "x",
                                           "appointment_id": secret})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(db.fetch_one("SELECT COUNT(*) AS n FROM staff_messages")["n"], 0)
        # a non-existent id gets the SAME answer, so ids cannot be probed
        r = a.post("/messages/send", data={"recipient_id": self.fd_id, "subject": "hi", "body": "x",
                                           "appointment_id": 99999})
        self.assertEqual(r.status_code, 403)

    def test_recipient_without_access_never_sees_patient_name(self):
        shared = self.make_appt(self.a_id, self.t0, status="confirmed", patient="Shared Patient")
        # Dr A may link their own appointment, and tell Dr B about it
        self.assertEqual(self.client_as("a@t.test").post("/messages/send", data={
            "recipient_id": self.b_id, "subject": "handoff", "body": "please look", "appointment_id": shared}).status_code, 302)
        inbox = self.client_as("b@t.test").get("/messages").data
        self.assertIn(b"handoff", inbox)                 # the message itself arrives
        self.assertNotIn(b"Shared Patient", inbox)       # but B has no access to the patient
        self.assertNotIn(f"/appointments/{shared}".encode(), inbox)
        # once B is on the care team, the link and the name appear
        appts.add_care_team_member(self.fd, shared, self.b_id)
        inbox = self.client_as("b@t.test").get("/messages").data
        self.assertIn(b"Shared Patient", inbox)
        self.assertIn(f"/appointments/{shared}".encode(), inbox)

    def test_front_desk_can_link_any_appointment(self):
        appt = self.make_appt(self.b_id, self.t0, status="confirmed", patient="Any Patient")
        r = self.client_as("fd@t.test").post("/messages/send", data={
            "recipient_id": self.a_id, "subject": "s", "body": "b", "appointment_id": appt})
        self.assertEqual(r.status_code, 302)

    def test_validation_and_read_receipts(self):
        a = self.client_as("a@t.test")
        base = {"recipient_id": self.fd_id, "subject": "s", "body": "b"}
        self.assertEqual(a.post("/messages/send", data={**base, "recipient_id": self.a_id}).status_code, 400)  # self
        self.assertEqual(a.post("/messages/send", data={**base, "subject": "  "}).status_code, 400)
        self.assertEqual(a.post("/messages/send", data={**base, "body": ""}).status_code, 400)
        self.assertEqual(a.post("/messages/send", data={**base, "recipient_id": 99999}).status_code, 404)
        self.assertEqual(a.post("/messages/send", data=base).status_code, 302)
        msg_id = db.fetch_one("SELECT id FROM staff_messages")["id"]
        self.assertEqual(messages.count_unread(self.fd_id), 1)
        # only the recipient may mark it read
        self.assertEqual(a.post(f"/messages/{msg_id}/read").status_code, 403)
        self.assertEqual(self.client_as("b@t.test").post(f"/messages/{msg_id}/read").status_code, 403)
        self.assertEqual(self.client_as("fd@t.test").post(f"/messages/{msg_id}/read").status_code, 302)
        self.assertEqual(messages.count_unread(self.fd_id), 0)

    def test_inline_reply_flow(self):
        appt = self.make_appt(self.a_id, self.t0, status="confirmed", patient="Reply Patient")
        a, fd = self.client_as("a@t.test"), self.client_as("fd@t.test")
        a.post("/messages/send", data={"recipient_id": self.fd_id, "subject": "Room change", "body": "Move my 3pm",
                                       "appointment_id": appt})
        msg = db.fetch_one("SELECT id FROM staff_messages")["id"]
        page = fd.get("/messages").data.decode()
        # the inbox renders an inline reply form wired to the original sender, subject and appointment
        self.assertIn(f'id="reply-{msg}"', page)
        self.assertIn(f'name="recipient_id" value="{self.a_id}"', page)
        self.assertIn('name="subject" value="Re: Room change"', page)
        self.assertIn(f'name="appointment_id" value="{appt}"', page)
        self.assertEqual(messages.count_unread(self.fd_id), 1)
        # submitting it delivers the reply to the original sender and marks the original as read
        r = fd.post("/messages/send", data={"recipient_id": self.a_id, "subject": "Re: Room change", "reply_to": msg,
                                            "appointment_id": appt, "body": "Done, moved to 4pm."})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(messages.count_unread(self.fd_id), 0)
        reply = db.fetch_one("SELECT * FROM staff_messages WHERE sender_id = %s", (self.fd_id,))
        self.assertEqual((reply["recipient_id"], reply["subject"], reply["appointment_id"]), (self.a_id, "Re: Room change", appt))
        self.assertIn(b"Done, moved to 4pm.", a.get("/messages").data)
        # replying to a reply does not stack "Re: Re:"
        page = a.get("/messages").data.decode()
        self.assertIn('name="subject" value="Re: Room change"', page)
        self.assertNotIn("Re: Re:", page)

    def test_reply_to_cannot_touch_someone_elses_message(self):
        a = self.client_as("a@t.test")
        a.post("/messages/send", data={"recipient_id": self.fd_id, "subject": "private", "body": "x"})
        msg = db.fetch_one("SELECT id FROM staff_messages")["id"]
        # Dr B forges reply_to pointing at a message addressed to front desk: the reply still sends,
        # but the original is NOT marked read for its real recipient
        r = self.client_as("b@t.test").post("/messages/send", data={
            "recipient_id": self.a_id, "subject": "Re: private", "body": "hi", "reply_to": msg})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(messages.count_unread(self.fd_id), 1)

    def test_messages_require_login(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/messages").status_code, 302)
        self.assertEqual(c.post("/messages/send", data={}).status_code, 302)


# --------------------------------------------------------------- pages
class PageSmokeTests(BaseCase):
    def test_every_page_renders_for_each_role(self):
        appt = self.make_appt(self.a_id, self.t0, status="requested")
        appts.add_note(self.pa, appt, "hello")
        for email, paths in [
            ("fd@t.test", ["/", "/dashboard", "/slots", "/slots?archived=1", "/slots/bulk", "/appointments",
                           f"/appointments/{appt}", "/alerts", "/messages"]),
            ("a@t.test", ["/dashboard", "/slots", "/slots/bulk", "/appointments", f"/appointments/{appt}", "/messages"]),
        ]:
            c = self.client_as(email)
            for p in paths:
                r = c.get(p, follow_redirects=True)
                self.assertEqual(r.status_code, 200, f"{email} {p}")
        self.assertEqual(self.client_as("fd@t.test").get("/appointments/99999").status_code, 404)

    def test_dashboard_numbers_and_chart_data(self):
        # A fixed clock (Wednesday 10 Mar 2027, noon clinic time) so the result never depends on the weekday
        # the tests happen to run on. get_dashboard() takes `now` for exactly this reason.
        now = datetime(2027, 3, 10, 12, 0, tzinfo=db.CLINIC_TZ)
        self.make_appt(self.a_id, now - timedelta(days=1, hours=2), status="no_show")      # Tue 10:00, same week
        self.make_appt(self.a_id, now - timedelta(days=2, hours=2), status="completed")    # Mon 10:00, same week
        self.make_appt(self.a_id, now + timedelta(days=1), status="confirmed")             # Thu: upcoming
        self.make_appt(self.b_id, now - timedelta(minutes=30), status="checked_in")   # today: counts
        self.make_appt(self.b_id, now - timedelta(days=3), status="checked_in")       # stale, earlier day: must NOT count
        from services import dashboard
        d = dashboard.get_dashboard(self.fd, now=now)
        self.assertEqual(d["kpi"]["upcoming_confirmed"], 1)
        self.assertEqual(d["kpi"]["checked_in_now"], 1)
        self.assertEqual(len(d["chart"]["labels"]), 8)
        self.assertEqual(sum(d["chart"]["totals"]), 2)
        self.assertEqual(sum(d["chart"]["no_shows"]), 1)
        self.assertEqual(d["chart"]["rates"][-1], 50.0)        # this week: 1 no-show of 2 finished
        self.assertEqual(d["chart"]["rates"][:-1], [None] * 7)  # earlier weeks had nothing finished
        self.assertEqual({r["status"]: r["count"] for r in d["by_status"]}["confirmed"], 1)
        mine = dashboard.get_dashboard(self.pb, now=now)
        self.assertEqual(mine["kpi"]["checked_in_now"], 1)
        self.assertEqual(mine["kpi"]["upcoming_confirmed"], 0)
        self.assertEqual([r["name"] for r in mine["by_provider"]], ["Dr B"])


class ReviewFixTests(BaseCase):
    """Regression tests for the issues found in the external review."""

    def test_check_in_only_on_the_day_of_the_appointment(self):
        now = datetime.now(UTC)
        future = self.make_appt(self.a_id, now + timedelta(days=3), status="confirmed")
        with self.assertRaises(BadRequest) as ctx:
            appts.transition_status(self.fd, future, "checked_in", now=now)
        self.assertIn("day of the appointment", str(ctx.exception))
        appts.transition_status(self.fd, future, "checked_in", now=now + timedelta(days=3))  # on the day: fine
        self.assertEqual(self.status_of(future), "checked_in")

    def test_single_slot_in_the_past_is_rejected(self):
        past = datetime.now(UTC) - timedelta(days=1)
        with self.assertRaises(BadRequest):
            appts.create_slot(self.fd, self.a_id, past, past + timedelta(minutes=30))

    def test_overdue_requested_appointment_stays_in_alerts(self):
        start = datetime.now(UTC) - timedelta(minutes=20)
        appt = self.make_appt(self.a_id, start, status="requested")
        self.assertIn(appt, [r["id"] for r in alerts.get_active_alerts(self.fd)])
        self.assertNotIn(appt, [r["id"] for r in alerts.get_active_alerts(
            self.fd, now=start + timedelta(hours=13))])  # stops after 12h

    def test_status_sort_follows_lifecycle_order(self):
        base = datetime.now(UTC) + timedelta(days=5)
        for i, st in enumerate(["completed", "requested", "confirmed", "cancelled"]):
            self.make_appt(self.a_id, base + timedelta(hours=i), status=st,
                           reason="test" if st == "cancelled" else None)
        res = appts.search_appointments(self.fd, sort="status", per_page=50)
        self.assertEqual([r["status"] for r in res["rows"]], ["requested", "confirmed", "completed", "cancelled"])

    def test_truncate_of_timeline_is_blocked(self):
        with self.assertRaises(Exception) as ctx:
            db.execute("TRUNCATE appointment_events")
        self.assertIn("append-only", str(ctx.exception))

    def test_bulk_distinguishes_booked_from_open_collision(self):
        day = (datetime.now(db.CLINIC_TZ) + timedelta(days=20)).date()
        booked_start = datetime.combine(day, time(10, 0), tzinfo=db.CLINIC_TZ)
        self.make_appt(self.a_id, booked_start, status="confirmed")
        rep = bulk.generate_slots(self.fd, self.a_id, day, day, {day.weekday()}, time(10, 0), time(11, 0), 30)
        self.assertEqual([x["reason"] for x in rep["skipped"]], ["overlaps a booked appointment"])

    def test_check_in_button_disabled_unless_today(self):
        future = self.make_appt(self.a_id, datetime.now(UTC) + timedelta(days=3), status="confirmed")
        today = self.make_appt(self.a_id, datetime.now(UTC), status="confirmed")
        fd = self.client_as("fd@t.test")
        self.assertIn(b"only available on the day of the appointment", fd.get(f"/appointments/{future}").data)
        self.assertNotIn(b"only available on the day of the appointment", fd.get(f"/appointments/{today}").data)


class ClinicHoursTests(BaseCase):
    """The clinic is open 10:00-20:00, all 7 days: nothing may be scheduled outside those hours."""

    def setUp(self):
        super().setUp()
        self.day = (datetime.now(db.CLINIC_TZ) + timedelta(days=14)).date()   # may be a Saturday or Sunday: fine

    def at(self, hh, mm=0):
        return datetime.combine(self.day, time(hh, mm), tzinfo=db.CLINIC_TZ)

    def test_slot_before_opening_or_after_closing_is_rejected(self):
        for start, minutes in [(self.at(7, 24), 30), (self.at(9, 45), 30), (self.at(19, 45), 30), (self.at(21, 0), 30)]:
            with self.assertRaises(BadRequest, msg=str(start)) as ctx:
                appts.create_slot(self.fd, self.a_id, start, start + timedelta(minutes=minutes))
            self.assertIn("clinic is open", ctx.exception.description)
        self.assertEqual(db.fetch_one("SELECT COUNT(*) AS n FROM appointments")["n"], 0)

    def test_slot_spanning_midnight_is_rejected(self):
        with self.assertRaises(BadRequest):
            appts.create_slot(self.fd, self.a_id, self.at(19, 0), self.at(19, 0) + timedelta(hours=15))

    def test_first_and_last_slot_of_the_day_are_allowed(self):
        appts.create_slot(self.fd, self.a_id, self.at(10, 0), self.at(10, 30))
        appts.create_slot(self.fd, self.a_id, self.at(19, 30), self.at(20, 0))   # ends exactly at closing

    def test_weekend_slots_are_allowed(self):
        saturday = self.day + timedelta(days=(5 - self.day.weekday()) % 7)
        start = datetime.combine(saturday, time(12, 0), tzinfo=db.CLINIC_TZ)
        appts.create_slot(self.fd, self.a_id, start, start + timedelta(minutes=30))
        sunday = saturday + timedelta(days=1)
        start = datetime.combine(sunday, time(12, 0), tzinfo=db.CLINIC_TZ)
        appts.create_slot(self.fd, self.a_id, start, start + timedelta(minutes=30))

    def test_the_form_route_shows_the_reason(self):
        r = self.client_as("fd@t.test").post("/slots", data={
            "provider_id": self.a_id, "start_time": fmt_local(self.at(7, 24)), "duration": "30"})
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"The clinic is open", r.data)

    def test_editing_a_slot_to_outside_hours_is_rejected(self):
        appt = self.make_appt(self.a_id, self.at(11, 0))
        with self.assertRaises(BadRequest):
            appts.edit_slot(self.fd, appt, self.at(6, 0), self.at(6, 30))
        appts.edit_slot(self.fd, appt, self.at(12, 0), self.at(12, 30))   # inside hours still works

    def test_bulk_outside_hours_is_rejected_and_a_full_day_fits(self):
        with self.assertRaises(BadRequest):
            bulk.generate_slots(self.fd, self.a_id, self.day, self.day, {self.day.weekday()}, time(9, 0), time(12, 0), 30)
        with self.assertRaises(BadRequest):
            bulk.generate_slots(self.fd, self.a_id, self.day, self.day, {self.day.weekday()}, time(18, 0), time(21, 0), 30)
        rep = bulk.generate_slots(self.fd, self.a_id, self.day, self.day, {self.day.weekday()}, time(10, 0), time(20, 0), 30)
        self.assertEqual(len(rep["created"]), 20)

    def test_bulk_all_seven_days(self):
        rep = bulk.generate_slots(self.fd, self.a_id, self.day, self.day + timedelta(days=6), set(range(7)),
                                  time(10, 0), time(11, 0), 30)
        self.assertEqual(len(rep["created"]), 14)   # 2 slots on each of 7 days


class RegressionTests(BaseCase):
    def test_pool_follows_db_schema_changes(self):
        """A warm pooled connection must follow DB_SCHEMA. If it kept an old search_path, these tests
        would silently run (and TRUNCATE) the real tables instead of the throwaway schema."""
        self.assertEqual(db.fetch_one("SELECT current_schema() AS s")["s"], TEST_SCHEMA)
        os.environ.pop("DB_SCHEMA")
        try:
            self.assertEqual(db.fetch_one("SELECT current_schema() AS s")["s"], "public")
        finally:
            os.environ["DB_SCHEMA"] = TEST_SCHEMA
        self.assertEqual(db.fetch_one("SELECT current_schema() AS s")["s"], TEST_SCHEMA)

    def test_empty_page_parameter_means_first_page(self):
        """A cleared filter form submits page= (empty); that must show page 1, not a 400 error."""
        fd = self.client_as("fd@t.test")
        self.assertEqual(fd.get("/appointments?page=").status_code, 200)
        self.assertEqual(fd.get("/appointments?page=abc").status_code, 400)


if __name__ == "__main__":
    unittest.main()