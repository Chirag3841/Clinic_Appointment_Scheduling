"""Unconfirmed-appointment alerts (front desk).

An appointment is alert-worthy when it is still 'requested' and starts within the next 24 hours.
One that has already started stays listed as overdue for 12 hours, until someone confirms or cancels it.
Dismissals are stored per tier:
  * more than 1 hour before start -> a '24h' dismissal hides it
  * within 1 hour of start        -> only a '1h' dismissal hides it
So a '24h' dismissal is ignored once the start time is inside the final hour: the alert reappears.
"""
from datetime import datetime, timezone

from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import db
from services.appointments import is_front_desk, _log_event

_ACTIVE_WHERE = """
    a.status = 'requested' AND a.archived_at IS NULL
    AND a.start_time >= %(now)s - interval '12 hours' AND a.start_time <= %(now)s + interval '24 hours'
    AND NOT EXISTS (
        SELECT 1 FROM alert_dismissals d
         WHERE d.appointment_id = a.id
           AND d.window_tier = CASE WHEN a.start_time <= %(now)s + interval '1 hour' THEN '1h' ELSE '24h' END)
"""


def _require_front_desk(actor):
    if not is_front_desk(actor):
        raise Forbidden("Only front-desk staff can view or dismiss alerts.")


def get_active_alerts(actor, now=None):
    _require_front_desk(actor)
    return db.fetch_all(
        f"""SELECT a.*, u.name AS provider_name
              FROM appointments a JOIN users u ON u.id = a.provider_id
             WHERE {_ACTIVE_WHERE} ORDER BY a.start_time, a.id""",
        {"now": now or datetime.now(timezone.utc)})


def count_active_alerts(actor, now=None):
    if not is_front_desk(actor):
        return 0
    return db.fetch_one(f"SELECT COUNT(*) AS n FROM appointments a WHERE {_ACTIVE_WHERE}",
                        {"now": now or datetime.now(timezone.utc)})["n"]


def dismiss_alert(actor, appt_id, now=None):
    """Hide the alert for the current tier. Returns the tier that was recorded ('24h' or '1h')."""
    _require_front_desk(actor)
    now = now or datetime.now(timezone.utc)
    with db.transaction() as cur:
        cur.execute("SELECT id FROM appointments WHERE id = %s FOR UPDATE", (appt_id,))
        if cur.fetchone() is None:
            raise NotFound("Appointment not found.")
        cur.execute(f"SELECT a.start_time FROM appointments a WHERE a.id = %(id)s AND {_ACTIVE_WHERE}",
                    {"id": appt_id, "now": now})
        row = cur.fetchone()
        if row is None:
            raise BadRequest("This appointment has no active alert to dismiss.")
        tier = "1h" if (row["start_time"] - now).total_seconds() <= 3600 else "24h"
        cur.execute("""INSERT INTO alert_dismissals (appointment_id, dismissed_by, dismissed_at, window_tier)
                       VALUES (%s,%s,%s,%s) ON CONFLICT (appointment_id, window_tier) DO NOTHING""",
                    (appt_id, actor["id"], now, tier))
        _log_event(cur, appt_id, actor["id"], "alert_dismissed", {"window_tier": tier})
    return tier
