# Department Timetable Platform — PLAN

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done and verified (checks actually run).

## 0. Repository inspection (2026-12-14)
- Folder contained only three Excel workbooks (historical lab timetable, subject allocation, a derived
  workload analysis). No code, no git repo. Workbooks are **kept untouched** and treated as historical
  reference only — never as fixed slots and never as a source of official faculty IDs.
- Python 3.12.10 available. Django / OR-Tools / psycopg were not installed → installed into a local `.venv`.
- **PostgreSQL is not installed on this machine.** The app reads `DATABASE_URL` (PostgreSQL supported via
  psycopg 3); when unset it falls back to a local SQLite file `db.sqlite3`. All local checks in this plan
  were executed on SQLite. Running on PostgreSQL is supported by configuration but **not yet verified**.

## 1. Architecture
- Django 5.2, server-rendered templates, no JS framework, no external CDN, no paid/AI services.
- One Django project `config/` and one app `timetable/` split into modules:
  - `models.py` — master data, curriculum, submissions, policies, runs, scheduled sessions, audit.
  - `engine/snapshot.py` — builds a canonical, sorted, frozen JSON snapshot of *approved* inputs + SHA-256 hash.
  - `engine/preflight.py` — input validation before solving (errors block, warnings inform).
  - `engine/solver.py` — CP-SAT model (fixed-assignment and automatic-allocation modes), lexicographic soft objectives.
  - `engine/validator.py` — **independent** checker; reads persisted `ScheduledSession` rows + snapshot; does not import solver code.
  - `engine/diagnostics.py` — infeasibility suggestions via constraint-family relaxation (labelled as suggestions).
  - `jobs.py` — durable DB-backed job queue; `manage.py run_worker` processes runs outside the request thread.
  - `views_admin.py`, `views_teacher.py`, `views_common.py` (timetable grids + JSON API), `permissions.py`.
- Master-data CRUD uses the Django admin site (staff only) relabelled "Setup"; scheduled sessions and runs are read-only there.
- Workflow screens (review, preflight, generate, run status, diagnostics, workload report, preview/publish,
  audit, timetables) are custom views.

## 2. Data model (summary)
| Model | Purpose |
|---|---|
| `Faculty` | official `faculty_id` (admin-entered, unique, read-only to teacher), name, dept, linked `User` |
| `Semester` | code, mode (`FIXED`/`AUTO`), working days, credit policy, solver settings, objective order, `published_run` |
| `Period` | per-semester period number + start/end (minutes). Contiguity = `end == next.start`; any gap is a break |
| `Section`, `Batch` | student groups. Batches of one section are disjoint partitions (validated: Σ batch strength ≤ section strength) |
| `ElectiveGroup` | cross-section student group; members = sections and/or batches; blocks every member unit |
| `Room`, `Equipment` | kind, capacity, equipment set |
| `ResourceBooking` | room blocked (shared / cross-department bookings) |
| `FixedEvent` | institutional events / fixed commitments blocking all, sections, batches, faculty, rooms; optional workload credit |
| `Course` | catalog |
| `CurriculumRequirement` | **official demand**: course, kind (THEORY/LAB/TUTORIAL), target (section/batch/elective), sessions/week, minutes/session, room kind, equipment, staff count, priority, preferred band, continuity, approval |
| `StaffingLink` | requirement↔faculty, role `ASSIGNED` (fixed mode) or `ELIGIBLE` (auto pool), approved by/at, source |
| `PinnedSession` | optional fixed placement of one session instance |
| `WorkloadPolicy` | per faculty+semester integer minutes: min, max, exact, theory/lab/tutorial max, daily max, consecutive max, other commitments |
| `TeacherSubmission`, `SubmissionLine`, `SubmissionUnavailability` | teacher drafts/submissions; states DRAFT/SUBMITTED/RETURNED/APPROVED |
| `GenerationRun` | queued/running/completed/failed; outcome; frozen snapshot + hash; settings; solver version; validation report; who generated/published |
| `ScheduledSession` (+faculty M2M) | the single schedule record source for every view |
| `AuditLog` | actor, action, semester, detail |

