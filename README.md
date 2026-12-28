# Department Timetable Platform

A Django application that generates one validated weekly timetable per semester. It has separate
Administrator and Teacher interfaces. Scheduling uses Google OR-Tools CP-SAT (constraint programming).
No LLM or paid service is involved, and no API keys are needed.

> **Status: working local demo, not production-ready.** See "Before a real rollout" at the end.
> All data created by `seed_demo` is **synthetic**. IDs look like `DEMO-F001` and workload limits are labelled `DEMO DEFAULT`.
> The three `.xlsx` files in this folder are historical reference material. The app never modifies them.

## Requirements
- Python 3.12 (tested with 3.12.10 on Windows)
- Packages are listed in `requirements.txt` (Django 5.2, ortools 9.15.6755, psycopg 3, openpyxl)
- Database: PostgreSQL via `DATABASE_URL`, or a local SQLite file when it is unset.
  *Only SQLite has been exercised so far; PostgreSQL is supported by configuration but not yet tested.*

## Setup (commands as run on this machine, Git Bash on Windows)
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt      # Linux/macOS: .venv/bin/python
.venv/Scripts/python manage.py migrate
.venv/Scripts/python manage.py seed_demo                      # refuses to run if the demo semester already exists
```
To use PostgreSQL instead, set `DATABASE_URL=postgresql://user:pass@localhost:5432/timetable` before `migrate`.
For any non-local use, also set `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY=...` and `DJANGO_ALLOWED_HOSTS=...`.

## Run
You need two processes:
```bash
.venv/Scripts/python manage.py runserver            # web UI on http://127.0.0.1:8000/
.venv/Scripts/python manage.py run_worker           # background generation worker (Ctrl+C to stop)
# or process the queue once and exit:
.venv/Scripts/python manage.py run_worker --once
```
Demo logins (local only): `demo_admin` and `demo_t01` … `demo_t12`, password `demo-pass-2026`.

## Demo walkthrough
1. Sign in as **demo_t01** (DEMO-F001). Go to *My submissions → edit*. Add course lines (DMO301 theory for 3A and 3B,
   DMO301 lab for 3A/B1), tick any unavailable periods, then *Save draft* and *Submit for approval*. The page shows
   weekly totals and the official policy limits. Teachers cannot edit the curriculum, the limits, or their faculty ID.
2. Sign in as **demo_admin**. Open *Admin dashboard → DEMO-ODD-2026*. *Run preflight checks* will show that
   DEMO-F001's courses are not staffed yet. Open DEMO-F001's submission and press *Approve*, or *Return* with a reason.
3. Click **Generate timetable** once. The run is queued. The worker freezes the approved inputs, runs preflight,
   solves with CP-SAT, stores the candidate, and re-checks it with the independent validator.
4. On the run page, review the outcome, the soft-priority results, the validation result and the *Workload report by
   faculty ID*. Then use *Preview candidate timetables* (section / batch / faculty / room / lab views, printable).
5. Click **Publish**. Publishing is refused if validation failed, if the run has no solution, or if the approved
   inputs changed since generation (stale). Until a replacement is published, the previous published run stays live.
6. As a teacher, *My timetable* now shows your personal published timetable.

Master data is edited under **Setup** (`/setup/`, staff only). This covers semesters (mode, credit policy, solver
settings, soft-priority order), periods, sections and batches, elective groups, rooms, equipment, room bookings,
fixed events, courses, curriculum requirements (with staffing links and pinned sessions), workload policies, and
historical reference rows. Approving records stamps the acting admin as the approver.

## Tests
```bash
.venv/Scripts/python manage.py test timetable
```
Last run: **62 tests, all passing** (about 80 s, SQLite). The suites are:
- `test_engine_fixed.py`: exact counts and durations, labs that would span a break, section vs batch collision,
  same-batch lab collision, valid parallel B1/B2, co-teacher collision, lab capacity and equipment,
  bookings/fixed events/unavailability, one-minute overload, min/exact targets, daily and consecutive limits,
  reproducibility.
- `test_engine_auto.py`: eligibility pools, unavailable/ineligible faculty, exact-workload allocation, continuity,
  staff counts, infeasible exact target (no classes dropped), capacity shortfall, weighted credit, per-kind caps,
  other commitments.
- `test_jobs_publish.py`: queue + worker, no duplicate active runs, timeout, application error, preflight failure,
  proven infeasible with diagnostics, stale-worker recovery, corrupted and "lying solver" candidates rejected,
  stale or failed runs cannot replace the published version.
