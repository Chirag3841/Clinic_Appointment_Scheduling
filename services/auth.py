"""Password hashing, current-user loading, and role decorators.

RBAC lives here and in the service layer: the UI hiding a button is never the only protection.
"""
from functools import wraps

from flask import abort, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db

_HASH_METHOD = "pbkdf2:sha256"
# Checked when the email is unknown so login timing doesn't reveal which emails exist.
_DUMMY_HASH = generate_password_hash("not-a-real-password", method=_HASH_METHOD)


def hash_password(password):
    return generate_password_hash(password, method=_HASH_METHOD)


def get_user_by_email(email):
    return db.fetch_one(
        "SELECT id, email, password_hash, name, role FROM users WHERE lower(email) = lower(%s)",
        (email,),
    )


def get_user_by_id(user_id):
    return db.fetch_one("SELECT id, email, name, role FROM users WHERE id = %s", (user_id,))


def authenticate(email, password):
    """Return the user (without password_hash) if credentials are valid, else None."""
    user = get_user_by_email(email)
    ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
    if user and ok:
        user.pop("password_hash")
        return user
    return None


def load_current_user():
    """Call once per request (app.before_request). Sets g.user to a dict or None."""
    user_id = session.get("user_id")
    g.user = get_user_by_id(user_id) if user_id else None
    if user_id and g.user is None:  # account no longer exists
        session.clear()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def front_desk_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if g.user["role"] != "front_desk":
            abort(403, description="Only front-desk staff can perform this action.")
        return view(*args, **kwargs)
    return wrapped
