# Plan

Six sessions of about two hours each, as in the roadmap. "Actual" is for you to fill in honestly from your
own tracking. Nobody else knows how long you spent.

| Session | Scope | Planned | Actual | Notes |
|---|---|---|---|---|
| Pre-work | repo, Supabase, plan | 0.3h | [[__]] | |
| 1 | schema, auth, seed | 2h | [[__]] | Added overlap exclusion constraint, append-only trigger, CHECK constraints beyond the roadmap |
| 2 | slots, state machine, timeline | 2h | [[__]] | |
| 3 | care team, notes, search | 2h | [[__]] | |
| 4 | bulk, CSV, alerts | 2h | [[__]] | Added a second `1h` dismissal tier so reappearance is well-defined |
| 5 | dashboard, tests | 2h | [[__]] | Tests run in a throwaway schema so they never touch real data |
| 6 | deploy, docs, submission | 2h | [[__]] | |
| Extra | Clinic Mail (internal messages) | none | [[__]] | Not in the roadmap |
| Extra | UI redesign: login, sidebar, all pages | none | [[__]] | Not in the roadmap |
| Extra | review and bug-fix pass | none | [[__]] | See `ai-prompts.md` and `decisions.md` |

Total planned: 12.3h. Total actual: [[__]]h.

## What changed versus the plan
* Sessions 2 to 5 were built in one pass instead of one session at a time, then tested together.
* Clinic Mail and the UI redesign were added after the roadmap, so they cost time that was not budgeted.
* A review pass found and fixed several bugs (schema ordering, a patient-data leak through Clinic Mail,
  a connection-pool leak, a wrong Chart.js URL, a reply button that felt broken, a misplaced login
  error). Details are in `ai-prompts.md`.
* Added beyond the roadmap: tiered alert dismissal, DB-level backstops (CHECK constraints, trigger), CSV
  formula-injection guard, LIKE-wildcard escaping, scoped dashboard for providers.
* Deliberately NOT built: email/SMS reminders, patient-facing booking, CSRF tokens, password reset,
  rate limiting, multi-clinic support.

## Where the estimate was wrong
[[Write 2 or 3 honest sentences: which session took longer or shorter than planned, and why.]]