Student-collision model: *atomic units* = batches (or the section itself if it has no batches). A section
class occupies all its units; a batch class only its unit; an elective occupies all member units.

## 3. Constraint definitions
Time grid: day `d` ∈ working days, period `p`. A session of `m` minutes may start at `(d,p)` iff periods
`p..p+k-1` are contiguous (no break) and their minutes sum to **exactly** `m`.

Hard (solver and independent validator both enforce):
- H1 each requirement gets exactly `sessions_per_week` instances, each exactly `minutes_per_session`, contiguous, in one day.
- H2 no overlap per atomic student unit (section blocks all its batches; electives block all members).
- H3 no overlap per room; room booked once even when co-taught.
- H4 no overlap per faculty (all instructors of a co-taught session are occupied).
- H5 room kind, capacity ≥ target strength, required equipment ⊆ room equipment, allowed-room list.
- H6 faculty approved unavailability, room bookings, fixed events (all/section/batch/faculty/room).
- H7 staffing: FIXED → all assigned faculty teach every session; AUTO → exactly `staff_count` faculty from the
  approved eligible pool; continuity → same faculty for all sessions of the requirement.
- H8 workload (integer minutes, credit policy applied, co-taught sessions credit each instructor): min ≤ total ≤ max,
  exact target = equality, separate theory/lab/tutorial caps, daily max, max consecutive teaching minutes.
- H9 pinned sessions placed as pinned.

Soft (lexicographic in the configured order; each stage optimised then frozen as a bound for the next):
`preference` (priority-weighted preferred time band misses) → `spread` (same-day repeats) →
`gaps` (student-unit block transitions) → `rooms` (distinct rooms per requirement) → `balance` (max daily load per unit).
Because all sessions are hard-required, no soft term can ever drop a lower-priority class.

Credit policy: `ACTUAL` (default demo: credit = scheduled minutes) or `WEIGHTED` (integer percent per kind;
compared exactly in hundredths of a minute — no floating point, no rounding).

## 4. Assumptions & demo defaults (clearly labelled, all configurable)
- **DEMO DEFAULT** workload policy values in seed data (e.g. 240–720 min/week) are synthetic, not official.
- **DEMO DEFAULT** periods: 09:00–11:00 (2×60), break, 11:15–13:15 (2×60), lunch, 14:00–16:00 (2×60), Mon–Fri.
- All faculty IDs in seed data are `DEMO-F###` and synthetic. No real faculty data is used.
- `Semester.require_approved_submission` (default on): staffed faculty must have an approved submission.
- Teacher proposals never alter curriculum: session-count/duration mismatches are shown as discrepancies; curriculum wins.
- Fixed events are weekly recurring; date-specific holidays are out of scope for a weekly template.
- Electives in a "parallel basket" (students split by choice) are not modelled; an elective group blocks all member units.
- Teachers may view published section/room timetables (non-private) and only their own faculty timetable/submission.

## 5. Milestones / task checklist (dependencies in brackets)
- [x] T1 Scaffold: venv, settings (DATABASE_URL/SQLite), auth, roles, models, migrations, synthetic seed. []
- [x] T2 Setup screens (Django admin "Setup"), teacher submission forms, admin review approve/return. [T1]
- [x] T3 Snapshot + hash, preflight, CP-SAT fixed mode, independent validator + tests. [T2]
- [x] T4 Automatic allocation, strict workload accounting (credit policy, kind caps, daily/consecutive), tests. [T3]
- [x] T5 Durable jobs + worker, statuses, diagnostics, preview/publish, staleness check, audit, timetable views, JSON API. [T4]
- [x] T5b Historical workbook import as reference-only rows with explicit mapping (workbooks are present). [T1]
- [x] T6 End-to-end demo run, full test suite, README with real commands. [T5]

