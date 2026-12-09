"""Slots, status state machine, care team, visit notes and search.

Every rule (RBAC, legal status moves, overlaps, search/sort/pagination) is enforced HERE, on the server.
Functions raise werkzeug HTTP errors (BadRequest 400, Forbidden 403, NotFound 404) whose message explains
why; app.py renders them. Each state change writes its appointment_events row in the SAME transaction,
so the timeline can never disagree with the data.

`actor` is the logged-in user dict: {"id": ..., "role": "front_desk" | "provider", ...}.
"""
import os
from datetime import date, datetime, time, timedelta, timezone

import psycopg2.errors
from psycopg2.extras import Json
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import db

STATUSES = ["open", "requested", "confirmed", "checked_in", "completed", "no_show", "cancelled"]
OVERLAP_MESSAGE = "This time overlaps another active slot for the same provider."

FRONT_DESK, OWNER = "front_desk", "owner"


def _clock(value, default):
    """Parse 'HH:MM' from an environment variable (falls back to `default` when unset)."""
    hh, mm = (value or default).strip().split(":")
    return time(int(hh), int(mm))


# Opening hours: every slot must start and end inside them (the clinic is open all 7 days).
# Override with CLINIC_OPEN / CLINIC_CLOSE in .env, e.g. 09:00 and 17:00.
CLINIC_OPEN = _clock(os.getenv("CLINIC_OPEN"), "10:00")
CLINIC_CLOSE = _clock(os.getenv("CLINIC_CLOSE"), "20:00")


def hours_text():
    return f"{CLINIC_OPEN.strftime('%I:%M %p')} to {CLINIC_CLOSE.strftime('%I:%M %p')}"


def check_clinic_hours(start, end):
    """A slot must fall on ONE clinic-local day, starting at/after opening and ending at/before closing."""
    s, e = start.astimezone(db.CLINIC_TZ), end.astimezone(db.CLINIC_TZ)
    if s.date() != e.date() or s.time() < CLINIC_OPEN or e.time() > CLINIC_CLOSE:
        raise BadRequest(f"The clinic is open {hours_text()}. Choose a slot that starts and ends inside those hours.")

# Legal forward moves (cancel is handled separately). open -> requested happens only via book_slot().
TRANSITIONS = {
    "requested": {"confirmed"},
    "confirmed": {"checked_in", "no_show"},
    "checked_in": {"completed"},
}
# Who may move an appointment INTO a status. OWNER = the appointment's own provider.
WHO_CAN_MOVE_TO = {
    "confirmed": {FRONT_DESK},
    "checked_in": {FRONT_DESK, OWNER},
    "completed": {OWNER},
    "no_show": {FRONT_DESK, OWNER},
    "cancelled": {FRONT_DESK},
}
WHO_MESSAGE = {
    "confirmed": "Only front-desk staff can confirm appointments.",
    "checked_in": "Only front-desk staff or the appointment's own provider can check a patient in.",
    "completed": "Only the appointment's own provider can mark it completed.",
    "no_show": "Only front-desk staff or the appointment's own provider can mark a no-show.",
    "cancelled": "Only front-desk staff can cancel appointments.",
}
CANCELLABLE = ("open", "requested", "confirmed")
ARCHIVABLE = ("open", "cancelled", "completed", "no_show")
REASSIGNABLE = ("open", "requested", "confirmed")


# ------------------------------------------------------------------ helpers
def is_front_desk(actor):
    return actor["role"] == "front_desk"


def visibility_clause(actor, alias="a"):
    """SQL fragment limiting which appointments `actor` may see. Callers pass {"scope_uid": actor["id"]}.

    Front desk sees everything; a provider sees appointments they own OR are on the care team of
    (this is the unified provider schedule)."""
    if is_front_desk(actor):
        return "TRUE"
    return (f"({alias}.provider_id = %(scope_uid)s OR EXISTS (SELECT 1 FROM appointment_care_team ct "
            f"WHERE ct.appointment_id = {alias}.id AND ct.provider_id = %(scope_uid)s))")


def parse_local_datetime(value, field="Time"):
    """Parse '2026-12-10T09:30' (an HTML datetime-local value) as clinic-local time."""
    try:
        dt = datetime.fromisoformat((value or "").strip())
    except ValueError:
        raise BadRequest(f"{field} is missing or is not a valid date and time.")
    return dt.replace(tzinfo=db.CLINIC_TZ) if dt.tzinfo is None else dt


