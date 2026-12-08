# AI prompts and outcomes

Tool: Claude (chat). The prompts below are the ones I actually sent, in order, grouped by what I was trying
to do. Typos are kept as I typed them. [[Say honestly which tool or assistant wrote the Clinic Mail feature and
the UI redesign, if it was not Claude, and which parts you wrote or changed by hand.]]

## 1. Planning and ground rules
**Prompt 1.** I pasted my 12-hour roadmap (sessions, files, folder tree) followed by:
> You are helping me build a Clinic Appointment Scheduling web app using ONLY:
> - Backend: Python (Flask) + raw SQL with psycopg2 (NO SQLAlchemy, NO ORM)
> - Database: PostgreSQL (Supabase)
> - Frontend: Server-rendered Jinja2 HTML templates, minimal CSS, Vanilla JS, and Chart.js via CDN (NO React, NO Next.js, NO TypeScript, NO build tools)
>
> Strict rules:
> 1. All RBAC (front_desk vs provider), status transitions, overlap checks, and search/filter/sort/pagination MUST be enforced on the server in Python/SQL, never only in the UI.
> 2. Keep code simple, readable, and modular (`app.py`, `db.py`, `services/`, `templates/`).
> 3. Do not skip error messages: illegal actions must return clear 400/403 messages explaining why.
> 4. Build only what I ask for in each session so I can test and commit incrementally.

*Outcome:* the assistant restated the rules and proposed six assumptions (pooler URL for IPv4, status CHECK
values, overlap rules, `timestamptz`, unique dismissals, who confirms).

**Prompt 2.**
> All 6 assumptions look great, with two clarifications:
> - For #3 (Postgres exclusion constraint): make sure it only applies `WHERE archived_at IS NULL AND status != 'cancelled'`, so archived or cancelled slots don't block rebooking that time.
> - For #6 (permissions): yes, front-desk can confirm, cancel, check in, or mark no-show on any appointment; providers can move their own appointments through `confirmed -> checked_in -> completed` and `confirmed -> no_show`, but cannot confirm, cancel, or reassign appointments.
>
> Go ahead and start Session 1.

*Outcome:* Session 1 (schema, db helper, auth, seed). Tested against a local PostgreSQL.

## 2. Generating the rest of the code
**Prompt 3.**
> could u create whole project in one go ?

*Outcome:* Sessions 2 to 6 generated together (services, routes, templates, tests, docs, Render config),
then tested together: 30 tests.

## 3. Running and deploying
**Prompt 4.**
> steps and conditions and requirements for executing this project in vs code

*Outcome:* setup steps, `.env` and Supabase pooler notes, a troubleshooting table.

## 4. Reviewing and checking
**Prompt 5** (with my project zip uploaded).
> is it correct ??

*Outcome:* the review found the problems in bad outputs 4 to 7 below.

**Prompt 6** (pasting the output of a checker script I ran).
> kaam ho rkha ya nhi almost ? kuch issues project mein rehte ho ya requirements jo puri na hui ho ??

*Outcome:* a full audit: every page as every role (no server errors), tests, git state, docs state.

**Prompt 7** (with the real assignment brief and the SUBMISSION template).
> Now, check whether my project is currently aligned with the given condition 10 goals and submission criteria

*Outcome:* an alignment report found two goal gaps (visit notes, bulk cap), a SUBMISSION format mismatch,
and docs that did not answer the brief's questions.

## 5. Fixing bugs I found in use
**Prompt 8.**
> see this most of the things are working well but in clinic mail reply button is not working

*Outcome:* the reply flow worked on the server but looked dead (page reload, empty box). It became an inline
reply form, with tests and a headless-browser check.

**Prompt 9.**
> html code alag se dedo copy nhi hoga

*Outcome:* the changed files pasted into the chat instead of a zip.

**Prompt 10** (with screenshots).
> isme kuch glt lag rha login page and baaki pages toh dekho badhia hai unmein glti nhi hai login ache se ho rha yeh dashboard mein count shi hai appointment vala

*Outcome:* the login error banner rendered above the whole page and made it scroll; fixed by moving flash
messages into a template block shown inside the form panel.

**Prompt 11 to 13** (short follow-ups while applying that fix).
> abhi puch rha pichle prompt mein base.html mein sirf ?
>
> de do login vaali bhi edit lines
>
> pura final code hi de do

*Outcome:* the complete `login.html`. See bad output 10.

## 6. UI, diagrams and documentation
**Prompt 14.**
> could u improve UI specially login page and other pages ( make it professional, use black and white colors mainly) html css part

