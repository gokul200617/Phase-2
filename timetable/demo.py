"""Synthetic demo data. Every identifier is prefixed DEMO / demo_ and is fictitious.

Workload numbers here are **DEMO DEFAULTS**, not an official college policy.
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import (
    Batch,
    Course,
    CurriculumRequirement,
    ElectiveGroup,
    Equipment,
    Faculty,
    FixedEvent,
    Kind,
    Period,
    ResourceBooking,
    Room,
    Section,
    Semester,
    StaffingLink,
    SubmissionLine,
    SubmissionUnavailability,
    TeacherSubmission,
    WorkloadPolicy,
)

DEMO_SEMESTER = "DEMO-ODD-2026"
DEMO_PASSWORD = "demo-pass-2026"  # local demo only

# (number, start, end, band) — DEMO DEFAULT bell schedule
PERIODS = [
    (1, 9 * 60, 10 * 60, "MORNING"),
    (2, 10 * 60, 11 * 60, "MORNING"),
    (3, 11 * 60 + 15, 12 * 60 + 15, "MORNING"),
    (4, 12 * 60 + 15, 13 * 60 + 15, "MORNING"),
    (5, 14 * 60, 15 * 60, "AFTERNOON"),
    (6, 15 * 60, 16 * 60, "AFTERNOON"),
]

# Fixed assignments: faculty number -> list of (course, kind, target)
ASSIGN = {
    1: [("DMO301", "THEORY", "3A"), ("DMO301", "THEORY", "3B"), ("DMO301", "LAB", "3A/B1")],
    2: [("DMO302", "THEORY", "3A"), ("DMO302", "TUTORIAL", "3A/B1"), ("DMO302", "TUTORIAL", "3A/B2")],
    3: [("DMO302", "THEORY", "3B"), ("DMO302", "TUTORIAL", "3B/B1"), ("DMO302", "TUTORIAL", "3B/B2")],
    4: [("DMO303", "THEORY", "3A"), ("DMO303", "THEORY", "3B"), ("DMO303", "LAB", "3A/B1")],
    5: [("DMO304", "THEORY", "3A"), ("DMO304", "THEORY", "3B")],
    6: [("DMO301", "LAB", "3A/B2"), ("DMO301", "LAB", "3B/B1"), ("DMO301", "LAB", "3B/B2")],
    7: [("DMO303", "LAB", "3A/B2"), ("DMO303", "LAB", "3B/B1"), ("DMO303", "LAB", "3B/B2")],
    8: [("DMO501", "THEORY", "5A"), ("DMO501", "THEORY", "5B"), ("DMO501", "LAB", "5A/B1"), ("DMO501", "LAB", "5A/B2")],
    9: [("DMO501", "LAB", "5A/B1"), ("DMO501", "LAB", "5A/B2"), ("DMO501", "LAB", "5B/B1"), ("DMO501", "LAB", "5B/B2")],
    10: [("DMO502", "THEORY", "5A"), ("DMO502", "THEORY", "5B"), ("DMO502", "LAB", "5A/B1"), ("DMO502", "LAB", "5A/B2")],
    11: [("DMO503", "THEORY", "5A"), ("DMO503", "THEORY", "5B"), ("DMO502", "LAB", "5B/B1"), ("DMO502", "LAB", "5B/B2")],
    12: [("DMO5E1", "THEORY", "OE1"), ("DMO501", "LAB", "5B/B1"), ("DMO501", "LAB", "5B/B2")],
}

# Automatic-mode eligibility: assignee plus one synthetic alternate
PARTNER = {1: 6, 6: 1, 2: 3, 3: 2, 4: 7, 7: 4, 5: 2, 8: 10, 10: 8, 9: 12, 12: 9, 11: 10}

COURSES = {
    "DMO301": "Data Structures (demo)",
    "DMO302": "Discrete Mathematics (demo)",
    "DMO303": "Digital Systems (demo)",
    "DMO304": "Probability (demo)",
    "DMO501": "Machine Learning (demo)",
    "DMO502": "Computer Networks (demo)",
    "DMO503": "Software Engineering (demo)",
    "DMO5E1": "Open Elective I (demo)",
}


@transaction.atomic
def build_demo(admin_user=None, with_teacher_one_submission=False):
    User = get_user_model()
    if Semester.objects.filter(code=DEMO_SEMESTER).exists():
        raise RuntimeError(f"Demo semester {DEMO_SEMESTER} already exists; refusing to overwrite.")
    if admin_user is None:
        admin_user, created = User.objects.get_or_create(
            username="demo_admin", defaults={"is_staff": True, "is_superuser": True, "first_name": "Demo", "last_name": "Admin"}
        )
        if created:
            admin_user.set_password(DEMO_PASSWORD)
            admin_user.save()
    now = timezone.now()

    sem = Semester.objects.create(
        code=DEMO_SEMESTER,
        name="Demo Odd Semester 2026-27 (synthetic data)",
        department="Demo Dept",
        mode=Semester.Mode.FIXED,
        working_days="0,1,2,3,4",
        solver_time_limit_s=60,
        is_demo=True,
    )
    for n, a, b, band in PERIODS:
        Period.objects.create(semester=sem, number=n, start_minute=a, end_minute=b, band=band)

    eq = {c: Equipment.objects.get_or_create(code=c, defaults={"name": n})[0] for c, n in
          [("DEMO-PC", "Workstations (demo)"), ("DEMO-GPU", "GPU workstations (demo)"), ("DEMO-NET", "Networking kit (demo)")]}

    def room(code, kind, cap, equip=()):
        r, _ = Room.objects.get_or_create(code=code, defaults={"kind": kind, "capacity": cap, "name": f"{code} (demo)"})
        r.equipment.set([eq[e] for e in equip])
        return r

    for c in ("DEMO-CR101", "DEMO-CR102", "DEMO-CR103", "DEMO-CR104"):
        room(c, Room.RoomKind.CLASSROOM, 70)
    room("DEMO-HALL1", Room.RoomKind.CLASSROOM, 130)
    room("DEMO-SR1", Room.RoomKind.SEMINAR, 35)
    room("DEMO-SR2", Room.RoomKind.SEMINAR, 35)
    room("DEMO-LABA", Room.RoomKind.LAB, 35, ["DEMO-PC"])
    room("DEMO-LABB", Room.RoomKind.LAB, 35, ["DEMO-PC"])
    labc = room("DEMO-LABC", Room.RoomKind.LAB, 35, ["DEMO-PC", "DEMO-NET"])
    room("DEMO-LABG", Room.RoomKind.LAB, 30, ["DEMO-PC", "DEMO-GPU"])
    ResourceBooking.objects.create(semester=sem, room=labc, day=2, start_period=5, n_periods=2,
                                   booked_by="Demo Mathematics Dept", purpose="Shared lab booking (demo)")

    targets = {}
    for code in ("3A", "3B", "5A", "5B"):
        s = Section.objects.create(semester=sem, code=code, program="Demo B.Tech", strength=60)
        targets[code] = s
        for b in ("B1", "B2"):
            targets[f"{code}/{b}"] = Batch.objects.create(section=s, code=b, strength=30)
    oe = ElectiveGroup.objects.create(semester=sem, code="OE1", strength=120)
    oe.sections.set([targets["5A"], targets["5B"]])
    targets["OE1"] = oe

    FixedEvent.objects.create(semester=sem, title="Department meeting (demo)", day=4, start_period=5, n_periods=2,
                              applies_to_all=True)

    courses = {c: Course.objects.get_or_create(code=c, defaults={"title": t})[0] for c, t in COURSES.items()}

    def req(course, kind, target, sessions, minutes, room_kind, equip=(), staff=1, priority=3, band="ANY"):
        t = targets[target]
        r = CurriculumRequirement.objects.create(
            semester=sem, course=courses[course], kind=kind, sessions_per_week=sessions, minutes_per_session=minutes,
            room_kind=room_kind, staff_count=staff, priority=priority, preferred_band=band,
            section=t if isinstance(t, Section) else None,
            batch=t if isinstance(t, Batch) else None,
            elective_group=t if isinstance(t, ElectiveGroup) else None,
            approved=True, approved_by=admin_user, approved_at=now,
        )
        r.required_equipment.set([eq[e] for e in equip])
        return r

    reqs = {}
    CR, LB, SR = Room.RoomKind.CLASSROOM, Room.RoomKind.LAB, Room.RoomKind.SEMINAR
    for sec in ("3A", "3B"):
        reqs[("DMO301", "THEORY", sec)] = req("DMO301", Kind.THEORY, sec, 3, 60, CR, priority=4, band="MORNING")
        reqs[("DMO302", "THEORY", sec)] = req("DMO302", Kind.THEORY, sec, 4, 60, CR, priority=4, band="MORNING")
        reqs[("DMO303", "THEORY", sec)] = req("DMO303", Kind.THEORY, sec, 3, 60, CR)
        reqs[("DMO304", "THEORY", sec)] = req("DMO304", Kind.THEORY, sec, 3, 60, CR, priority=2)
        for b in ("B1", "B2"):
            t = f"{sec}/{b}"
            reqs[("DMO301", "LAB", t)] = req("DMO301", Kind.LAB, t, 1, 120, LB, ["DEMO-PC"])
            reqs[("DMO303", "LAB", t)] = req("DMO303", Kind.LAB, t, 1, 120, LB, ["DEMO-PC"], band="AFTERNOON")
            reqs[("DMO302", "TUTORIAL", t)] = req("DMO302", Kind.TUTORIAL, t, 1, 60, SR)
    for sec in ("5A", "5B"):
        reqs[("DMO501", "THEORY", sec)] = req("DMO501", Kind.THEORY, sec, 3, 60, CR, priority=5, band="MORNING")
        reqs[("DMO502", "THEORY", sec)] = req("DMO502", Kind.THEORY, sec, 3, 60, CR)
        reqs[("DMO503", "THEORY", sec)] = req("DMO503", Kind.THEORY, sec, 3, 60, CR, priority=2, band="AFTERNOON")
        for b in ("B1", "B2"):
            t = f"{sec}/{b}"
            reqs[("DMO501", "LAB", t)] = req("DMO501", Kind.LAB, t, 1, 120, LB, ["DEMO-PC", "DEMO-GPU"], staff=2)
            reqs[("DMO502", "LAB", t)] = req("DMO502", Kind.LAB, t, 1, 120, LB, ["DEMO-PC", "DEMO-NET"])
    reqs[("DMO5E1", "THEORY", "OE1")] = req("DMO5E1", Kind.THEORY, "OE1", 2, 60, CR, priority=3)

    faculty = {}
    for n in range(1, 13):
        u, created = User.objects.get_or_create(username=f"demo_t{n:02d}", defaults={"first_name": "Demo", "last_name": f"Teacher {n:02d}"})
        if created:
            u.set_password(DEMO_PASSWORD)
            u.save()
        f = Faculty.objects.create(faculty_id=f"DEMO-F{n:03d}", name=f"Demo Teacher {n:02d}", department="Demo Dept", user=u)
        faculty[n] = f
        WorkloadPolicy.objects.create(
            semester=sem, faculty=f, min_minutes=300, max_minutes=600,
            exact_minutes=480 if n == 9 else None,
            daily_max_minutes=240, max_consecutive_minutes=180,
            source_note="DEMO DEFAULT – synthetic, not an official policy",
            approved=True, approved_by=admin_user, approved_at=now,
        )

    # Staffing: assignments (fixed mode) + eligibility pools (auto mode: assignee plus one alternate)
    for n, items in ASSIGN.items():
        for course, kind, target in items:
            r = reqs[(course, kind, target)]
            if n != 1:  # DEMO-F001's assignments come from their own submission in the demo flow
                StaffingLink.objects.create(requirement=r, faculty=faculty[n], role=StaffingLink.Role.ASSIGNED,
                                            approved=True, approved_by=admin_user, approved_at=now, source="admin (demo)")
            for m in (n, PARTNER[n]):
                StaffingLink.objects.get_or_create(requirement=r, faculty=faculty[m], role=StaffingLink.Role.ELIGIBLE,
                                                   defaults={"approved": True, "approved_by": admin_user, "approved_at": now,
                                                             "source": "admin (demo)"})

    # Approved submissions for teachers 2..12, with a few synthetic unavailability cells
    unavailable = {5: [(0, 1), (0, 2)], 8: [(3, 5), (3, 6)], 10: [(1, 1)]}
    for n in range(2, 13):
        sub = TeacherSubmission.objects.create(
            semester=sem, faculty=faculty[n], status=TeacherSubmission.Status.APPROVED,
            requested_minutes=None, submitted_at=now, reviewed_by=admin_user, reviewed_at=now,
        )
        for course, kind, target in ASSIGN[n]:
            t = targets[target]
            r = reqs[(course, kind, target)]
            SubmissionLine.objects.create(
                submission=sub, course=courses[course], kind=kind,
                section=t if isinstance(t, Section) else (t.section if isinstance(t, Batch) else None),
                batch=t if isinstance(t, Batch) else None,
                proposed_sessions=r.sessions_per_week, minutes_per_session=r.minutes_per_session,
                intent=SubmissionLine.Intent.CONFIRMED,
            )
        for d, p in unavailable.get(n, []):
            SubmissionUnavailability.objects.create(submission=sub, day=d, period=p)

    if with_teacher_one_submission:
        submit_teacher_one(sem, faculty[1], targets, courses)
    return sem


def submit_teacher_one(sem, fac, targets=None, courses=None):
    """What DEMO-F001 enters through the teacher form (used by the e2e test)."""
    sub, _ = TeacherSubmission.objects.get_or_create(semester=sem, faculty=fac)
    sub.lines.all().delete()
    for course, kind, target in ASSIGN[1]:
        sec_code, _, batch_code = target.partition("/")
        section = sem.sections.get(code=sec_code)
        batch = section.batches.get(code=batch_code) if batch_code else None
        SubmissionLine.objects.create(
            submission=sub, course=Course.objects.get(code=course), kind=kind, section=section, batch=batch,
            proposed_sessions=1 if kind == "LAB" else 3, minutes_per_session=120 if kind == "LAB" else 60,
            intent=SubmissionLine.Intent.CONFIRMED,
        )
    SubmissionUnavailability.objects.get_or_create(submission=sub, day=4, period=1)
    sub.status = TeacherSubmission.Status.SUBMITTED
    sub.submitted_at = timezone.now()
    sub.save()
    return sub