def parse_date(value, field="Date"):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        raise BadRequest(f"{field} must be a date like 2026-12-31.")


def day_bounds(day):
    """[start, end) of a clinic-local calendar day as aware datetimes."""
    start = datetime(day.year, day.month, day.day, tzinfo=db.CLINIC_TZ)
    return start, start + timedelta(days=1)


def _check_range(start, end):
    if end <= start:
        raise BadRequest("The end time must be after the start time.")


def _log_event(cur, appt_id, actor_id, event_type, metadata=None):
    cur.execute(
        "INSERT INTO appointment_events (appointment_id, actor_id, event_type, metadata) VALUES (%s,%s,%s,%s)",
        (appt_id, actor_id, event_type, Json(metadata or {})))


def _get_locked(cur, appt_id):
    cur.execute("SELECT * FROM appointments WHERE id = %s FOR UPDATE", (appt_id,))
    appt = cur.fetchone()
    if appt is None:
        raise NotFound("Appointment not found.")
    return appt


def _on_care_team(cur, provider_id, appt_id):
    cur.execute("SELECT 1 FROM appointment_care_team WHERE appointment_id = %s AND provider_id = %s",
                (appt_id, provider_id))
    return cur.fetchone() is not None


def _roles_of(actor, appt):
    roles = set()
    if is_front_desk(actor):
        roles.add(FRONT_DESK)
    if actor["role"] == "provider" and appt["provider_id"] == actor["id"]:
        roles.add(OWNER)
    return roles


def _require_view(cur, actor, appt):
    if is_front_desk(actor) or appt["provider_id"] == actor["id"] or _on_care_team(cur, actor["id"], appt["id"]):
        return
    raise Forbidden("You do not have access to this appointment.")


def _require_manage(actor, appt):
    if not _roles_of(actor, appt):
        raise Forbidden("Only front-desk staff or the appointment's own provider can do this.")


def _require_provider(cur, provider_id):
    cur.execute("SELECT 1 FROM users WHERE id = %s AND role = 'provider'", (provider_id,))
    if cur.fetchone() is None:
        raise BadRequest("The selected provider does not exist.")


def _user_name(cur, user_id):
    cur.execute("SELECT name FROM users WHERE id = %s", (user_id,))
    row = cur.fetchone()
    return row["name"] if row else None


# -------------------------------------------------------------------- slots
def create_slot(actor, provider_id, start, end, now=None):
    """Providers may only create slots for themselves; front desk may create for any provider."""
    if not is_front_desk(actor) and provider_id != actor["id"]:
        raise Forbidden("Providers can only create slots for themselves.")
    _check_range(start, end)
    if end <= (now or datetime.now(timezone.utc)):
        raise BadRequest("That time is already in the past. Choose a future start time.")
    check_clinic_hours(start, end)
    try:
        with db.transaction() as cur:
            _require_provider(cur, provider_id)
            cur.execute("INSERT INTO appointments (provider_id, start_time, end_time) VALUES (%s,%s,%s) RETURNING id",
                        (provider_id, start, end))
            appt_id = cur.fetchone()["id"]
            _log_event(cur, appt_id, actor["id"], "slot_created", {
                "provider_id": provider_id, "start_time": start.isoformat(), "end_time": end.isoformat()})
    except psycopg2.errors.ExclusionViolation:
        raise BadRequest(OVERLAP_MESSAGE)
    return appt_id


def edit_slot(actor, appt_id, start, end):
    """Change the time of a slot. Only allowed while it is still 'open'."""
    _check_range(start, end)
    check_clinic_hours(start, end)
    try:
        with db.transaction() as cur:
            appt = _get_locked(cur, appt_id)
            _require_manage(actor, appt)
            if appt["archived_at"] is not None:
                raise BadRequest("This slot is archived. Restore it before editing.")
            if appt["status"] != "open":
                raise BadRequest(f"Only open slots can be edited; this one is '{appt['status']}'.")
            cur.execute("UPDATE appointments SET start_time = %s, end_time = %s WHERE id = %s", (start, end, appt_id))
            _log_event(cur, appt_id, actor["id"], "slot_edited", {
                "from": {"start_time": appt["start_time"].isoformat(), "end_time": appt["end_time"].isoformat()},
                "to": {"start_time": start.isoformat(), "end_time": end.isoformat()}})
    except psycopg2.errors.ExclusionViolation:
        raise BadRequest(OVERLAP_MESSAGE)


