# AI prompts and outcomes

Tools: Claude (chat) for initial architecture, code generation, and review; Gemini (chat) for final alignment checks, provider-dropdown scoping, and doc polish. The prompts below are the ones I sent, in chronological order, grouped by what I was trying to do.

## 1. Planning and ground rules
**Prompt 1.** I pasted my 12-hour roadmap (sessions, files, folder tree) followed by:
> You are helping me build a Clinic Appointment Scheduling web app using ONLY:
> - Backend: Python (Flask) + raw SQL with psycopg2 (NO SQLAlchemy, NO ORM)
> - Database: PostgreSQL (Supabase)
> - Frontend: Server-rendered Jinja2 HTML templates, minimal CSS, Vanilla JS, and Chart.js via CDN (NO React, NO Next.js, NO TypeScript, NO build tools)
>
> Strict rules:
> 1. All RBAC (`front_desk` vs `provider`), status transitions, overlap checks, and search/filter/sort/pagination MUST be enforced on the server in Python/SQL, never only in the UI.
> 2. Keep code simple, readable, and modular (`app.py`, `db.py`, `services/`, `templates/`).
> 3. Do not skip error messages: illegal actions must return clear 400/403 messages explaining why.
> 4. Build only what I ask for in each session so I can test and commit incrementally.

*Outcome:* The assistant confirmed the stack constraints and proposed six foundational design assumptions covering the Supabase IPv4 pooler URL, `status` `CHECK` values, GiST overlap rules, `TIMESTAMPTZ` storage, unique alert dismissals, and role-based confirmation permissions.

**Prompt 2.**
> All 6 assumptions look great, with two clarifications:
> - For #3 (Postgres exclusion constraint): make sure it only applies `WHERE archived_at IS NULL AND status != 'cancelled'`, so archived or cancelled slots don't block rebooking that time.
> - For #6 (permissions): yes, front-desk can confirm, cancel, check in, or mark no-show on any appointment; providers can move their own appointments through `confirmed -> checked_in -> completed` and `confirmed -> no_show`, but cannot confirm, cancel, or reassign appointments.
>
> Go ahead and start Session 1.

*Outcome:* Generated the Session 1 foundation (`schema.sql`, `db.py`, `services/auth.py`, and `seed.py`), which I verified locally against PostgreSQL before writing any feature routes.

## 2. Generating the rest of the code
**Prompt 3.**
> Session 1 (`schema.sql`, `db.py`, auth, and `seed.py`) is tested and working locally on Postgres. Now that the schema and RBAC rules are locked in, let's scaffold Sessions 2 through 6 together (services, routes, templates, initial tests, docs, and Render config) so I can test the full flow end-to-end.

*Outcome:* Scaffolded Sessions 2 through 6 (services, routes, Jinja2 templates, initial tests, docs, and Render config) against the locked Session 1 schema. Running the initial 30-test suite immediately surfaced faulty AI test assumptions and edge-case bugs, driving the audit fixes below and expanding coverage to 55 passing tests.

## 3. Running and deploying
**Prompt 4.**
> Give me the exact steps to run this locally in VS Code—including the `.env` variables, Supabase IPv4 pooler setup, and any common Postgres connection gotchas.

*Outcome:* Produced a local VS Code runbook covering environment setup, `.env` variables, Supabase IPv4 Session Pooler configuration, and a database troubleshooting reference.

## 4. Reviewing and checking
**Prompt 5** (with my project zip uploaded).
> I've uploaded the current project zip. Can you review it carefully for any bugs—especially around `schema.sql` initialization, RBAC enforcement, connection pooling, or broken template and CDN links?

*Outcome:* Identified four high-impact defects—broken fresh-database initialization in `schema.sql`, cross-provider patient visibility leaks in Clinic Mail, connection-pool slot leaks on idle disconnects, and an invalid Chart.js CDN URL (detailed in items 4–7 below).

**Prompt 6** (pasting the output of a checker script I ran).
> Here's the output from my role-crawl check script. Does everything look solid across all roles, or are there still edge cases, broken routes, or missing requirements we haven't covered?

*Outcome:* Completed a full route-and-role verification pass confirming zero `500` server errors across all four staff roles, alongside a check of test coverage, repository state, and documentation completeness.

**Prompt 7** (with the real assignment brief and the SUBMISSION template).
> I'm attaching the assignment brief and the `SUBMISSION.md` template. Can you compare my current project and docs against all 10 goals and the submission criteria to see if anything is missing or formatted wrong?

*Outcome:* Generated an alignment audit against the assignment brief that uncovered two missing requirements (clinical visit notes and a bulk-slot creation cap), a `SUBMISSION.md` formatting mismatch, and unanswered design questions in `docs/`—all subsequently implemented and verified.

## 5. Fixing bugs I found in use
**Prompt 8.**
> Most things are working well now, but in Clinic Mail the Reply button feels broken—it just reloads into an empty compose page without thread context. Let's switch it to an inline reply box on the thread page and add tests for it.

*Outcome:* Confirmed that while the backend route saved replies, the UI reloaded into a blank compose view; replaced it with an inline reply form on the thread page, backed by regression tests and a headless-browser check.

**Prompt 9.**
> Can you paste the updated HTML files directly here instead of zipping them? It's much easier to review and copy the changes.

*Outcome:* Returned the updated template files directly as standalone code blocks in chat, making line-by-line diff review and local application straightforward.

**Prompt 10** (with screenshots).
> The dashboard counts and inner pages look good now (screenshots attached), but something feels off on the login page—the error banner renders above the split layout and pushes the page into scrolling. Let's move the flash error inside the login card itself.

*Outcome:* Diagnosed that global flash messages rendered above the split-screen container and forced vertical scrolling on login errors; resolved by scoping flash alerts inside the login form panel.

