"""Small synthetic worlds for tests (all data fictitious)."""
from django.contrib.auth import get_user_model
from django.utils import timezone

from timetable.engine.snapshot import build_snapshot
from timetable.models import (
    Batch,
    Course,
    CurriculumRequirement,
    Equipment,
    Faculty,
    FixedEvent,
    Period,
    ResourceBooking,
    Room,
    Section,
    Semester,
    StaffingLink,
    SubmissionUnavailability,
    TeacherSubmission,
    WorkloadPolicy,
)

PASSWORD = "test-pass-123"


class World:
    def __init__(self, mode="FIXED", days="0", periods=((1, 540, 600), (2, 600, 660)), code="T-SEM", **sem_kwargs):
        User = get_user_model()
        self.admin, _ = User.objects.get_or_create(username="t_admin", defaults={"is_staff": True})
        self.admin.set_password(PASSWORD)
        self.admin.save()
        self.sem = Semester.objects.create(code=code, name="Test semester", mode=mode, working_days=days,
                                           solver_time_limit_s=10, **sem_kwargs)
        for n, a, b in periods:
            Period.objects.create(semester=self.sem, number=n, start_minute=a, end_minute=b,
                                  band="MORNING" if a < 720 else "AFTERNOON")
        self.sections, self.batches, self.rooms, self.fac = {}, {}, {}, {}
        self.now = timezone.now()

    def section(self, code, strength=60, batches=None):
        s = Section.objects.create(semester=self.sem, code=code, strength=strength)
        self.sections[code] = s
        for b, n in (batches or {}).items():
            self.batches[f"{code}/{b}"] = Batch.objects.create(section=s, code=b, strength=n)
        return s

    def room(self, code, kind="CLASSROOM", cap=70, equip=()):
        r = Room.objects.create(code=code, kind=kind, capacity=cap)
        for e in equip:
            r.equipment.add(Equipment.objects.get_or_create(code=e, defaults={"name": e})[0])
        self.rooms[code] = r
        return r

    def faculty(self, key, min_minutes=0, max_minutes=10_000, exact=None, unavailable=(), approved_submission=True,
                user=True, **pol):
        u = None
        if user:
            u = get_user_model().objects.create_user(username=f"t_{key}".lower(), password=PASSWORD)
        f = Faculty.objects.create(faculty_id=f"TEST-{key}", name=f"Test {key}", user=u)
        WorkloadPolicy.objects.create(semester=self.sem, faculty=f, min_minutes=min_minutes, max_minutes=max_minutes,
                                      exact_minutes=exact, approved=True, approved_by=self.admin, approved_at=self.now,
                                      source_note="TEST", **pol)
        sub = TeacherSubmission.objects.create(
            semester=self.sem, faculty=f,
            status=TeacherSubmission.Status.APPROVED if approved_submission else TeacherSubmission.Status.DRAFT)
        for d, p in unavailable:
            SubmissionUnavailability.objects.create(submission=sub, day=d, period=p)
        self.fac[key] = f
        return f

    def req(self, course, kind, target, sessions=1, minutes=60, room_kind="CLASSROOM", staff=(), eligible=(),
            equipment=(), staff_count=None, **kw):
        c, _ = Course.objects.get_or_create(code=course, defaults={"title": course})
        t = self.batches.get(target) or self.sections.get(target)
        r = CurriculumRequirement.objects.create(
            semester=self.sem, course=c, kind=kind, sessions_per_week=sessions, minutes_per_session=minutes,
            room_kind=room_kind, section=t if isinstance(t, Section) else None, batch=t if isinstance(t, Batch) else None,
            staff_count=staff_count or max(1, len(staff)), approved=True, approved_by=self.admin, approved_at=self.now, **kw)
        for e in equipment:
            r.required_equipment.add(Equipment.objects.get_or_create(code=e, defaults={"name": e})[0])
        for k in staff:
            StaffingLink.objects.create(requirement=r, faculty=self.fac[k], role="ASSIGNED", approved=True,
                                        approved_by=self.admin, approved_at=self.now)
        for k in eligible:
            StaffingLink.objects.create(requirement=r, faculty=self.fac[k], role="ELIGIBLE", approved=True,
                                        approved_by=self.admin, approved_at=self.now)
        return r

    def fixed_event(self, title, day, start_period, n_periods=1, all_=False, sections=(), faculty=(), rooms=(), **kw):
        fe = FixedEvent.objects.create(semester=self.sem, title=title, day=day, start_period=start_period,
                                       n_periods=n_periods, applies_to_all=all_, **kw)
        fe.sections.set([self.sections[s] for s in sections])
        fe.faculty.set([self.fac[f] for f in faculty])
        fe.rooms.set([self.rooms[r] for r in rooms])
        return fe

    def booking(self, room, day, start_period, n_periods=1):
        return ResourceBooking.objects.create(semester=self.sem, room=self.rooms[room], day=day,
                                              start_period=start_period, n_periods=n_periods, booked_by="Other dept")

    def snapshot(self):
        return build_snapshot(self.sem)


def S(req, index, day, start_period, n_periods, room, faculty):
    """Hand-built candidate session dict for validator tests."""
    return {"requirement": req.id, "index": index, "day": day, "start_period": start_period, "n_periods": n_periods,
            "room": room.id, "faculty": sorted(f.id for f in faculty)}