def book_slot(actor, appt_id, patient_name, patient_contact, now=None):
    """open -> requested on the SAME record, with patient details. Front desk only."""
    if not is_front_desk(actor):
        raise Forbidden("Only front-desk staff can book appointments.")
    now = now or datetime.now(timezone.utc)
    name, contact = (patient_name or "").strip(), (patient_contact or "").strip()
    if not name:
        raise BadRequest("Patient name is required to book a slot.")
    if not contact:
        raise BadRequest("Patient contact is required to book a slot.")
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        if appt["archived_at"] is not None:
            raise BadRequest("This slot is archived and cannot be booked.")
        if appt["status"] != "open":
            raise BadRequest(f"Only open slots can be booked; this one is '{appt['status']}'.")
        if appt["start_time"] <= now:
            raise BadRequest("This slot has already started and can no longer be booked.")
        cur.execute("UPDATE appointments SET status = 'requested', patient_name = %s, patient_contact = %s WHERE id = %s",
                    (name, contact, appt_id))
        _log_event(cur, appt_id, actor["id"], "status_changed",
                   {"from": "open", "to": "requested", "patient_name": name})


def archive_slot(actor, appt_id):
    """Hide an appointment from schedules without deleting anything (history stays intact)."""
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        _require_manage(actor, appt)
        if appt["archived_at"] is not None:
            raise BadRequest("This appointment is already archived.")
        if appt["status"] not in ARCHIVABLE:
            raise BadRequest(f"A '{appt['status']}' appointment is still active and cannot be archived. "
                             "Cancel or finish it first.")
        cur.execute("UPDATE appointments SET archived_at = now() WHERE id = %s", (appt_id,))
        _log_event(cur, appt_id, actor["id"], "slot_archived", {"status": appt["status"]})


def restore_slot(actor, appt_id):
    try:
        with db.transaction() as cur:
            appt = _get_locked(cur, appt_id)
            _require_manage(actor, appt)
            if appt["archived_at"] is None:
                raise BadRequest("This appointment is not archived.")
            cur.execute("UPDATE appointments SET archived_at = NULL WHERE id = %s", (appt_id,))
            _log_event(cur, appt_id, actor["id"], "slot_restored", {})
    except psycopg2.errors.ExclusionViolation:
        raise BadRequest("Cannot restore: that time now overlaps another active slot for the same provider.")


def reassign_provider(actor, appt_id, new_provider_id):
    """Front desk only. Providers get 403."""
    if not is_front_desk(actor):
        raise Forbidden("Only front-desk staff can reassign appointments.")
    try:
        with db.transaction() as cur:
            appt = _get_locked(cur, appt_id)
            if appt["archived_at"] is not None:
                raise BadRequest("This appointment is archived. Restore it before reassigning.")
            if appt["status"] not in REASSIGNABLE:
                raise BadRequest(f"A '{appt['status']}' appointment can no longer be reassigned.")
            if new_provider_id == appt["provider_id"]:
                raise BadRequest("That provider already owns this appointment.")
            _require_provider(cur, new_provider_id)
            cur.execute("UPDATE appointments SET provider_id = %s WHERE id = %s", (new_provider_id, appt_id))
            _log_event(cur, appt_id, actor["id"], "provider_reassigned", {
                "from_provider_id": appt["provider_id"], "from_name": _user_name(cur, appt["provider_id"]),
                "to_provider_id": new_provider_id, "to_name": _user_name(cur, new_provider_id)})
            # The new owner cannot also be a supporting provider.
            cur.execute("DELETE FROM appointment_care_team WHERE appointment_id = %s AND provider_id = %s",
                        (appt_id, new_provider_id))
            if cur.rowcount:
                _log_event(cur, appt_id, actor["id"], "care_team_removed", {
                    "provider_id": new_provider_id, "reason": "became the owning provider"})
    except psycopg2.errors.ExclusionViolation:
        raise BadRequest("The new provider already has an overlapping slot at that time.")


