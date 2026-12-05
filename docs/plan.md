# Plan

Six sessions of about two hours each. "Actual" is for YOU to fill in honestly from your own tracking:
I have no way to know how long you spent.

| Session | Scope | Planned | Actual | Notes |
|---|---|---|---|---|
| Pre-work | repo, Supabase, plan | 0.3h | ____ | |
| 1 | schema, auth, seed | 2h | ____ | Added overlap exclusion constraint, append-only trigger, CHECK constraints beyond the roadmap |
| 2 | slots, state machine, timeline | 2h | ____ | |
| 3 | care team, notes, search | 2h | ____ | |
| 4 | bulk, CSV, alerts | 2h | ____ | Added a second `1h` dismissal tier so reappearance is well-defined |
| 5 | dashboard, tests | 2h | ____ | Tests run in a throwaway schema so they never touch real data |
| 6 | deploy, docs, submission | 2h | ____ | |

## Scope decisions made along the way
* Sessions 2 to 5 were generated in one pass instead of one session at a time, then tested together.
* Added beyond the roadmap: tiered alert dismissal, DB-level backstops (CHECK constraints, trigger),
  CSV formula-injection guard, LIKE-wildcard escaping, scoped dashboard for providers.
* Deliberately NOT built: email/SMS reminders, patient-facing booking, CSRF tokens, password reset,
  rate limiting, multi-clinic support.
