# How to create a timetable for an entire semester

This guide takes you from an **empty system** to a **published, validated weekly timetable**.
It follows the screens of this application exactly. Follow the parts in order. Every part ends with a check so you
know it worked before moving on.

> **Important:** the application never invents data. Faculty IDs, workload limits, curriculum counts and room
> details must come from you. If a real college policy is not known, enter nothing or label it clearly
> (for example `DEMO DEFAULT`) so it can be corrected later.

---

## 0. Start the application

Open two terminals in the project folder.

```bash
# Terminal 1: the website
.venv/Scripts/python manage.py runserver

# Terminal 2: the background worker (generation will NOT run without it)
.venv/Scripts/python manage.py run_worker
```

Open **http://127.0.0.1:8000/** and sign in as the administrator (`demo_admin`).
**First, change that password:** `.venv/Scripts/python manage.py changepassword demo_admin`.
To create your own administrator, run `.venv/Scripts/python manage.py createsuperuser`.

Where things are:

| Area | Where | What it is for |
|---|---|---|
| **Dashboard / Semester workspace / Preflight / Generation runs / Timetables / Audit** | Sidebar, *Overview* | The daily workflow: review, check, generate, publish |
| **Curriculum, Faculty, Workload policies, Rooms & labs, All master data** | Sidebar, *Setup* (`/setup/`) | Entering all the data |

---

## 1. Collect your data first (checklist)

Gather these *before* you start typing. Missing items are the usual cause of preflight errors.

- [ ] **Semester**: name, working days, the daily period grid (start and end time of every period, and where the breaks are)
- [ ] **Student groups**: every section with its strength, and how each section splits into lab batches (with batch strengths)
- [ ] **Rooms**: every classroom, seminar room and lab with its capacity, plus any equipment a course needs (PCs, GPUs…)
- [ ] **Courses**: course code and title
- [ ] **Official curriculum**: for each course component (theory, lab, tutorial) and each section or batch:
  sessions per week, minutes per session, room type, equipment needed, how many teachers must be present
- [ ] **Faculty**: **official faculty ID**, name, and a login if they will use the teacher screens
- [ ] **Workload policy** for each teacher: minimum, maximum (and exact, if policy sets one) weekly minutes. Optionally per-type caps and daily or consecutive limits
- [ ] **Who teaches what** (Fixed mode) or **who is eligible** for each course (Automatic mode)
- [ ] **Blocked time**: assemblies, committee hours, rooms booked by other departments

**Convert hours to minutes** (the system stores only whole minutes):
16 h = **960 min** · 1 h 15 min = **75 min** · period 09:00–10:00 = start **540**, end **600**
(minutes after midnight = hours × 60 + minutes).

---

## 2. Choose the staffing mode

| Mode | Use it when | You provide |
|---|---|---|
| **Fixed teaching assignments** | The department already knows who teaches each course | An approved *Assigned* teacher on every requirement |
| **Automatic faculty allocation** | You want the solver to pick teachers while respecting workload | An approved *Eligible* pool per requirement (at least as many people as the staff count) |

You set this on the semester (Part 4). You can change it later and regenerate.

---

## 3. Enter the master data (in this order)

All of these are under **Setup** (`/setup/`). Use the **Add** buttons. Entering things in this order means
each dropdown already has what it needs.

### 3.1 Equipment (`Setup → Equipment`)
One row per kind of kit that a course can require, e.g. `PC` / "Workstations", `GPU` / "GPU workstations". Skip if no course needs special equipment.

### 3.2 Rooms and labs (`Setup → Rooms`)
| Field | Meaning |
|---|---|
| Code | Unique, e.g. `CR-101`, `LAB-3` |
| Kind | **Classroom**, **Lab** or **Seminar / tutorial room** |
| Capacity | Seats available |
| Equipment | Tick what the room has |
| Active | Untick to take a room out of use |