# ------------------------------------------------------- status state machine
def transition_status(actor, appt_id, new_status, reason=None, now=None):
    """The ONE place status changes happen (besides book_slot for open -> requested).

    Checks, in order: who may do it (403), then whether the move is legal (400 with an explanation).
    The status update and its appointment_events row commit together or not at all."""
    now = now or datetime.now(timezone.utc)
    if new_status not in STATUSES:
        raise BadRequest(f"Unknown status '{new_status}'.")
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        _require_view(cur, actor, appt)

        if new_status == "open":
            raise BadRequest("An appointment cannot be moved back to 'open'.")
        if new_status == "requested":
            raise BadRequest("Use the booking form to request an appointment (patient details are required).")
        if not (_roles_of(actor, appt) & WHO_CAN_MOVE_TO[new_status]):
            raise Forbidden(WHO_MESSAGE[new_status])
        if appt["archived_at"] is not None:
            raise BadRequest("This appointment is archived. Restore it before changing its status.")

        current = appt["status"]
        if new_status == "cancelled":
            if current not in CANCELLABLE:
                raise BadRequest(f"Cannot cancel an appointment that is '{current}'.")
            reason = (reason or "").strip()
            if not reason:
                raise BadRequest("A cancellation reason is required.")
            cur.execute("UPDATE appointments SET status = 'cancelled', cancellation_reason = %s WHERE id = %s",
                        (reason, appt_id))
            _log_event(cur, appt_id, actor["id"], "status_changed",
                       {"from": current, "to": "cancelled", "reason": reason})
            return

        allowed = TRANSITIONS.get(current, set())
        if new_status not in allowed:
            nxt = ", ".join(f"'{s}'" for s in sorted(allowed)) or "none (this is a final status)"
            raise BadRequest(f"Illegal status change: '{current}' -> '{new_status}'. "
                             f"From '{current}' the allowed next status is: {nxt}.")
        if new_status == "no_show" and now < appt["start_time"]:
            raise BadRequest("Cannot mark a no-show before the appointment's start time.")
        if new_status == "checked_in" and (now.astimezone(db.CLINIC_TZ).date()
                                           != appt["start_time"].astimezone(db.CLINIC_TZ).date()):
            raise BadRequest("Check-in is only allowed on the day of the appointment.")
        cur.execute("UPDATE appointments SET status = %s WHERE id = %s", (new_status, appt_id))
        _log_event(cur, appt_id, actor["id"], "status_changed", {"from": current, "to": new_status})


# ---------------------------------------------------------------- care team
def add_care_team_member(actor, appt_id, provider_id):
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        _require_manage(actor, appt)
        if appt["archived_at"] is not None:
            raise BadRequest("This appointment is archived. Restore it before changing the care team.")
        if provider_id == appt["provider_id"]:
            raise BadRequest("The owning provider is already on this appointment.")
        _require_provider(cur, provider_id)
        cur.execute("INSERT INTO appointment_care_team (appointment_id, provider_id) VALUES (%s,%s) "
                    "ON CONFLICT DO NOTHING", (appt_id, provider_id))
        if cur.rowcount == 0:
            raise BadRequest("That provider is already on the care team.")
        _log_event(cur, appt_id, actor["id"], "care_team_added",
                   {"provider_id": provider_id, "name": _user_name(cur, provider_id)})


def remove_care_team_member(actor, appt_id, provider_id):
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        _require_manage(actor, appt)
        if appt["archived_at"] is not None:
            raise BadRequest("This appointment is archived. Restore it before changing the care team.")
        cur.execute("DELETE FROM appointment_care_team WHERE appointment_id = %s AND provider_id = %s",
                    (appt_id, provider_id))
        if cur.rowcount == 0:
            raise BadRequest("That provider is not on the care team.")
        _log_event(cur, appt_id, actor["id"], "care_team_removed",
                   {"provider_id": provider_id, "name": _user_name(cur, provider_id)})