- `test_permissions_views.py`: anonymous/teacher/no-role access to every private URL and the JSON API, a forged
  cross-teacher edit, read-only faculty ID, agreement between all published views, the return-with-reason workflow.
- `test_e2e_demo.py`: the full demo flow through HTTP only.
- `test_historical.py`: workbook import is reference-only and never changes generation inputs.

## How scheduling works
- `engine/snapshot.py` builds a canonical, sorted JSON snapshot of **approved** inputs only, plus a SHA-256 hash.
  The snapshot is frozen on each run.
- `engine/preflight.py` reports blocking errors with actionable text. Examples: duplicates, missing staffing or
  policies, unapproved requirements, impossible durations, no compatible room, overloaded groups or faculty,
  conflicting fixed bookings, and exact workload mismatches (for example "over by 1 min").
- `engine/solver.py` expands each requirement into session instances and places each one exactly once on a valid
  (start, room) pair. FIXED mode reserves the assigned faculty. AUTO mode picks exactly `staff_count` instructors
  from the approved pool. Workload is checked in integer hundredths of a minute, so nothing is rounded.
  Soft priorities are solved **lexicographically** in the configured order
  (`preference › spread › gaps › rooms › balance`). Each stage's result becomes a hard bound for the next stage.
  Every session is a hard requirement, so no soft term can drop a class.
  Reproducibility mode uses 1 worker, a fixed seed and a deterministic time limit.
  Results are **not** guaranteed identical across OR-Tools versions or when wall-clock limits are hit.
- `engine/validator.py` re-checks every hard rule against the **stored** session rows and the snapshot.
  It does not import any solver code.
- Outcomes are kept distinct: Optimal, Feasible (not proven optimal), Proven infeasible (with relaxation-based
  *suggestions*), Timed out without a solution, Input failed preflight, and Application error.

## Historical workbooks
```bash
.venv/Scripts/python manage.py import_historical "Subject Allocation_ADSE_2026_2027 (ODD) (2).xlsx"
```
This command stores raw rows as reference only and flags uncertain ones (duplicates, merged cells, headings,
blank first column). An admin must map each row to an official faculty ID by hand under
*Setup → Historical reference rows*. Rows are **never** used by generation, and historical slots are not treated
as fixed. It has not been run on the real workbooks; the demo database contains synthetic data only.

## Before a real rollout (decisions and data still needed)
- **Official faculty IDs** and accounts, entered by an administrator. None are invented here.
- **Official workload policy** per faculty member: min/max/exact weekly minutes, per-kind caps, daily and
  consecutive limits, other commitments. Also whether workload credit differs from teaching time (`WEIGHTED`
  percentages) and how co-taught sessions are credited (currently full credit to each instructor).
- **Approved curriculum**: sessions per week, minutes per session, room type, equipment, staffing count, and
  continuity for every course, section and batch.
- **Bell schedule, working days and break rules**. Also whether labs have day restrictions (not modelled yet).
- **Room inventory**: capacities, equipment, and cross-department bookings.
- **Elective baskets**: parallel electives where students split by choice are not modelled. An elective group
  blocks every member section/batch.
- **Multiple concurrent semester records** share rooms and faculty but are scheduled independently. Coordinate
  them with room bookings and fixed events, or model them as one semester record.
- **Deployment**: PostgreSQL verification, HTTPS, a production WSGI server, a supervised worker process, backups,
  and SSO/password policy. None of this has been done.

## Hosted test environment (GitHub Codespaces)
GitHub Pages cannot run Django, so testing in the cloud uses a Codespace (private to your GitHub account):
1. On the repo page: **Code → Codespaces → Create codespace on main**.
2. Wait for setup (installs packages, migrates, seeds the **synthetic** demo data, starts the server and worker).
3. Open the **Ports** tab and open port **8000** (keep visibility *Private*).
4. Sign in as `demo_admin` or `demo_t01` with password `demo-pass-2026`.
Do not put real faculty data in a Codespace. Config lives in `.devcontainer/`. This setup has not yet been run on GitHub.

## Creating a real timetable
See **[TIMETABLE_GUIDE.md](TIMETABLE_GUIDE.md)** for the full step-by-step guide from an empty system to a published semester timetable. `seed_demo` can reload synthetic demo data at any time.