A class is only placed in a room of the **right kind**, with **capacity ≥ the group size** and **all required equipment**.
A lab for a 30-student batch needs a lab with capacity ≥ 30, not the whole section.

### 3.3 Courses (`Setup → Courses`)
Code and title for every course taught this semester. A course code can be reused by several sections.

### 3.4 Faculty (`Setup → Faculty`)
| Field | Notes |
|---|---|
| Faculty ID | The **official** ID, exactly as the college records it. Must be unique. |
| Name, Department | |
| User | The login linked to this person (see below). Leave empty if they will not sign in. |
| Active | Untick for people who left or are on leave |

**Teacher logins:** to let a teacher use the teacher screens, first create an account at `Setup → Users → Add`
(username and password only; **do not** tick *staff*), then choose that user in the faculty record. A teacher only
ever sees their own data. Without a linked login, an administrator can still schedule that person.

### 3.5 Semester and time grid (`Setup → Semesters → Add`)
| Field | Notes |
|---|---|
| Code, Name, Department | e.g. `ODD-2026-27` |
| Working days | Comma separated, **0 = Monday … 6 = Sunday**. Mon–Fri is `0,1,2,3,4` |
| Mode | Fixed or Automatic (Part 2) |
| Credit policy | **Actual minutes** (default): a 120-min lab counts 120 min. **Weighted**: minutes × a percentage per type |
| Require approved submission | Tick if every staffed teacher must submit availability and have it approved first. Untick for a quick first run |
| Soft-priority order | Default `preference,spread,gaps,rooms,balance` (highest first) |
| Time limit, seed, reproducible | Defaults are fine (see Part 7 for large departments) |

In the **Periods** table at the bottom, add **one row per period**. The table sits below the other fields, so scroll down.
Example grid (all one hour; the gaps are the break and lunch):

| No. | Start | End | Band |
|---|---|---|---|
| 1 | 540 | 600 | Morning |
| 2 | 600 | 660 | Morning |
| 3 | 675 | 735 | Morning |
| 4 | 735 | 795 | Morning |
| 5 | 840 | 900 | Afternoon |
| 6 | 900 | 960 | Afternoon |

> **How breaks work:** a session can only use periods that touch (one ends exactly when the next starts).
> A 2-hour lab can sit on periods 1+2, 3+4 or 5+6, never across a break. Save before moving on.

### 3.6 Sections and batches (`Setup → Sections → Add`)
- Pick the semester, enter the section code (e.g. `3A`) and **strength**.
- In the **Batches** table add each lab batch (`B1`, `B2`) with its strength.
- Batch strengths must **add up to no more than** the section strength.
- A class for the *whole section* blocks **all its batches**. Two batches can run in parallel only if their rooms and teachers differ.

Repeat for every section.

### 3.7 Optional: electives, bookings and fixed events
- **Elective groups**: students drawn from several sections or batches. An elective blocks every member group.
- **Resource bookings**: a room taken by another department at a set day and period.
- **Fixed events**: a weekly event at a fixed day and period (assembly, committee). Choose what it blocks: everyone, certain sections or batches, certain teachers, certain rooms.
  Tick *counts toward workload* only if it is an official commitment to be credited to the listed teachers.

Day numbers follow the same 0–6 rule. Period numbers are the numbers from 3.5.

### 3.8 Workload policies (`Setup → Workload policies → Add`)
One per teacher per semester. All values are whole **minutes**.

| Field | Meaning |
|---|---|
| Min / Max minutes | Weekly range. The timetable must land inside it |
| **Exact minutes** | Only if policy says an exact total. Then the total must equal this, no more, no less |
| Theory / Lab / Tutorial max | Optional caps per type |
| Daily max / Max consecutive | Optional; **hard limits** when set |
| Other commitments | Official non-timetabled minutes counted toward the weekly total |
| Source note | Cite the rule (or `DEMO DEFAULT` if it is a placeholder) |
| **Approved** | Tick it, or use the *Approve selected* action on the list. Unapproved policies are ignored and cause errors |

