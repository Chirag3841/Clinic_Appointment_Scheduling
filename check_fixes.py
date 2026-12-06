"""Run from the project root:  python check_fixes.py   (delete it afterwards, it is not part of the app)"""
import re
from pathlib import Path

def read(p):
    f = Path(p)
    return f.read_text(encoding="utf-8", errors="ignore") if f.exists() else None

def has(path, *needles, absent=()):
    t = read(path)
    if t is None:
        return False
    return all(n in t for n in needles) and not any(a in t for a in absent)

def schema_ok():
    t = read("schema.sql")
    if not t or "CREATE EXTENSION IF NOT EXISTS btree_gist" not in t:
        return False
    a, s = t.find("CREATE TABLE IF NOT EXISTS appointments"), t.find("CREATE TABLE IF NOT EXISTS staff_messages")
    return a != -1 and s != -1 and a < s          # staff_messages must come AFTER appointments

CHECKS = [
    ("schema.sql: btree_gist line + staff_messages created after appointments", schema_ok),
    ("db.py: dead pooled connection is discarded and retried",
        lambda: has("db.py", "putconn(conn, close=True)", "except psycopg2.Error")),
    ("services/messages.py: patients only visible to people with access",
        lambda: has("services/messages.py", "from services.appointments import visibility_clause",
                    "You can only link appointments that you have access to.")),
    ("app.py: mailbox + picker use the logged-in user",
        lambda: has("app.py", "messages.get_mailbox(g.user)", "messages.list_recent_appointments(g.user)")),
    ("app.py: reply marks the original message as read",
        lambda: has("app.py", 'request.form.get("reply_to")', "messages.mark_read(g.user, reply_to)")),
    ("templates/messages.html: inline reply form + script",
        lambda: has("templates/messages.html", "js-reply", 'id="reply-{{ m.id }}"', "{% block scripts %}")),
    ("templates/messages.html: title says Clinic Scheduler (not ClinicFlow)",
        lambda: has("templates/messages.html", absent=("ClinicFlow",))),
    ("static/style.css: .reply-form rules",
        lambda: has("static/style.css", ".reply-form[hidden]")),
    ("templates/dashboard.html: correct Chart.js URL",
        lambda: has("templates/dashboard.html", "cdn.jsdelivr.net/npm/chart.js", absent=('src="https://jsdelivr.net"',))),
    ("templates/base.html: flash area is a block",
        lambda: has("templates/base.html", "{% block flashes %}")),
    ("templates/login.html: error shows inside the form panel",
        lambda: has("templates/login.html", "{% block flashes %}{% endblock %}", 'class="flash-stack" role="alert"')),
    ("tests/test_invariants.py: MessageTests + reply tests",
        lambda: has("tests/test_invariants.py", "class MessageTests", "test_inline_reply_flow")),
]

bad = 0
for label, fn in CHECKS:
    ok = bool(fn()); bad += not ok
    print(("  OK       " if ok else "  MISSING  ") + label)

print("\nDOCS")
for f in ["SUBMISSION.md", "README.md"] + [str(p) for p in sorted(Path("docs").glob("*.md"))]:
    t = read(f) or ""
    left = len(re.findall(r"\[\[|<<", t))
    seven = "staff_messages" in t if f.endswith("schema.md") else True
    print(f"  {'OK      ' if left == 0 and seven else 'TO DO   '} {f}"
          + (f"  ({left} placeholder(s) left)" if left else "") + ("" if seven else "  (staff_messages not mentioned)"))

print("\n" + ("All code fixes are in place." if not bad else f"{bad} code fix(es) missing: tell me which lines say MISSING."))