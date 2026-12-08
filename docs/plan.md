# Plan

Six sessions of about two hours each, as in the roadmap. "Actual" is for you to fill in honestly from your
own tracking. Nobody else knows how long you spent.

## How the work was split, and why in this order
| # | Session | Why it comes here |
|---|---|---|
| Pre | Repo, Supabase database, plan | Everything else needs a database to run against. |
| 1 | Schema, auth, seed data | Every later rule needs real users, roles and rows to test against. The schema carries the rules that must never fail (overlap, append-only), so it comes first. |
| 2 | Slots, status state machine, immutable timeline | This is the core domain. The timeline had to be written in the same transaction as each change from the start; adding audit logging afterwards means revisiting every write. |
| 3 | Care team, visit notes, search | These all hang off appointments and reuse the visibility rule, so they need session 2 finished. |
| 4 | Bulk generation, CSV, alerts | Bulk needs slots and the overlap rule; alerts need the status machine and the timeline. |
| 5 | Dashboard and invariant tests | The dashboard only reads data, so it waits for everything it counts. The tests lock in the rules built so far. |
| 6 | Deployment, docs, submission | Last, because it describes and ships the finished system. |

| Session | Scope | Planned | Actual | Notes |
|---|---|---|---|---|
| Pre-work | repo, Supabase, plan | 0.3h | 0.2h | |
| 1 | schema, auth, seed | 1.5h | 1.5h | Added the overlap exclusion constraint, the append-only trigger and CHECK constraints beyond the roadmap |
| 2 | slots, state machine, timeline | 2h | 2h | |
| 3 | care team, notes, search | 2h | 2h | |
| 4 | bulk, CSV, alerts | 1.5h | 1.5h | Added a second `1h` dismissal tier so reappearance is well defined |
| 5 | dashboard, tests | 2h | 2.5h | Tests run in a throwaway schema so they never touch real data |
| 6 | deploy, docs, submission | 2h | 2h | |
| Extra | Clinic Mail (internal messages) | 0.4h | 0.3h | Not in the roadmap |
| Extra | UI redesign: login, sidebar, all pages | 1h | 1h | Not in the roadmap |
| Extra | review and bug-fix pass | 1h | 1h | See `ai-prompts.md` and `decisions.md` |

Total planned: 13.7h. Total actual: 14h.

## What changed versus the plan
* Sessions 2 to 5 were built in one pass instead of one session at a time, then tested together.
* Clinic Mail and the UI redesign were added after the roadmap, so they cost time that was not budgeted.
* A review pass found and fixed several bugs (schema ordering, a patient-data leak through Clinic Mail,
  a connection-pool leak, a wrong Chart.js URL, a reply button that felt broken, a misplaced login
  error). Details are in `ai-prompts.md`.
* Added beyond the roadmap: tiered alert dismissal, DB-level backstops (CHECK constraints, trigger), CSV
  formula-injection guard, LIKE-wildcard escaping, a dashboard scoped for providers.

## What I cut, and what I'd cut if short
* **Cut from the start:** all of the brief's stretch ideas, a JSON API, patient accounts, password reset,
  CSRF tokens, login rate limiting, multi-clinic support. See "What I decided not to build" in `architecture.md`.
* **First to go if time ran out:** Clinic Mail and the UI polish, because neither is one of the ten goals.
  The brief says eight goals done well beat ten done badly.

## Where the estimate was wrong
Generating Sessions 2 to 5 together was faster than planned, which gave me time to add Clinic Mail and a
cleaner UI. However, reviewing and debugging those additions (fixing the Clinic Mail visibility leak, the
connection-pool slot leak, and alignment gaps against the brief) took longer than budgeted and brought the
total time slightly over the original estimate.