**Prompt 11 to 13** (short follow-ups while applying that fix).
> Just checking—was that flash-block change only needed in `base.html`, or do we need to touch `login.html` too?
>
> Share the exact lines to update in `login.html` as well.
>
> Actually, just give me the complete `login.html` file so I don't accidentally duplicate any wrapper divs while pasting.

*Outcome:* Clarified the template block inheritance between `base.html` and `login.html` and delivered the complete `login.html` file cleanly, eliminating duplicate wrapper elements (see item 10 below).

## 6. UI, diagrams and documentation
**Prompt 14.**
> Can you clean up the UI across `base.html`, `login.html`, and `static/style.css`? Let's keep it crisp and professional—mostly black and white, with a split-screen login page and clean sidebar navigation.

*Outcome:* Implemented the sidebar navigation, split-screen login layout, and monochrome styling, iterating across `base.html`, `login.html`, and `static/style.css` until spacing and contrast were consistent.

**Prompt 15.**
> Can you put together a system architecture diagram showing how the browser, Flask routes and services, connection pool, and Postgres constraints fit together? Also, let me know if anything critical is still missing or if we should stick to hardening what we have.

*Outcome:* Produced the end-to-end system architecture diagram and validated prioritizing invariant hardening and test coverage over adding out-of-scope features.

**Prompt 16.**
> Let's go through the docs we need to update one file at a time so everything aligns with the brief.

*Outcome:* Mapped out the full documentation checklist file by file; following **Prompt 17** (*"Sounds good, let's start with `SUBMISSION.md` and `README.md` first."*), drafted `SUBMISSION.md` to match the required evaluation template and expanded `README.md` and `docs/` with concrete trade-offs and verification details.

## Bad AI output, and problems found by review, and how each was fixed
### 1. Silent failure while creating files (AI output)
The assistant ran one shell command that used brace expansion (`mkdir -p a/{b,c}`) under `sh`, which does not expand it. It created one folder literally named `{services,templates,static,tests,docs}`, failed to write six files, and still printed "done". *Caught by:* listing the tree afterwards. *Fix:* removed the odd folder, created directories one by one, rewrote the missing files. *Lesson:* check that files exist; "done" proved nothing.

### 2. Random seed data made the dashboard look broken (AI output)
`seed.py` first assigned statuses at random; the 8-week chart showed a 100% week beside many 0% weeks. *Fix:* a fixed per-week status pattern (decision 7).

### 3. AI-written tests contradicted the spec (AI output)
Of 30 first-run tests, 2 failed, and both were wrong *tests*, not wrong app code: one expected front desk to be able to mark an appointment completed (my permission rules did not allow that), the other expected a patient name on an `open` slot. *Fix:* corrected the tests and added an assertion that front desk gets 403 for `completed`.

### 4. `schema.sql` failed on any fresh database (found by running it)
After Clinic Mail was added, the `CREATE EXTENSION btree_gist` line had been overwritten, and the `staff_messages` table was defined before the `users` and `appointments` tables it references. A fresh `python db.py init` failed with `relation "users" does not exist`, and the test suite could not start. It had only worked because the real database already had those tables. *Fix:* restored the extension line and moved the table after `appointments`.

### 5. Clinic Mail leaked patient names (found by testing as a provider)
See decision 10. *Fix:* visibility-scoped picker, an access check when linking, a scoped inbox join, and 5 new tests.

### 6. Connection-pool slot leak (found by simulating dropped connections)
See decision 9. A killed idle connection made the next request fail and left its pool slot stuck "in use" (7 stuck slots after 13 drops). *Fix:* discard the dead connection and retry once. After the fix: 0 failed requests and 0 stuck slots in the same test.

### 7. Chart.js script pointed at a website, not the library (found by reading the template)
`dashboard.html` loaded `https://jsdelivr.net`, a web page, so `Chart` was undefined and the no-show chart could not draw. *AI miss:* the assistant's first review printed that URL in a scan and did not flag it; it was only noticed when the full template was read. *Fix:* use `https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js`. Confirmed working on the dashboard.

### 8. A misleading leak demonstration (AI output)
To show the Clinic Mail leak, the assistant first claimed the *Sent* list exposed patient names. The data was loaded, but the template never printed it there. The assistant re-tested through the rendered pages and corrected itself: the real leak paths were the compose picker and the recipient's inbox. *Lesson:* test what the user can actually see, not only what a query returns.

### 9. Reply button and login error placement (found by using the pages)
See decisions 11 and 12.

### 10. Ambiguous edit instructions caused a duplicated line (AI output)
For the login fix the assistant gave a "before / after" snippet that included an existing line (`<div class="login-split">`). Pasting it as a whole left that line twice and broke the layout (the page squeezed into half the screen), and the second edit was missed, so errors showed nowhere. *Fix:* the assistant reproduced the broken file, confirmed the effect, and gave the complete final file.

### 11. A test that only passed on some weekdays (AI output)
The dashboard test created appointments "1 day ago" and "2 days ago" and expected them in the same calendar week. It passed on the day it was written and failed the next time it ran on a Tuesday, because the two dates then fall in different weeks. Found by running the whole suite on deploy day. *Fix:* give `get_dashboard()` a fixed `now` (a Wednesday in 2027) so the test never depends on the real date, and assert the exact chart values. *Lesson:* a test that reads the clock can fail for no reason.

## What was verified, and how
The full 55-test suite (`python -m unittest tests.test_invariants -v`), the seed, and a crawl of every page as all four demo users (no server errors) were run against a local PostgreSQL 16. The reply flow and login page were checked in a headless browser. The live Render site was tested as front desk and two providers on December 10, 2026.