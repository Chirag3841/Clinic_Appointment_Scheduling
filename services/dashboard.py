"""Dashboard numbers: KPIs, breakdowns and the 8-week no-show rate.

Everything is scoped with visibility_clause(), so a provider's dashboard only counts their own
(and care-team) appointments while front desk sees the whole clinic."""
from datetime import datetime, timedelta, timezone

import db
from services.appointments import STATUSES, day_bounds, is_front_desk, visibility_clause


def get_dashboard(actor, now=None):
    now = now or datetime.now(timezone.utc)
    local_today = now.astimezone(db.CLINIC_TZ).date()
    today_start, today_end = day_bounds(local_today)
    week_start, _ = day_bounds(local_today - timedelta(days=local_today.weekday()))  # Monday
    vis = visibility_clause(actor)
    params = {"scope_uid": actor["id"], "now": now, "today_start": today_start, "today_end": today_end,
              "week_start": week_start, "tz": str(db.CLINIC_TZ), "is_fd": is_front_desk(actor)}

    kpi = db.fetch_one(f"""
        SELECT
          COUNT(*) FILTER (WHERE a.start_time >= %(today_start)s AND a.start_time < %(today_end)s
                             AND a.status IN ('requested','confirmed','checked_in','completed','no_show')) AS today,
          COUNT(*) FILTER (WHERE a.status = 'checked_in' AND a.start_time >= %(today_start)s
                             AND a.start_time < %(today_end)s) AS checked_in_now,
          COUNT(*) FILTER (WHERE a.status = 'no_show' AND a.start_time >= %(week_start)s
                             AND a.start_time <= %(now)s) AS no_shows_week,
          COUNT(*) FILTER (WHERE a.status = 'confirmed' AND a.start_time > %(now)s) AS upcoming_confirmed
          FROM appointments a WHERE a.archived_at IS NULL AND {vis}""", params)

    counts = {r["status"]: r["n"] for r in db.fetch_all(
        f"SELECT a.status, COUNT(*) AS n FROM appointments a WHERE a.archived_at IS NULL AND {vis} "
        "GROUP BY a.status", params)}
    by_status = [{"status": s, "count": counts.get(s, 0)} for s in STATUSES]

    by_provider = db.fetch_all(f"""
        SELECT u.name, COUNT(a.id) AS total,
               COUNT(a.id) FILTER (WHERE a.status NOT IN ('open','cancelled')) AS booked
          FROM users u
          LEFT JOIN appointments a ON a.provider_id = u.id AND a.archived_at IS NULL AND {vis}
         WHERE u.role = 'provider' AND (%(is_fd)s OR u.id = %(scope_uid)s)
         GROUP BY u.id, u.name ORDER BY u.name""", params)

    # No-show rate = no_show / (completed + no_show), per clinic-local week (Mon-Sun), current + 7 previous.
    weekly = db.fetch_all(f"""
        WITH weeks AS (
          SELECT generate_series(date_trunc('week', %(now)s AT TIME ZONE %(tz)s) - interval '7 weeks',
                                 date_trunc('week', %(now)s AT TIME ZONE %(tz)s),
                                 interval '1 week') AS week_start)
        SELECT w.week_start::date AS week_start,
               COUNT(a.id) FILTER (WHERE a.status = 'no_show') AS no_shows,
               COUNT(a.id) FILTER (WHERE a.status IN ('completed','no_show')) AS total
          FROM weeks w
          LEFT JOIN appointments a
                 ON a.archived_at IS NULL
                AND (a.start_time AT TIME ZONE %(tz)s) >= w.week_start
                AND (a.start_time AT TIME ZONE %(tz)s) <  w.week_start + interval '1 week'
                AND {vis}
         GROUP BY w.week_start ORDER BY w.week_start""", params)
    chart = {
        "labels": [r["week_start"].strftime("%d %b") for r in weekly],
        "rates": [round(100.0 * r["no_shows"] / r["total"], 1) if r["total"] else None for r in weekly],
        "no_shows": [r["no_shows"] for r in weekly],
        "totals": [r["total"] for r in weekly],
    }
    return {"kpi": kpi, "by_status": by_status, "by_provider": by_provider, "chart": chart}
