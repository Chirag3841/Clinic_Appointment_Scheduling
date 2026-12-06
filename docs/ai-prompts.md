# AI prompts and outcomes

Tool: Claude (chat). [[Say honestly which tool or assistant wrote the Clinic Mail feature and the UI
redesign, if it was not Claude, and which parts you wrote or changed by hand.]]

## Prompts
1. **Project brief and strict rules** (roadmap + "use ONLY Flask, raw psycopg2, PostgreSQL, Jinja2, vanilla JS;
   enforce RBAC, state machine, overlap and search on the server; clear 400/403 messages; build only what I
   ask per session").
   *Result:* the assistant restated the rules and proposed six assumptions (pooler URL for IPv4, status CHECK,
   overlap rules, timestamptz, unique dismissals, who confirms). All accepted, with two clarifications.
2. **"All 6 assumptions look great" + two clarifications** (exclusion constraint must ignore archived and
   cancelled rows; precise provider and front-desk permissions) -> Session 1 delivered: schema, db helper,
   auth, seed.
3. **"Could you create the whole project in one go?"** -> Sessions 2 to 6 generated together: services,
   routes, templates, tests, docs, Render config.
4. **"Is it correct?"** with my uploaded project -> a review that found the problems listed below.
5. **"Reply button is not working in Clinic Mail"** -> inline reply form, plus tests and a browser check.
6. **"Something looks wrong on the login page"** -> the error banner placement bug, fixed and re-checked.
7. **"Give me each docs file that needs editing"** -> these documents.

## Bad AI output, and problems found by review, and how each was fixed
### 1. Silent failure while creating files (Session 1, AI output)
The assistant ran one shell command that used brace expansion (`mkdir -p a/{b,c}`) under `sh`, which does not
expand it. It created one folder literally named `{services,templates,static,tests,docs}`, failed to write six
files, and still printed "done". *Caught by:* listing the tree afterwards. *Fix:* removed the odd folder,
created directories one by one, rewrote the missing files. *Lesson:* check that files exist; "done" proved nothing.

### 2. Random seed data made the dashboard look broken (AI output)
`seed.py` first assigned statuses at random; the 8-week chart showed a 100% week beside many 0% weeks.
*Fix:* a fixed per-week status pattern (decision 7).

### 3. AI-written tests contradicted the spec (AI output)
Of 30 first-run tests, 2 failed, and both were wrong *tests*, not wrong app code: one expected front desk to be
able to mark an appointment completed (the brief did not allow that), the other expected a patient name on an
`open` slot. *Fix:* corrected the tests and added an explicit assertion that front desk gets 403 for `completed`.

### 4. `schema.sql` failed on any fresh database (found by running it)
After Clinic Mail was added, the `CREATE EXTENSION btree_gist` line had been overwritten, and the
`staff_messages` table was defined before the `users` and `appointments` tables it references. A fresh
`python db.py init` failed with `relation "users" does not exist`, and the test suite could not start. It had
only worked because the real database already had those tables. *Fix:* restored the extension line and moved
the table after `appointments`.

### 5. Clinic Mail leaked patient names (found by testing as a provider)
See decision 10. *Fix:* visibility-scoped picker, access check when linking, scoped inbox join, and 5 new tests.

### 6. Connection-pool slot leak (found by simulating dropped connections)
See decision 9. A killed idle connection made the next request fail and left its pool slot stuck "in use"
(7 stuck slots after 13 drops). *Fix:* discard the dead connection and retry once. After the fix: 0 failed
requests and 0 stuck slots in the same test.

### 7. Chart.js script pointed at a website, not the library (found by reading the template)
`dashboard.html` loaded `https://jsdelivr.net`, a web page, so `Chart` was undefined and the no-show chart
could not draw. *Note on AI miss:* the assistant's first review printed that URL in a scan and did not flag
it; it was only noticed when the full template was read. *Fix:* use
`https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js`. Confirmed working on the dashboard.

### 8. Reply button and login error placement (found by using the pages)
See decisions 11 and 12.

## What was verified, and how
The test suite (37 tests), the seed, and a crawl of every page as all four demo users (no server errors) were
run against a local PostgreSQL 16. The reply flow and login page were checked in a headless browser.
[[After deployment, add: "The live Render site was tested as front desk and two providers on <date>."]]