# -------------------------------------------------------------- visit notes
def add_note(actor, appt_id, content):
    """Only providers who can see the appointment (owner or care team) may add a note."""
    if actor["role"] != "provider":
        raise Forbidden("Only providers can add visit notes.")
    content = (content or "").strip()
    if not content:
        raise BadRequest("A note cannot be empty.")
    with db.transaction() as cur:
        appt = _get_locked(cur, appt_id)
        _require_view(cur, actor, appt)
        cur.execute("INSERT INTO visit_notes (appointment_id, author_id, content) VALUES (%s,%s,%s) RETURNING id",
                    (appt_id, actor["id"], content))
        note_id = cur.fetchone()["id"]
        _log_event(cur, appt_id, actor["id"], "note_added", {"note_id": note_id})
    return note_id


def edit_note(actor, note_id, content):
    """Only the note's author may edit it: 403 for everyone else, front desk included.
    The previous text is preserved inside the (immutable) event, so nothing is ever lost."""
    with db.transaction() as cur:
        cur.execute("SELECT * FROM visit_notes WHERE id = %s FOR UPDATE", (note_id,))
        note = cur.fetchone()
        if note is None:
            raise NotFound("Note not found.")
        if note["author_id"] != actor["id"]:
            raise Forbidden("Only the author of a note can edit it.")
        content = (content or "").strip()
        if not content:
            raise BadRequest("A note cannot be empty.")
        cur.execute("UPDATE visit_notes SET content = %s, updated_at = now() WHERE id = %s", (content, note_id))
        _log_event(cur, note["appointment_id"], actor["id"], "note_edited",
                   {"note_id": note_id, "previous_content": note["content"]})
    return note["appointment_id"]


# ----------------------------------------------------------------- reading
def list_providers():
    return db.fetch_all("SELECT id, name FROM users WHERE role = 'provider' ORDER BY name")


def list_visible_providers(actor):
    """Front desk sees all providers; a provider only sees owners of appointments they can view."""
    if is_front_desk(actor):
        return list_providers()
    return db.fetch_all(
        """SELECT DISTINCT u.id, u.name
             FROM users u
             JOIN appointments a ON a.provider_id = u.id
            WHERE u.role = 'provider'
              AND (a.provider_id = %(uid)s OR EXISTS (
                    SELECT 1 FROM appointment_care_team ct
                     WHERE ct.appointment_id = a.id AND ct.provider_id = %(uid)s))
            ORDER BY u.name""",
        {"uid": actor["id"]},
    )


def list_schedule(actor, include_archived=False, now=None):
    """Appointments from the start of today (clinic time) onward, in the actor's scope."""
    now = now or datetime.now(timezone.utc)
    since, _ = day_bounds(now.astimezone(db.CLINIC_TZ).date())
    archived = "" if include_archived else "AND a.archived_at IS NULL"
    return db.fetch_all(
        f"""SELECT a.*, u.name AS provider_name
              FROM appointments a JOIN users u ON u.id = a.provider_id
             WHERE a.start_time >= %(since)s {archived} AND {visibility_clause(actor)}
             ORDER BY a.start_time, a.id
             LIMIT 200""",
        {"since": since, "scope_uid": actor["id"]})


def _allowed_actions(actor, appt, now=None):
    """What the UI may offer. Purely cosmetic: every action is re-checked by the service functions."""
    now = now or datetime.now(timezone.utc)
    roles = _roles_of(actor, appt)
    manage = bool(roles)
    fd = FRONT_DESK in roles
    status, archived = appt["status"], appt["archived_at"] is not None
    transitions = []
    if not archived:
        for target in sorted(TRANSITIONS.get(status, set())):
            if roles & WHO_CAN_MOVE_TO[target]:
                transitions.append(target)
        if status in CANCELLABLE and FRONT_DESK in WHO_CAN_MOVE_TO["cancelled"] & roles:
            transitions.append("cancelled")
    return {
        "edit": manage and status == "open" and not archived,
        "book": fd and status == "open" and not archived,
        "archive": manage and not archived and status in ARCHIVABLE,
        "restore": manage and archived,
        "reassign": fd and not archived and status in REASSIGNABLE,
        "manage_care_team": manage and not archived,
        "add_note": actor["role"] == "provider",
        "transitions": transitions,
        "check_in_today": (now.astimezone(db.CLINIC_TZ).date()
                           == appt["start_time"].astimezone(db.CLINIC_TZ).date()),
    }


