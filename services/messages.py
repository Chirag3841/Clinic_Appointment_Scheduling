"""Internal staff messaging ('Clinic Mail') service."""
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import db


def list_colleagues(current_user_id):
    return db.fetch_all(
        "SELECT id, name, email, role FROM users WHERE id <> %s ORDER BY name",
        (current_user_id,),
    )


def list_recent_appointments():
    return db.fetch_all(
        """
        SELECT a.id, a.start_time, a.status, a.patient_name, u.name AS provider_name
        FROM appointments a
        JOIN users u ON u.id = a.provider_id
        WHERE a.archived_at IS NULL
        ORDER BY a.start_time DESC
        LIMIT 40
        """
    )


def count_unread(user_id):
    row = db.fetch_one(
        "SELECT COUNT(*) AS c FROM staff_messages WHERE recipient_id = %s AND read_at IS NULL",
        (user_id,),
    )
    return row["c"] if row else 0


def get_mailbox(user_id):
    inbox = db.fetch_all(
        """
        SELECT m.*,
               s.name AS sender_name, s.role AS sender_role,
               r.name AS recipient_name, r.role AS recipient_role,
               a.patient_name AS appt_patient, a.status AS appt_status
        FROM staff_messages m
        JOIN users s ON s.id = m.sender_id
        JOIN users r ON r.id = m.recipient_id
        LEFT JOIN appointments a ON a.id = m.appointment_id
        WHERE m.recipient_id = %s
        ORDER BY (m.read_at IS NULL) DESC, m.created_at DESC
        """,
        (user_id,),
    )
    sent = db.fetch_all(
        """
        SELECT m.*,
               s.name AS sender_name, s.role AS sender_role,
               r.name AS recipient_name, r.role AS recipient_role,
               a.patient_name AS appt_patient, a.status AS appt_status
        FROM staff_messages m
        JOIN users s ON s.id = m.sender_id
        JOIN users r ON r.id = m.recipient_id
        LEFT JOIN appointments a ON a.id = m.appointment_id
        WHERE m.sender_id = %s
        ORDER BY m.created_at DESC
        """,
        (user_id,),
    )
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
        appt = db.fetch_one("SELECT id FROM appointments WHERE id = %s", (appointment_id,))
        if not appt:
            raise BadRequest("Referenced appointment does not exist.")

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