*Outcome:* the assistant read all templates but did not deliver a redesign before the conversation moved on.
[[Say how the UI that is in the repository now was actually produced.]]

**Prompt 15.**
> could u create architecture diagram for the same and is there any need to add more features other than that

*Outcome:* an architecture diagram and advice to harden rather than add features.

**Prompt 16.**
> ek kaam karo ek ek file de do docs vaali jo edit karni saari

*Outcome:* the first versions of the docs. **Prompt 17:** "okay start with step 1 and 2" produced the
`SUBMISSION.md` in the template format and the extra sections in these docs.

## Bad AI output, and problems found by review, and how each was fixed
### 1. Silent failure while creating files (AI output)
The assistant ran one shell command that used brace expansion (`mkdir -p a/{b,c}`) under `sh`, which does not
expand it. It created one folder literally named `{services,templates,static,tests,docs}`, failed to write six
files, and still printed "done". *Caught by:* listing the tree afterwards. *Fix:* removed the odd folder,
created directories one by one, rewrote the missing files. *Lesson:* check that files exist; "done" proved nothing.

### 2. Random seed data made the dashboard look broken (AI output)
`seed.py` first assigned statuses at random; the 8-week chart showed a 100% week beside many 0% weeks.
*Fix:* a fixed per-week status pattern (decision 7).

### 3. AI-written tests contradicted the spec (AI output)
Of 30 first-run tests, 2 failed, and both were wrong *tests*, not wrong app code: one expected front desk to be
able to mark an appointment completed (my permission rules did not allow that), the other expected a patient
name on an `open` slot. *Fix:* corrected the tests and added an assertion that front desk gets 403 for `completed`.

### 4. `schema.sql` failed on any fresh database (found by running it)
After Clinic Mail was added, the `CREATE EXTENSION btree_gist` line had been overwritten, and the
`staff_messages` table was defined before the `users` and `appointments` tables it references. A fresh
`python db.py init` failed with `relation "users" does not exist`, and the test suite could not start. It had
only worked because the real database already had those tables. *Fix:* restored the extension line and moved
the table after `appointments`.

### 5. Clinic Mail leaked patient names (found by testing as a provider)
See decision 10. *Fix:* visibility-scoped picker, an access check when linking, a scoped inbox join, and
5 new tests.

### 6. Connection-pool slot leak (found by simulating dropped connections)
See decision 9. A killed idle connection made the next request fail and left its pool slot stuck "in use"
(7 stuck slots after 13 drops). *Fix:* discard the dead connection and retry once. After the fix: 0 failed
requests and 0 stuck slots in the same test.

### 7. Chart.js script pointed at a website, not the library (found by reading the template)
`dashboard.html` loaded `https://jsdelivr.net`, a web page, so `Chart` was undefined and the no-show chart
could not draw. *AI miss:* the assistant's first review printed that URL in a scan and did not flag it; it
was only noticed when the full template was read. *Fix:* use
`https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js`. Confirmed working on the dashboard.

### 8. A misleading leak demonstration (AI output)
To show the Clinic Mail leak, the assistant first claimed the *Sent* list exposed patient names. The data was
loaded, but the template never printed it there. The assistant re-tested through the rendered pages and
corrected itself: the real leak paths were the compose picker and the recipient's inbox. *Lesson:* test what the
user can actually see, not only what a query returns.

### 9. Reply button and login error placement (found by using the pages)
See decisions 11 and 12.

### 10. Ambiguous edit instructions caused a duplicated line (AI output)
For the login fix the assistant gave a "before / after" snippet that included an existing line
(`<div class="login-split">`). Pasting it as a whole left that line twice and broke the layout (the page
squeezed into half the screen), and the second edit was missed, so errors showed nowhere. *Fix:* the assistant
reproduced the broken file, confirmed the effect, and gave the complete final file.

### 11. A test that only passed on some weekdays (AI output)
The dashboard test created appointments "1 day ago" and "2 days ago" and expected them in the same calendar
week. It passed on the day it was written and failed the next time it ran on a Tuesday, because the two dates
then fall in different weeks. Found by running the whole suite on deploy day. *Fix:* give `get_dashboard()` a
fixed `now` (a Wednesday in 2027) so the test never depends on the real date, and assert the exact chart
values. *Lesson:* a test that reads the clock can fail for no reason.

## What was verified, and how
The test suite, the seed, and a crawl of every page as all four demo users (no server errors) were run against
a local PostgreSQL 16. The reply flow and login page were checked in a headless browser.
[[After deployment, add: "The live Render site was tested as front desk and two providers on <date>."]]