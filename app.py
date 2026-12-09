"""Flask app: routes, session handling, error pages.

Routes only parse input and call the service layer; every rule lives in services/."""
import os
import re
from datetime import date, datetime, time, timedelta, timezone

from dotenv import load_dotenv
from flask import (Flask, Response, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.exceptions import BadRequest, HTTPException

load_dotenv()

import db  # noqa: E402
from services import alerts, appointments as appts, auth, bulk, dashboard, messages  # noqa: E402

app = Flask(__name__)

app.secret_key = os.getenv("SECRET_KEY")
if not app.secret_key:
    raise RuntimeError("SECRET_KEY is not set. Add it to .env (and to Render's environment variables).")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.getenv("RENDER")),  # Render sets RENDER; plain http is fine locally
)


# ------------------------------------------------------------- hooks / helpers
@app.before_request
def _load_user():
    if request.endpoint == "static":
        return
    auth.load_current_user()


@app.context_processor
def _inject_globals():
    """alert_count and unread_msg_count feed the sidebar badges."""
    count = 0
    unread_msgs = 0
    if g.get("user"):
        unread_msgs = messages.count_unread(g.user["id"])
        if g.user["role"] == "front_desk":
            count = alerts.count_active_alerts(g.user)
    return {"alert_count": count, "unread_msg_count": unread_msgs, "STATUSES": appts.STATUSES,
            "CLINIC_OPEN": appts.CLINIC_OPEN.strftime("%H:%M"), "CLINIC_CLOSE": appts.CLINIC_CLOSE.strftime("%H:%M"),
            "CLINIC_HOURS_TEXT": appts.hours_text()}


@app.template_filter("localdt")
def localdt(value, fmt="%a %d %b %Y, %I:%M %p"):
    """Show a timestamptz in the clinic's timezone."""
    return "" if value is None else value.astimezone(db.CLINIC_TZ).strftime(fmt)


@app.template_filter("localinput")
def localinput(value):
    """Value for an <input type="datetime-local">."""
    return localdt(value, "%Y-%m-%dT%H:%M")


@app.template_filter("humanize")
def humanize(value):
    return str(value).replace("_", " ")


