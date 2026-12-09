# Decisions

Each entry says what was chosen, what else was possible, and what it costs. Entries marked **Reversed**
were changed after the first version turned out to be wrong.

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
The first `seed.py` drew each past appointment's status at random. With 2 to 3 appointments a week that
produced a chart with a 100% week next to many 0% weeks, which made the dashboard look broken. Replaced with a
fixed per-week pattern so the 8-week no-show chart has a believable shape.

## 8. Tests run in a throwaway schema
Tests need a real Postgres (the overlap constraint and trigger are part of what is tested), but must not wipe
real data, and appointment events cannot be deleted. So they create `clinic_test`, point `search_path` at it,
and drop it afterwards. *Alternative:* a separate test database, which each user would have to provision.

## 9. REVERSED: connection per query, now a small pool with a health check
The first `db.py` opened a new connection for every call. Each one pays a TLS handshake to the Supabase
pooler, so a page with several queries was slow. It now uses a pool (1 to 10 connections). The first version
of the pool had a flaw: when a pooled connection had been dropped, the first request failed and the slot was
never returned, so repeated drops would eventually exhaust the pool. The checkout now discards a dead
connection and retries once. `SET search_path` runs only on a new connection, on one idle for more than
30 seconds, or when `DB_SCHEMA` has changed, and plain reads run in autocommit, so a busy connection pays one
round trip per query instead of about six. *Cost:* a connection that dies inside the 30-second window
is only noticed on its next query; the retry covers new checkouts, not a query already in flight.

## 10. REVERSED: Clinic Mail showed every appointment to everyone, now it follows visibility
The first Clinic Mail version offered the 40 most recent appointments, with patient names, to every user, let
a message link any appointment id, and showed the patient name in the recipient's inbox even if the recipient
had no access to that appointment. Direct access to the appointment page correctly returned 403, so mail was
a way around the rule. Now the picker only lists appointments the user can see, linking one the user cannot
see returns 403 (the same answer whether or not the id exists, so ids cannot be probed), and an inbox only
shows an appointment link and patient name if the viewer is allowed to see that appointment.

## 11. REVERSED: Reply was a link that reloaded the page, now an inline form
Reply first jumped to the compose form at the top of the page with the subject filled in. It worked, but looked
like nothing had happened, especially in a long inbox. It now opens a form under the message with the cursor in
the box; the old link remains as a no-JavaScript fallback. Replying also marks the original as read.

## 12. Error messages belong next to the form on the login page
Flash messages were rendered above the whole page, outside the login layout, so a wrong password produced a
banner across the top and made the page scroll. Flashes are now a template block, and the login page shows
them inside the form panel.

## 13. Live appointments cannot be archived
Archive hides a slot from the schedule. It is allowed for open slots and for appointments that have ended
(completed, no-show, cancelled), where it keeps the history intact. It is refused for requested, confirmed
and checked-in appointments with a 400 that says to cancel or finish them first. *Why:* archiving a live
appointment would remove a patient who is still expected from every schedule. *Alternative:* allow archiving
anything. *Cost:* a front-desk user must cancel (with a reason) before hiding a live appointment.

## 14. No-show is allowed once the start time has passed
The brief says a no-show is allowed "only after the slot's scheduled time has passed". I read "scheduled time"
as the **start** time: once the appointment was due to begin and the patient has not arrived, the provider can
mark a no-show without waiting for the slot to end. *Alternative:* wait until `end_time`. *Cost:* a patient who
is only late can be marked as a no-show while the slot is still running; a checked-in status is the guard,
since no-show is only allowed from `confirmed`.

## 15. REVERSED: front desk could add visit notes, now only providers can
The first version let anyone who could open an appointment, front desk included, add a visit note. Re-reading
the brief (the provider's observations, added and edited by the provider who wrote them) showed that visit
notes are clinical records written by providers. Now `add_note()` returns 403 for front desk; the owning
provider and supporting providers on the care team can add notes, and the page shows front desk the notes
read-only. *Cost:* front desk cannot leave a note on a visit; coordination goes through Clinic Mail instead.

## 16. REVERSED: bulk generation inserted one row at a time and refused long patterns
The first generator ran two INSERTs per slot and capped a run at 500 slots, so the brief's own example (the
same weekly blocks repeated for two months, for example Monday to Friday 9 to 5 in 30-minute slots = 688 slots)
was refused. It now uses multi-row INSERTs (100 rows per statement, about 16 statements for that run instead of
about 1,400) and allows up to 2,000 slots per run. *Cost:* the result page lists every created slot, which gets
long; a background job would be the next step.

## 17. Check-in is only allowed on the day of the appointment
The brief puts no time rule on check-in, but a patient can only be checked in once they have arrived, and check-in
locks the appointment (no cancel, no no-show). I allow it on the appointment's calendar day in the clinic timezone,
not inside the exact slot window, because patients often arrive early or late. Completing a visit has no time rule,
so a visit that runs past its slot can still be completed. *Alternative:* no rule (what I had first), or only inside
the slot window. *Cost:* a patient cannot be pre-checked-in the day before; a check-in typed in wrongly earlier the
same day is still possible.

## 18. The clinic is open 10:00 to 20:00, all 7 days, and the server enforces it
A real clinic is not open 24 hours, so a slot at 07:24 made no sense but was accepted. `create_slot`, `edit_slot` and
the bulk generator now reject a slot that does not start and end on one clinic-local day between `CLINIC_OPEN`
(default 10:00) and `CLINIC_CLOSE` (default 20:00), with a 400 that states the hours. There is no day-of-week
rule: Saturday and Sunday are normal working days, and the bulk form ticks all seven by default. The hours are
read from the environment, so a different clinic only changes `.env`. *Alternative:* only default the form
values. *Why not:* a form default is not a rule, and the brief says rules live on the server. *Cost:* one set of hours
for every provider and day; per-provider or per-weekday hours would need a table. The seed script writes rows
directly, so it respects the hours by choosing its own times; the few "around now" demo rows are relative to the
moment it runs and can fall outside them at night.
