"""Internal staff messaging ('Clinic Mail') service."""
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import db
from services.appointments import visibility_clause


def list_colleagues(current_user_id):
    return db.fetch_all(
        "SELECT id, name, email, role FROM users WHERE id <> %s ORDER BY name",
        (current_user_id,),
    )


def list_recent_appointments(actor):
    """Appointments the actor may link to a message: only ones they are allowed to see."""
    return db.fetch_all(
        f"""
        SELECT a.id, a.start_time, a.status, a.patient_name, u.name AS provider_name
        FROM appointments a
        JOIN users u ON u.id = a.provider_id
        WHERE a.archived_at IS NULL AND {visibility_clause(actor)}
        ORDER BY a.start_time DESC
        LIMIT 40
        """,
        {"scope_uid": actor["id"]},
    )


def count_unread(user_id):
    row = db.fetch_one(
        "SELECT COUNT(*) AS c FROM staff_messages WHERE recipient_id = %s AND read_at IS NULL",
        (user_id,),
    )
    return row["c"] if row else 0


def get_mailbox(viewer):
    """Inbox and sent lists. The linked appointment (and its patient name) is only included when
    the viewer is allowed to see that appointment; otherwise the message shows no appointment link."""
    def query(where):
        return f"""
            SELECT m.id, m.sender_id, m.recipient_id, m.subject, m.body, m.read_at, m.created_at,
                   s.name AS sender_name, s.role AS sender_role,
                   r.name AS recipient_name, r.role AS recipient_role,
                   a.id AS appointment_id, a.patient_name AS appt_patient, a.status AS appt_status
            FROM staff_messages m
            JOIN users s ON s.id = m.sender_id
            JOIN users r ON r.id = m.recipient_id
            LEFT JOIN appointments a ON a.id = m.appointment_id AND {visibility_clause(viewer)}
            WHERE {where}
        """
    params = {"scope_uid": viewer["id"]}
    inbox = db.fetch_all(query("m.recipient_id = %(scope_uid)s")
                         + " ORDER BY (m.read_at IS NULL) DESC, m.created_at DESC", params)
    sent = db.fetch_all(query("m.sender_id = %(scope_uid)s") + " ORDER BY m.created_at DESC", params)
    return {"inbox": inbox, "sent": sent}


def send_message(sender, recipient_id, subject, body, appointment_id=None):
    subject = (subject or "").strip()
    body = (body or "").strip()
    if not subject:
        raise BadRequest("Subject is required.")
    if not body:
        raise BadRequest("Message body cannot be empty.")
    if recipient_id == sender["id"]:
        raise BadRequest("You cannot send a message to yourself.")

    recipient = db.fetch_one("SELECT id FROM users WHERE id = %s", (recipient_id,))
    if not recipient:
        raise NotFound("Recipient not found.")

    if appointment_id is not None:
        allowed = db.fetch_one(
            f"SELECT 1 AS ok FROM appointments a WHERE a.id = %(id)s AND {visibility_clause(sender)}",
            {"id": appointment_id, "scope_uid": sender["id"]},
        )
        if not allowed:
            raise Forbidden("You can only link appointments that you have access to.")

    row = db.fetch_one(
        """
        INSERT INTO staff_messages (sender_id, recipient_id, appointment_id, subject, body)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (sender["id"], recipient_id, appointment_id, subject, body),
    )
    return row["id"]


def mark_read(user, message_id):
    msg = db.fetch_one("SELECT id, recipient_id FROM staff_messages WHERE id = %s", (message_id,))
    if not msg:
        raise NotFound("Message not found.")
    if msg["recipient_id"] != user["id"]:
        raise Forbidden("You can only mark your own received messages as read.")
    db.execute(
        "UPDATE staff_messages SET read_at = COALESCE(read_at, now()) WHERE id = %s",
        (message_id,),
    )