def _safe_next(target):
    """Only follow same-site relative redirects after login."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("home")


def _int(value, field, required=True):
    if value in (None, ""):
        if required:
            raise BadRequest(f"{field} is required.")
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise BadRequest(f"{field} must be a whole number.")


def _form_date(name, required=True):
    value = request.form.get(name, "")
    if not value and not required:
        return None
    return appts.parse_date(value, name.replace("_", " ").capitalize())


def _detail(appt_id):
    return redirect(url_for("appointment_detail", appt_id=appt_id))


# ------------------------------------------------------------------- auth
@app.route("/")
@auth.login_required
def home():
    return redirect(url_for("dashboard_page"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("home"))

    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = auth.authenticate(email, password)
        if user is None:
            flash("Invalid email or password.", "error")
            return render_template("login.html", email=email), 401
        session.clear()
        session["user_id"] = user["id"]
        return redirect(_safe_next(request.args.get("next")))

    return render_template("login.html", email=email)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# -------------------------------------------------------------- dashboard
@app.route("/dashboard")
@auth.login_required
def dashboard_page():
    return render_template("dashboard.html", **dashboard.get_dashboard(g.user))


# ------------------------------------------------------- slots / schedule
@app.route("/slots", methods=["GET", "POST"])
@auth.login_required
def slots():
    if request.method == "POST":
        provider_id = _int(request.form.get("provider_id") or
                           (g.user["id"] if g.user["role"] == "provider" else None), "Provider")
        start = appts.parse_local_datetime(request.form.get("start_time"), "Start time")
        duration = _int(request.form.get("duration"), "Duration")
        if not 5 <= duration <= 240:
            raise BadRequest("Slot duration must be between 5 and 240 minutes.")
        appt_id = appts.create_slot(g.user, provider_id, start, start + timedelta(minutes=duration))
        flash("Slot created.", "success")
        return _detail(appt_id)

    include_archived = request.args.get("archived") == "1"
    return render_template("slots.html", rows=appts.list_schedule(g.user, include_archived),
                           providers=appts.list_providers(), include_archived=include_archived)


@app.route("/slots/bulk", methods=["GET", "POST"])
@auth.login_required
def slots_bulk():
    report = None
    if request.method == "POST":
        try:
            start_t = time.fromisoformat(request.form.get("start_time", ""))
            end_t = time.fromisoformat(request.form.get("end_time", ""))
        except ValueError:
            raise BadRequest("Daily start and end times are required (like 09:00).")
        weekdays = {_int(v, "Weekday") for v in request.form.getlist("weekdays")}
        if not weekdays <= set(range(7)):
            raise BadRequest("Weekdays must be between 0 and 6.")
        provider_id = _int(request.form.get("provider_id") or
                           (g.user["id"] if g.user["role"] == "provider" else None), "Provider")
        report = bulk.generate_slots(
            g.user, provider_id, _form_date("date_from"), _form_date("date_to"), weekdays,
            start_t, end_t, _int(request.form.get("duration"), "Duration"))
    return render_template("bulk.html", report=report, providers=appts.list_providers(),
                           form=request.form)


# ------------------------------------------------- finding appointments
@app.route("/appointments")
@auth.login_required
def appointments():
    args = request.args
    filters = {
        "q": args.get("q", "").strip(),
        "provider_id": args.get("provider_id", ""),
        "status": args.get("status", ""),
        "date_from": args.get("date_from", ""),
        "date_to": args.get("date_to", ""),
        "sort": args.get("sort", "start_time"),
        "dir": args.get("dir", "asc"),
        "archived": "1" if args.get("archived") == "1" else "",
    }
    result = appts.search_appointments(
        g.user, q=filters["q"], provider_id=_int(filters["provider_id"], "Provider", required=False),
        status=filters["status"] or None,
        date_from=appts.parse_date(filters["date_from"], "From date") if filters["date_from"] else None,
        date_to=appts.parse_date(filters["date_to"], "To date") if filters["date_to"] else None,
        sort=filters["sort"], direction=filters["dir"],
        page=_int(args.get("page") or "1", "Page"), include_archived=bool(filters["archived"]))
    return render_template("appointments.html", result=result, filters=filters,
                           providers=appts.list_visible_providers(g.user),
                           today=datetime.now(db.CLINIC_TZ).date())


@app.route("/appointments/export")
@auth.login_required
def export_csv():
    day = appts.parse_date(request.args.get("date", ""), "Date")
    return Response(bulk.export_day_csv(g.user, day), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=schedule-{day.isoformat()}.csv"})


@app.route("/appointments/<int:appt_id>")
@auth.login_required
def appointment_detail(appt_id):
    data = appts.get_appointment_detail(g.user, appt_id)
    taken = {data["appt"]["provider_id"]} | {m["id"] for m in data["care_team"]}
    return render_template("appointment_detail.html", providers=appts.list_providers(),
                           addable=[p for p in appts.list_providers() if p["id"] not in taken], **data)


# ---------------------------------------------- appointment actions (POST)
@app.post("/appointments/<int:appt_id>/edit")
@auth.login_required
def edit_slot(appt_id):
    appts.edit_slot(g.user, appt_id,
                    appts.parse_local_datetime(request.form.get("start_time"), "Start time"),
                    appts.parse_local_datetime(request.form.get("end_time"), "End time"))
    flash("Slot updated.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/book")
@auth.login_required
def book_slot(appt_id):
    phone = (request.form.get("patient_phone") or "").strip()
    email = (request.form.get("patient_email") or "").strip()
    legacy_contact = (request.form.get("patient_contact") or "").strip()

    if phone or email:
        if phone and not re.fullmatch(r"\d{10}", phone):
            raise BadRequest("Phone number must be exactly 10 digits.")
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise BadRequest("Please enter a valid email address.")
        patient_contact = phone or email
    else:
        patient_contact = legacy_contact

    if not patient_contact:
        raise BadRequest("Please provide either a 10-digit phone number or an email address.")

    appts.book_slot(g.user, appt_id, request.form.get("patient_name"), patient_contact)
    flash("Appointment requested.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/status")
@auth.login_required
def change_status(appt_id):
    new_status = request.form.get("status", "")
    appts.transition_status(g.user, appt_id, new_status, reason=request.form.get("reason"))
    flash(f"Status changed to {new_status.replace('_', ' ')}.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/archive")
@auth.login_required
def archive(appt_id):
    appts.archive_slot(g.user, appt_id)
    flash("Archived.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/restore")
@auth.login_required
def restore(appt_id):
    appts.restore_slot(g.user, appt_id)
    flash("Restored.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/reassign")
@auth.front_desk_required
def reassign(appt_id):
    appts.reassign_provider(g.user, appt_id, _int(request.form.get("provider_id"), "Provider"))
    flash("Provider reassigned.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/care-team/add")
@auth.login_required
def care_team_add(appt_id):
    appts.add_care_team_member(g.user, appt_id, _int(request.form.get("provider_id"), "Provider"))
    flash("Added to the care team.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/care-team/remove")
@auth.login_required
def care_team_remove(appt_id):
    appts.remove_care_team_member(g.user, appt_id, _int(request.form.get("provider_id"), "Provider"))
    flash("Removed from the care team.", "success")
    return _detail(appt_id)


@app.post("/appointments/<int:appt_id>/notes")
@auth.login_required
def note_add(appt_id):
    appts.add_note(g.user, appt_id, request.form.get("content"))
    flash("Note added.", "success")
    return _detail(appt_id)


@app.post("/notes/<int:note_id>/edit")
@auth.login_required
def note_edit(note_id):
    appt_id = appts.edit_note(g.user, note_id, request.form.get("content"))
    flash("Note updated.", "success")
    return _detail(appt_id)


# -------------------------------------------------------------------- alerts
@app.route("/alerts")
@auth.login_required
def alerts_page():
    return render_template("alerts.html", rows=alerts.get_active_alerts(g.user),
                           now=datetime.now(timezone.utc))


@app.post("/alerts/<int:appt_id>/dismiss")
@auth.login_required
def alert_dismiss(appt_id):
    tier = alerts.dismiss_alert(g.user, appt_id)
    flash("Alert dismissed." if tier == "24h" else
          "Alert dismissed for the final hour.", "success")
    return redirect(url_for("alerts_page"))


# --------------------------------------------------------- staff messages
@app.route("/messages")
@auth.login_required
def messages_page():
    mailbox = messages.get_mailbox(g.user)
    return render_template(
        "messages.html",
        inbox=mailbox["inbox"],
        sent=mailbox["sent"],
        colleagues=messages.list_colleagues(g.user["id"]),
        recent_appts=messages.list_recent_appointments(g.user),
        prefill_to=request.args.get("to", ""),
        prefill_appt=request.args.get("appt_id", ""),
        prefill_subject=request.args.get("subject", ""),
    )


@app.post("/messages/send")
@auth.login_required
def message_send():
    messages.send_message(
        g.user,
        _int(request.form.get("recipient_id"), "Recipient"),
        request.form.get("subject"),
        request.form.get("body"),
        appointment_id=_int(request.form.get("appointment_id"), "Appointment", required=False),
    )
    reply_to = _int(request.form.get("reply_to"), "Reply-to", required=False)
    if reply_to:
        try:  # replying implies the original has been read; ignore ids that are not ours
            messages.mark_read(g.user, reply_to)
        except HTTPException:
            pass
    flash("Reply sent." if reply_to else "Message sent to colleague.", "success")
    return redirect(url_for("messages_page"))


@app.post("/messages/<int:msg_id>/read")
@auth.login_required
def message_mark_read(msg_id):
    messages.mark_read(g.user, msg_id)
    return redirect(url_for("messages_page"))


# ------------------------------------------------------------ error handling
@app.errorhandler(HTTPException)
def handle_http_error(err):
    """Every 400/403/404/... shows its explanation; JSON clients get JSON."""
    message = err.description or err.name
    wants_json = request.is_json or request.accept_mimetypes.best == "application/json"
    if wants_json:
        return jsonify(error=message, status=err.code), err.code
    return render_template("error.html", code=err.code, title=err.name, message=message), err.code


if __name__ == "__main__":
    app.run(debug=True)