> **Do not create a policy for someone who will teach nothing, and do not set a minimum above what they can teach.**
> Every person with a policy is checked against their minimum. A person with a minimum of 5 h and no classes
> triggers a `WORKLOAD_MIN` error. Different people may have different limits; there is no single target for everyone.

---

## 4. Enter the official curriculum (`Setup → Curriculum requirements → Add`)

One requirement per **course component per student group**. This is the official demand. Teachers cannot change it,
and the timetable delivers **exactly** these counts and durations.

| Field | Meaning |
|---|---|
| Semester, Course | |
| Kind | Theory, Lab or Tutorial |
| Section / Batch / Elective group | Choose **exactly one** target |
| Sessions per week | Exact number of meetings |
| Minutes per session | Exact length. Must match a run of touching periods (e.g. 60 or 120 on the grid above) |
| Staff count | Teachers who must attend **every** session (a co-taught lab = 2) |
| Room kind, Required equipment, Allowed rooms | Room needs. Allowed rooms is optional and restricts the choice |
| Priority (1–5), Preferred band, Continuity | Soft preferences only. They never remove a required class |
| **Approved** | Tick it. Only approved requirements are used |

Worked example for section 3A with 2 batches:

| Course | Kind | Target | Sessions × minutes |
|---|---|---|---|
| DS101 | Theory | Section 3A | 3 × 60 |
| DS101 | Lab | Batch 3A/B1 | 1 × 120 |
| DS101 | Lab | Batch 3A/B2 | 1 × 120 |

**Tip:** on the requirements list, select many rows and use **Approve selected** to approve in bulk.

### 4.1 Staffing (on the same requirement page, "Staffing links" table at the bottom)
- **Fixed mode:** add one link per teacher with role **Assigned**. The number of approved Assigned links must equal *Staff count*.
- **Automatic mode:** add the eligible teachers with role **Eligible** (at least *Staff count* of them).
- Tick **Approved** on each link (or approve in bulk from `Setup → Staffing links`).

---

## 5. Teachers submit (optional but recommended for availability)

If you ticked *Require approved submission*, each staffed teacher must:

1. Sign in with their own account.
2. Open **My submission**. Their official faculty ID is shown and cannot be edited.
3. Add their course lines (course, type, section and batch if known, proposed sessions and minutes), tick the periods they are **not** available, and optionally request a workload.
4. Click **Save draft**, then **Submit for approval**. The page shows their totals against the official limits.

Then you, the administrator:

1. Go to **Dashboard → Awaiting review → Review**.
2. Check each line against the curriculum. Differences are flagged, and the **curriculum always wins**; a teacher cannot reduce required sessions.
3. Click **Approve**, or **Return** with a written reason (the teacher sees it and can edit and resubmit).

Approval turns matching lines into approved teaching links. In Fixed mode this only happens when a line matches **exactly one** requirement, so tell teachers to name the batch for labs.
If you did not tick *Require approved submission*, you can skip this part and add staffing links yourself (4.1); availability is then not restricted.

---

## 6. Check, generate, review, publish

### 6.1 Preflight (`Sidebar → Preflight checks`)
You want to see **"No blocking errors"**. Each error names the exact record to fix. The common ones:

| Error code | What it means | Fix |
|---|---|---|
| `REQ_UNAPPROVED` | A requirement is not approved | Tick *Approved* (or approve in bulk) |
| `STAFF_FIXED` | Assigned teachers ≠ staff count | Add or approve staffing links |
| `STAFF_POOL` | Eligible pool smaller than staff count | Add more eligible teachers |
| `POLICY_MISSING` | A staffed teacher has no approved policy | Add and approve a workload policy |
| `SUBMISSION_MISSING` | Teacher has no approved submission | Review and approve it, or untick *Require approved submission* |
| `WORKLOAD_MAX` / `WORKLOAD_MIN` / `WORKLOAD_EXACT` / `WORKLOAD_KIND` | Assigned load breaks a limit. The message gives the exact difference in minutes | Change assignments or fix the policy |
| `POOL_TOO_SMALL` / `AUTO_CAPACITY` | Automatic mode: not enough teaching capacity for the demand | Add eligible teachers or raise limits |
| `REQ_NO_ROOM` | No active room with the right kind, capacity and equipment | Add or fix a room |
| `REQ_DURATION` | No run of touching periods lasts exactly that many minutes | Fix minutes or the period grid |
| `REQ_NO_SLOT` / `UNIT_OVERLOAD` / `FAC_OVERLOAD` | Not enough free time for a group or teacher | Reduce load or free up time |
| `BATCH_STRENGTH` | Batches add up to more than the section | Fix strengths |
| `FIXED_CONFLICT` | Two fixed bookings collide | Fix the events or bookings |
| `REQ_DUPLICATE` | Same course component entered twice for one group | Delete one |

### 6.2 Generate (`Sidebar → Semester workspace → Generate timetable`)
- Click once. The run goes **Queued → Running → Completed** on a page that refreshes itself. The worker (Terminal 2) must be running.
- Only one active run per semester is allowed. Nothing is published automatically.

### 6.3 Read the result
| Outcome | Meaning | What to do |
|---|---|---|
| **Optimal** | A valid timetable, proven best for the soft priorities | Review and publish |
| **Feasible (not proven optimal)** | A valid timetable; better soft scores might exist | Usually fine to publish. Raise the time limit to search longer |
| **Proven infeasible** | No timetable satisfies every hard rule | Read the suggestions (they are hints, not proofs) and fix inputs |
| **Timed out** | No solution found in time. This does *not* prove infeasibility | Raise the time limit or reduce tight constraints |
| **Input failed preflight / Application error** | See the messages on the run page | Fix and generate again |

Also check **Independent validation: passed**. The validator re-checks every hard rule on the stored schedule, separate from the solver.

### 6.4 Review
- **Workload report by faculty ID**: each person's minutes against their limits.
- **Preview candidate timetables**: look at sections, batches, teachers, rooms and labs. All views read the same records.
- Use the **Print** button for paper copies.

### 6.5 Publish
Click **Publish run #…**. It is refused if validation failed, the run has no solution, or the approved inputs changed since the run (**stale**; generate again).
Teachers then see their personal timetable under **My timetable**, and everyone sees the section, room and lab views.

### 6.6 Changing something later
Edit the data, approve it, and **Generate again**. The new run is a separate version. The currently published timetable stays live until you publish the replacement.
`Audit history` records who approved, generated and published each version.

---

## 7. Tips for a full department

- **Start small.** Enter one year or a few sections first, get a green preflight and a published run, then add more.
- **Time limit.** The default is 60 s. For many sections, set the semester's time limit to several minutes. The result may stay "Feasible, not proven optimal", which is normal.
- **Speed vs. quality.** The solver always satisfies the hard rules first, then improves preferences in your priority order.
- **Check capacity early.** Add up each teacher's assigned minutes against their maximum, and each room type's weekly minutes against the hours available.
- **Do not put real faculty data in a shared or cloud copy** (for example a public GitHub repository) unless you are authorised to.
- **Back up** `db.sqlite3` (or your PostgreSQL database) before big edits.

## 8. What the application does *not* do yet

- Parallel elective baskets where students choose between simultaneous options (an elective currently blocks all its member groups).
- Date-specific holidays; fixed events repeat weekly.
- Rules such as "labs only on certain days".
- Official policy values: you must supply faculty IDs, workload limits, curriculum and the bell schedule. None are built in.
- It has been tested on a small synthetic dataset on SQLite. A full-department run on PostgreSQL has not been benchmarked.
