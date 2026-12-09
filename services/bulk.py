"""Recurring slot generator and single-day CSV export."""
import csv
import io
from datetime import datetime, timedelta, timezone

import psycopg2.errors
from psycopg2.extras import Json, execute_values
from werkzeug.exceptions import BadRequest, Forbidden

import db
from services.appointments import (CLINIC_CLOSE, CLINIC_OPEN, day_bounds, hours_text, is_front_desk,
                                   visibility_clause)

MAX_DAYS = 92
MAX_SLOTS = 2000


def generate_slots(actor, provider_id, date_from, date_to, weekdays, start_time, end_time,
                   duration_minutes, now=None):
    """Create back-to-back slots of `duration_minutes` between start_time and end_time on the chosen
    weekdays (0=Mon .. 6=Sun) from date_from to date_to inclusive (clinic-local dates / times).

    A candidate that would overlap an existing non-cancelled, non-archived slot of that provider
    (A_start < B_end AND A_end > B_start) or is already in the past is SKIPPED, not an error.
    Returns {"created": [...], "skipped": [...]} so the UI can show exactly what happened."""
    if not is_front_desk(actor) and provider_id != actor["id"]:
        raise Forbidden("Providers can only generate slots for themselves.")
    now = now or datetime.now(timezone.utc)
    if date_to < date_from:
        raise BadRequest("The end date must not be before the start date.")
    if (date_to - date_from).days + 1 > MAX_DAYS:
        raise BadRequest(f"Please generate at most {MAX_DAYS} days at a time.")
    if not weekdays:
        raise BadRequest("Choose at least one weekday.")
    if not 5 <= duration_minutes <= 240:
        raise BadRequest("Slot duration must be between 5 and 240 minutes.")
    if end_time <= start_time:
        raise BadRequest("The daily end time must be after the daily start time.")
    if start_time < CLINIC_OPEN or end_time > CLINIC_CLOSE:
        raise BadRequest(f"The clinic is open {hours_text()}. Choose daily start and end times inside those hours.")

    step = timedelta(minutes=duration_minutes)
    candidates = []
    day = date_from
    while day <= date_to:
        if day.weekday() in weekdays:
            slot_start = datetime.combine(day, start_time, tzinfo=db.CLINIC_TZ)
            window_end = datetime.combine(day, end_time, tzinfo=db.CLINIC_TZ)
            while slot_start + step <= window_end:
                candidates.append((slot_start, slot_start + step))
                slot_start += step
        day += timedelta(days=1)
    if not candidates:
        raise BadRequest("No slot fits between those times with that duration.")
    if len(candidates) > MAX_SLOTS:
        raise BadRequest(f"That would create {len(candidates)} slots; the limit is {MAX_SLOTS} at a time.")

    created, skipped = [], []
    try:
        with db.transaction() as cur:
            cur.execute("SELECT id FROM users WHERE id = %s AND role = 'provider'", (provider_id,))
            if cur.fetchone() is None:
                raise BadRequest("The selected provider does not exist.")
            cur.execute("""SELECT start_time, end_time, status FROM appointments
                            WHERE provider_id = %s AND archived_at IS NULL AND status <> 'cancelled'
                              AND start_time < %s AND end_time > %s""",
                        (provider_id, candidates[-1][1], candidates[0][0]))
            existing = [(r["start_time"], r["end_time"], r["status"]) for r in cur.fetchall()]

            to_insert = []
            for a_start, a_end in candidates:
                if a_end <= now:
                    skipped.append({"start": a_start, "end": a_end, "reason": "already in the past"})
                elif clash := next(((s, e, st) for s, e, st in existing if a_start < e and a_end > s), None):
                    reason = ("overlaps a booked appointment" if clash[2] != "open"
                              else "overlaps an existing open slot")
                    skipped.append({"start": a_start, "end": a_end, "reason": reason})
                else:
                    to_insert.append((provider_id, a_start, a_end))
                    existing.append((a_start, a_end, "open"))

            if to_insert:
                inserted = execute_values(
                    cur,
                    "INSERT INTO appointments (provider_id, start_time, end_time) VALUES %s "
                    "RETURNING id, start_time, end_time",
                    to_insert,
                    fetch=True,
                )
                event_rows = [
                    (
                        r["id"],
                        actor["id"],
                        "slot_created",
                        Json({
                            "provider_id": provider_id,
                            "start_time": r["start_time"].isoformat(),
                            "end_time": r["end_time"].isoformat(),
                            "via": "bulk",
                        }),
                    )
                    for r in inserted
                ]
                execute_values(
                    cur,
                    "INSERT INTO appointment_events (appointment_id, actor_id, event_type, metadata) VALUES %s",
                    event_rows,
                )
                created = [{"id": r["id"], "start": r["start_time"], "end": r["end_time"]} for r in inserted]
    except psycopg2.errors.ExclusionViolation:
        raise BadRequest("Someone created an overlapping slot while this was running. Nothing was saved; please try again.")
    return {"created": created, "skipped": skipped}


def _csv_safe(value):
    """Stop spreadsheet formula injection: a cell starting with = + - @ would be run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_day_csv(actor, day):
    """CSV of one clinic-local day's non-archived schedule, limited to what `actor` may see."""
    start, end = day_bounds(day)
    rows = db.fetch_all(
        f"""SELECT a.id, a.start_time, a.end_time, u.name AS provider, a.status, a.patient_name,
                   a.patient_contact, a.cancellation_reason
              FROM appointments a JOIN users u ON u.id = a.provider_id
             WHERE a.start_time >= %(start)s AND a.start_time < %(end)s
               AND a.archived_at IS NULL AND {visibility_clause(actor)}
             ORDER BY a.start_time, u.name, a.id""",
        {"start": start, "end": end, "scope_uid": actor["id"]})
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "date", "start", "end", "provider", "status",
                     "patient_name", "patient_contact", "cancellation_reason"])
    for r in rows:
        s, e = r["start_time"].astimezone(db.CLINIC_TZ), r["end_time"].astimezone(db.CLINIC_TZ)
        writer.writerow([r["id"], s.strftime("%Y-%m-%d"), s.strftime("%H:%M"), e.strftime("%H:%M"),
                         _csv_safe(r["provider"]), r["status"], _csv_safe(r["patient_name"]),
                         _csv_safe(r["patient_contact"]), _csv_safe(r["cancellation_reason"])])
    return out.getvalue()