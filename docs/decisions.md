# Decisions

## 1. One `appointments` table for slots and appointments
A slot is just an `open` appointment; booking updates the same row (`open -> requested`) and fills in patient
fields. *Alternative:* separate `slots` and `appointments` tables. *Why not:* a second table needs a link, a
copy of the time, and a way to keep them in sync; one table gives one id, one timeline and one overlap rule.
*Cost:* patient columns are nullable, so a CHECK requires `patient_name` once a row is booked.

## 2. Append-only JSONB event log, enforced by the database
Timeline rows carry `event_type` plus a JSONB `metadata` blob, inserted in the same transaction as the change.
A trigger rejects UPDATE/DELETE so immutability does not depend on the app having no such route.
*Alternative:* one typed table per event kind. *Why not:* many near-identical tables for little benefit at this size.
*Cost:* metadata shape is by convention (documented in `schema.md`), not by the schema.

## 3. Overlap prevention with a Postgres exclusion constraint
A `tstzrange` + `btree_gist` constraint, limited to `archived_at IS NULL AND status <> 'cancelled'`.
*Alternative:* check-then-insert in Python. *Why not:* two simultaneous requests can both pass the check.
The bulk generator still pre-checks (`A_start < B_end AND A_end > B_start`) so it can report skipped slots,
and the constraint remains the safety net.

## 4. Alert dismissal is tiered (`24h` and `1h`)
Dismissing while the appointment is more than an hour away stores `24h`; inside the final hour only a `1h`
dismissal counts. So a `24h` dismissal is ignored in the last hour (the alert reappears) but a second dismissal
then sticks. *Alternative:* delete the dismissal row when the window opens. *Why not:* that rewrites history.

## 5. Permission matrix follows the brief literally
Front desk: confirm, cancel, check in, no-show on any appointment, plus booking and reassigning. Providers: only
their own appointments, `confirmed -> checked_in -> completed` and `confirmed -> no_show`; they cannot confirm,
cancel, book or reassign. Consequence: **only the owning provider can mark an appointment completed** (front
desk cannot), because completion was not in the front-desk list. Care-team providers can see an appointment
and add notes, but cannot change its status or the care team.

## 6. One clinic timezone, `timestamptz` everywhere
"Today" and "this week" depend on a clinic-local day, so the app has a single `CLINIC_TZ` and converts at the
edges (form input, display, SQL `AT TIME ZONE`). *Cost:* single-clinic assumption.

## 7. REVERSED: seed data statuses were random, now a fixed weekly pattern
First version of `seed.py` drew each past appointment's status at random (70/18/12). With 2 to 3 appointments a
week that produced a chart with a 100% week next to many 0% weeks, which made the dashboard look broken.
Replaced with a fixed per-week pattern so the 8-week no-show chart has a believable shape.
(This is a small reversal. If you reverse a bigger decision while you work, log it here as well.)

## 8. Tests run in a throwaway schema
Tests need a real Postgres (the overlap constraint and trigger are part of what is tested), but must not wipe
real data and appointment events cannot be deleted. So they create `clinic_test`, point `search_path` at it, and
drop it afterwards. *Alternative:* a separate test database, which the user would have to provision.
