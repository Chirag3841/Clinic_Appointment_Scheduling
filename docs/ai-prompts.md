# AI prompts and outcomes

Tool: Claude (chat). These are the real prompts and outcomes from the build, summarised. Add your own
prompts and anything you changed by hand: this log should reflect YOUR process.

## Prompts
1. **Project brief and strict rules** (roadmap + "use ONLY Flask, raw psycopg2, PostgreSQL, Jinja2, vanilla JS;
   enforce RBAC, state machine, overlap and search on the server; clear 400/403 messages; build only what I
   ask per session").
   *Result:* the assistant restated the rules and proposed six assumptions (pooler URL for IPv4, status CHECK,
   overlap rules, timestamptz, unique dismissals, who confirms). All accepted, with two clarifications from me.
2. **"All 6 assumptions look great" + two clarifications** (exclusion constraint must ignore archived/cancelled
   rows; precise provider/front-desk permissions) -> **Session 1** delivered: schema, db helper, auth, seed.
3. **"Could u create whole project in one go?"** -> Sessions 2 to 6 generated together: services, routes,
   templates, tests, docs, Render config.

## Bad AI output and how it was fixed
### 1. Silent failure while creating files (Session 1)
The assistant ran one shell command that used brace expansion (`mkdir -p a/{b,c}`) under `sh`, which does not
expand it. It created one folder literally named `{services,templates,static,tests,docs}`, failed to write six
files, and still printed "done". *Caught by:* listing the tree afterwards. *Fix:* removed the odd folder,
created directories one by one, rewrote the missing files. *Lesson:* check that files exist; "done" proved nothing.

### 2. Random seed data made the dashboard look broken
`seed.py` first assigned statuses at random. The 8-week no-show chart showed a 100% week beside many 0% weeks.
*Fix:* a fixed per-week status pattern (see decision 7 in `decisions.md`).

### 3. AI-written tests contradicted the spec I gave
Of 30 first-run tests, 2 failed, and both were wrong *tests*, not wrong app code: one expected front desk to be
able to mark an appointment completed (my brief did not give front desk that), the other expected a patient name
on an `open` slot. *Fix:* corrected the tests to match the permission matrix, and added an explicit assertion
that front desk gets 403 for `completed`.

## What was verified, and how
The test-suite (30 tests) and the seed were run against a local PostgreSQL 16, not against Supabase or Render.
Deploying and checking the live URL is still a manual step.