## 6. Test plan (mapped to acceptance tests) — all listed tests were run and pass
| Acceptance item | Test(s) |
|---|---|
| Teacher submits, admin approves, one-click generate, no manual slots | `test_e2e_demo` |
| Exact counts/durations; mismatched session count | `ExactCountsAndDurations.*`, `test_deleted_session_detected…` |
| One-minute overload; min / exact targets | `FixedWorkload.*`, `CreditPolicy.test_weighted…` |
| Full-section vs batch, same-batch lab, parallel B1/B2, co-teacher, lab capacity/equipment | `StudentGroupCollisions.*`, `RoomsAndEquipment.*` |
| Automatic allocation with eligibility + exact workload; infeasible reported, nothing dropped | `AutoAllocation.*`, `InfeasibleIsReportedNotRelaxed.*`, `test_solver_proven_infeasible_run` |
| Corrupted candidate rejected; timeout status; failed/stale/invalid runs cannot replace published | `PublishSafety.*`, `JobLifecycle.*` |
| Role permissions incl. direct URL/API; views agree; private submissions | `test_permissions_views` |
| Historical workbook reference-only | `test_historical` |

## 7. Progress log
(updated after each task with checks actually run)
- T1 (verified): `manage.py check` clean; `makemigrations`/`migrate` applied on SQLite; `seed_demo` created the
  synthetic semester (66 session instances, 12 DEMO faculty). Fix applied: model field `settings` shadowed Django settings.
- T2 (smoke-verified via Django test client; formal tests in T3–T5): admin pages, review page, preflight page,
  setup site, teacher dashboard/submission/timetable render 200; teacher gets 403 on /manage/, candidate preview,
  another faculty's timetable.
- T3 engine smoke: preflight blocked on DEMO-F001's missing staffing (STAFF_FIXED + WORKLOAD_MIN); after their
  submission was approved, CP-SAT returned FEASIBLE (66 sessions, 30 s limit) and the independent validator passed.
  Fix applied: SQLite "database is locked" between heartbeat thread and session persistence → `transaction_mode=IMMEDIATE`.
- T3 tests: `test_engine_fixed` 23/23 pass. Mutation check: disabling the solver's workload-max and faculty
  no-overlap constraints made 3 tests fail (restored afterwards), so the tests do detect broken constraints.
- T4 tests: `test_engine_auto` 11/11 pass. **Bug found and fixed**: preflight's `staffed` defaultdict gained keys on
  read, so unstaffed faculty were counted as AUTO capacity; it is now a plain dict.
- T5 tests: `test_jobs_publish` 17/17 and `test_permissions_views` 9/9 pass. (A test bug was fixed: rooms are
  institution-wide, so sub-worlds in one test method shared rooms.)
- T5b: `test_historical` 1/1 pass. The importer was **not** run on the real workbooks.
- T6: full suite `manage.py test timetable` → **62 tests OK** (~80 s, SQLite). Live check with real processes:
  fresh DB → `seed_demo` → `runserver` → HTTP login/approve/generate → separate `run_worker` process → run #1
  (queued before approval) FAILED/INPUT_INVALID, run #2 COMPLETED/FEASIBLE, validation passed, published over HTTP,
  JSON API returned 19 sessions for section 3A (= 13 theory + 2 batches × 3). Database then reset to a clean seed.

## 8. Remaining work / not verified
- PostgreSQL: configured, **not tested** (not installed here).
- Real official data and policies (see README "Before a real rollout").
- Not modelled: elective baskets (parallel split electives), lab day restrictions, date-specific holidays,
  cross-semester-record room/faculty coordination (use bookings/fixed events), per-kind *minimum* limits.
- Infeasibility diagnostics are relaxation-based suggestions, not minimal conflict proofs.
- Large-department performance not benchmarked (demo: 66 sessions, feasible within 20–30 s; lexicographic stages
  often stop at FEASIBLE rather than proven OPTIMAL within the time limit).
- No production deployment hardening (HTTPS, WSGI server, process supervision, backups, SSO).