def get_appointment_detail(actor, appt_id):
    """Everything the detail page needs. 404 if missing, 403 if the actor may not see it."""
    with db.transaction() as cur:
        cur.execute("""SELECT a.*, u.name AS provider_name FROM appointments a
                       JOIN users u ON u.id = a.provider_id WHERE a.id = %s""", (appt_id,))
        appt = cur.fetchone()
        if appt is None:
            raise NotFound("Appointment not found.")
        _require_view(cur, actor, appt)
        cur.execute("""SELECT u.id, u.name, ct.assigned_at FROM appointment_care_team ct
                       JOIN users u ON u.id = ct.provider_id WHERE ct.appointment_id = %s
                       ORDER BY ct.assigned_at, u.name""", (appt_id,))
        care_team = cur.fetchall()
        cur.execute("""SELECT n.*, u.name AS author_name FROM visit_notes n
                       JOIN users u ON u.id = n.author_id WHERE n.appointment_id = %s
                       ORDER BY n.created_at, n.id""", (appt_id,))
        notes = cur.fetchall()
        cur.execute("""SELECT e.*, u.name AS actor_name FROM appointment_events e
                       LEFT JOIN users u ON u.id = e.actor_id WHERE e.appointment_id = %s
                       ORDER BY e.created_at, e.id""", (appt_id,))
        events = cur.fetchall()
    return {"appt": appt, "care_team": care_team, "notes": notes, "events": events,
            "actions": _allowed_actions(actor, appt)}


# ------------------------------------------------------------------ search
STATUS_ORDER_SQL = ("CASE a.status WHEN 'open' THEN 0 WHEN 'requested' THEN 1 WHEN 'confirmed' THEN 2 "
                    "WHEN 'checked_in' THEN 3 WHEN 'completed' THEN 4 WHEN 'no_show' THEN 5 ELSE 6 END")
SORT_COLUMNS = {"start_time": "a.start_time", "status": STATUS_ORDER_SQL, "provider": "u.name"}


def _escape_like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_appointments(actor, q="", provider_id=None, status=None, date_from=None, date_to=None,
                        sort="start_time", direction="asc", page=1, per_page=10, include_archived=False):
    """Server-side search + filter + sort + pagination. Returns rows plus paging info.

    `date_from` / `date_to` are inclusive clinic-local dates (datetime.date). Sort columns come from a
    whitelist, so user input is never placed into SQL text; all values are bound parameters."""
    if sort not in SORT_COLUMNS:
        raise BadRequest(f"Cannot sort by '{sort}'. Choose one of: {', '.join(SORT_COLUMNS)}.")
    if direction not in ("asc", "desc"):
        raise BadRequest("Sort direction must be 'asc' or 'desc'.")
    if status and status not in STATUSES:
        raise BadRequest(f"Unknown status '{status}'.")

    where = [visibility_clause(actor)]
    params = {"scope_uid": actor["id"]}
    if not include_archived:
        where.append("a.archived_at IS NULL")
    if q and q.strip():
        where.append("a.patient_name ILIKE %(q)s")
        params["q"] = "%" + _escape_like(q.strip()) + "%"
    if provider_id:
        where.append("a.provider_id = %(provider_id)s")
        params["provider_id"] = provider_id
    if status:
        where.append("a.status = %(status)s")
        params["status"] = status
    if date_from:
        where.append("a.start_time >= %(date_from)s")
        params["date_from"] = day_bounds(date_from)[0]
    if date_to:
        where.append("a.start_time < %(date_to)s")
        params["date_to"] = day_bounds(date_to)[1]
    where_sql = " AND ".join(where)
    base = f"FROM appointments a JOIN users u ON u.id = a.provider_id WHERE {where_sql}"

    total = db.fetch_one(f"SELECT COUNT(*) AS n {base}", params)["n"]
    pages = max(1, -(-total // per_page))
    page = min(max(1, page), pages)
    params.update(limit=per_page, offset=(page - 1) * per_page)
    rows = db.fetch_all(
        f"""SELECT a.*, u.name AS provider_name {base}
            ORDER BY {SORT_COLUMNS[sort]} {direction.upper()}, a.id
            LIMIT %(limit)s OFFSET %(offset)s""", params)
    return {"rows": rows, "total": total, "page": page, "pages": pages, "per_page": per_page}