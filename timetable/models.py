"""Data model for the department timetable platform.

All workload quantities are integer minutes. Time is modelled per semester as working days x
numbered periods; a session occupies one or more *contiguous* periods of a single day.
"""
from django.conf import settings as dj_settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def fmt_minutes(minutes):
    """Exact human format, e.g. 135 -> '2 h 15 min'. Never rounds."""
    if minutes is None:
        return "—"
    sign = "-" if minutes < 0 else ""
    minutes = abs(int(minutes))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{sign}{h} h {m} min"
    if h:
        return f"{sign}{h} h"
    return f"{sign}{m} min"


class Kind(models.TextChoices):
    THEORY = "THEORY", "Theory"
    LAB = "LAB", "Lab"
    TUTORIAL = "TUTORIAL", "Tutorial"


class Faculty(models.Model):
    """A faculty member identified by an *official* ID entered by an administrator."""

    faculty_id = models.CharField("official faculty ID", max_length=40, unique=True)
    name = models.CharField(max_length=200)
    department = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    user = models.OneToOneField(
        dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="faculty"
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["faculty_id"]
        verbose_name_plural = "faculty"

    def __str__(self):
        return f"{self.faculty_id} – {self.name}"


class Semester(models.Model):
    class Mode(models.TextChoices):
        FIXED = "FIXED", "Fixed teaching assignments"
        AUTO = "AUTO", "Automatic faculty allocation from approved eligibility pools"

    class CreditPolicy(models.TextChoices):
        ACTUAL = "ACTUAL", "Workload credit = actual scheduled teaching minutes (demo default)"
        WEIGHTED = "WEIGHTED", "Workload credit = minutes x per-kind percentage"

    DEFAULT_OBJECTIVE_ORDER = "preference,spread,gaps,rooms,balance"

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=200)
    department = models.CharField(max_length=100, blank=True)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.FIXED)
    working_days = models.CharField(
        max_length=20, default="0,1,2,3,4", help_text="Comma separated day numbers, 0=Mon … 6=Sun"
    )
    credit_policy = models.CharField(max_length=10, choices=CreditPolicy.choices, default=CreditPolicy.ACTUAL)
    theory_credit_pct = models.PositiveIntegerField(default=100, help_text="Used only with WEIGHTED credit")
    lab_credit_pct = models.PositiveIntegerField(default=100, help_text="Used only with WEIGHTED credit")
    tutorial_credit_pct = models.PositiveIntegerField(default=100, help_text="Used only with WEIGHTED credit")
    require_approved_submission = models.BooleanField(
        default=True, help_text="Staffed faculty must have an approved submission before generation"
    )
    objective_order = models.CharField(
        max_length=100,
        default=DEFAULT_OBJECTIVE_ORDER,
        help_text="Soft-priority ranking, highest first. Terms: preference, spread, gaps, rooms, balance",
    )
    solver_time_limit_s = models.PositiveIntegerField(default=60)
    solver_seed = models.PositiveIntegerField(default=12345)
    reproducible = models.BooleanField(default=True, help_text="Single worker + fixed seed")
    published_run = models.ForeignKey(
        "GenerationRun", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    is_demo = models.BooleanField(default=False, help_text="Synthetic demo data")

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} – {self.name}"

    def days(self):
        return sorted({int(x) for x in self.working_days.split(",") if x.strip() != ""})

    def clean(self):
        try:
            days = self.days()
        except ValueError:
            raise ValidationError({"working_days": "Use comma separated integers 0-6"})
        if not days or any(d < 0 or d > 6 for d in days):
            raise ValidationError({"working_days": "Use comma separated integers 0-6"})
        terms = [t.strip() for t in self.objective_order.split(",") if t.strip()]
        allowed = set(self.DEFAULT_OBJECTIVE_ORDER.split(","))
        if not terms or set(terms) - allowed or len(terms) != len(set(terms)):
            raise ValidationError({"objective_order": f"Use a unique subset of: {', '.join(sorted(allowed))}"})


class Period(models.Model):
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="periods")
    number = models.PositiveIntegerField()
    start_minute = models.PositiveIntegerField(help_text="Minutes after midnight, e.g. 540 = 09:00")
    end_minute = models.PositiveIntegerField()
    band = models.CharField(
        max_length=10, choices=[("MORNING", "Morning"), ("AFTERNOON", "Afternoon")], default="MORNING"
    )

    class Meta:
        ordering = ["semester", "number"]
        constraints = [models.UniqueConstraint(fields=["semester", "number"], name="uniq_period_number")]

    def clean(self):
        if self.end_minute <= self.start_minute:
            raise ValidationError("Period must end after it starts")

    @property
    def minutes(self):
        return self.end_minute - self.start_minute

    @staticmethod
    def hhmm(m):
        return f"{m // 60:02d}:{m % 60:02d}"

    def label(self):
        return f"P{self.number} {self.hhmm(self.start_minute)}–{self.hhmm(self.end_minute)}"

    def __str__(self):
        return self.label()


class Section(models.Model):
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="sections")
    code = models.CharField(max_length=40)
    program = models.CharField(max_length=100, blank=True)
    strength = models.PositiveIntegerField()

    class Meta:
        ordering = ["semester", "code"]
        constraints = [models.UniqueConstraint(fields=["semester", "code"], name="uniq_section")]

    def __str__(self):
        return self.code


class Batch(models.Model):
    """A disjoint subset of a section's students (e.g. lab batch B1)."""

    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="batches")
    code = models.CharField(max_length=20)
    strength = models.PositiveIntegerField()

    class Meta:
        ordering = ["section", "code"]
        verbose_name_plural = "batches"
        constraints = [models.UniqueConstraint(fields=["section", "code"], name="uniq_batch")]

    def __str__(self):
        return f"{self.section.code}/{self.code}"


class ElectiveGroup(models.Model):
    """Students drawn from several sections/batches; blocks every member unit."""

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="elective_groups")
    code = models.CharField(max_length=40)
    strength = models.PositiveIntegerField()
    sections = models.ManyToManyField(Section, blank=True)
    batches = models.ManyToManyField(Batch, blank=True)

    class Meta:
        ordering = ["semester", "code"]
        constraints = [models.UniqueConstraint(fields=["semester", "code"], name="uniq_elective")]

    def __str__(self):
        return self.code


class Equipment(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=200)

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "equipment"

    def __str__(self):
        return self.code


class Room(models.Model):
    class RoomKind(models.TextChoices):
        CLASSROOM = "CLASSROOM", "Classroom"
        LAB = "LAB", "Lab"
        SEMINAR = "SEMINAR", "Seminar / tutorial room"

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=10, choices=RoomKind.choices)
    capacity = models.PositiveIntegerField()
    equipment = models.ManyToManyField(Equipment, blank=True)
    department = models.CharField(max_length=100, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.code


class ResourceBooking(models.Model):
    """A room blocked for other use (shared resource / cross-department booking)."""

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="bookings")
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    day = models.PositiveIntegerField()
    start_period = models.PositiveIntegerField()
    n_periods = models.PositiveIntegerField(default=1)
    booked_by = models.CharField(max_length=100, help_text="Department or body holding the booking")
    purpose = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["semester", "room", "day", "start_period"]


class FixedEvent(models.Model):
    """Weekly recurring fixed event (assembly, committee, other department's class …)."""

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="fixed_events")
    title = models.CharField(max_length=200)
    day = models.PositiveIntegerField()
    start_period = models.PositiveIntegerField()
    n_periods = models.PositiveIntegerField(default=1)
    applies_to_all = models.BooleanField(default=False, help_text="Blocks every student group and faculty")
    sections = models.ManyToManyField(Section, blank=True)
    batches = models.ManyToManyField(Batch, blank=True)
    faculty = models.ManyToManyField(Faculty, blank=True)
    rooms = models.ManyToManyField(Room, blank=True)
    counts_toward_workload = models.BooleanField(
        default=False,
        help_text="Official commitment credited to each listed faculty (do not also include it in other_commitment_minutes)",
    )

    class Meta:
        ordering = ["semester", "day", "start_period"]

    def __str__(self):
        return self.title


class Course(models.Model):
    code = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=200)
    department = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.title}"


class CurriculumRequirement(models.Model):
    """Official weekly demand for a course component for exactly one student group."""

    class Band(models.TextChoices):
        ANY = "ANY", "No preference"
        MORNING = "MORNING", "Morning preferred"
        AFTERNOON = "AFTERNOON", "Afternoon preferred"

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="requirements")
    course = models.ForeignKey(Course, on_delete=models.PROTECT)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    section = models.ForeignKey(Section, null=True, blank=True, on_delete=models.CASCADE)
    batch = models.ForeignKey(Batch, null=True, blank=True, on_delete=models.CASCADE)
    elective_group = models.ForeignKey(ElectiveGroup, null=True, blank=True, on_delete=models.CASCADE)
    sessions_per_week = models.PositiveIntegerField()
    minutes_per_session = models.PositiveIntegerField()
    room_kind = models.CharField(max_length=10, choices=Room.RoomKind.choices)
    required_equipment = models.ManyToManyField(Equipment, blank=True)
    allowed_rooms = models.ManyToManyField(Room, blank=True, help_text="Optional restriction; empty = any compatible room")
    staff_count = models.PositiveIntegerField(default=1, help_text="Instructors required in every session")
    priority = models.PositiveIntegerField(default=3, help_text="1 (low) … 5 (high); affects soft preferences only")
    preferred_band = models.CharField(max_length=10, choices=Band.choices, default=Band.ANY)
    continuity = models.BooleanField(default=True, help_text="AUTO mode: same faculty for every session")
    approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["semester", "course__code", "kind", "id"]

    def clean(self):
        targets = [t for t in (self.section_id, self.batch_id, self.elective_group_id) if t]
        if len(targets) != 1:
            raise ValidationError("Choose exactly one target: section, batch or elective group")
        if self.sessions_per_week < 1 or self.minutes_per_session < 1 or self.staff_count < 1:
            raise ValidationError("Sessions, minutes and staff count must be positive")

    def target(self):
        return self.section or self.batch or self.elective_group

    def target_label(self):
        if self.section_id:
            return f"Section {self.section.code}"
        if self.batch_id:
            return f"Batch {self.batch}"
        if self.elective_group_id:
            return f"Elective {self.elective_group.code}"
        return "—"

    def strength(self):
        t = self.target()
        return t.strength if t else 0

    def weekly_minutes(self):
        return self.sessions_per_week * self.minutes_per_session

    def __str__(self):
        return f"{self.course.code} {self.get_kind_display()} · {self.target_label()}"


class StaffingLink(models.Model):
    class Role(models.TextChoices):
        ASSIGNED = "ASSIGNED", "Assigned (fixed mode)"
        ELIGIBLE = "ELIGIBLE", "Eligible (automatic mode pool)"

    requirement = models.ForeignKey(CurriculumRequirement, on_delete=models.CASCADE, related_name="staffing")
    faculty = models.ForeignKey(Faculty, on_delete=models.CASCADE, related_name="staffing")
    role = models.CharField(max_length=10, choices=Role.choices)
    approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=40, default="admin", help_text="admin / submission:<id>")

    class Meta:
        ordering = ["requirement", "role", "faculty__faculty_id"]
        constraints = [models.UniqueConstraint(fields=["requirement", "faculty", "role"], name="uniq_staffing")]


class PinnedSession(models.Model):
    requirement = models.ForeignKey(CurriculumRequirement, on_delete=models.CASCADE, related_name="pins")
    session_index = models.PositiveIntegerField(help_text="0-based instance number")
    day = models.PositiveIntegerField()
    start_period = models.PositiveIntegerField()
    room = models.ForeignKey(Room, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["requirement", "session_index"], name="uniq_pin")]


class WorkloadPolicy(models.Model):
    """Official weekly workload limits for one faculty member in one semester (integer minutes)."""

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="workload_policies")
    faculty = models.ForeignKey(Faculty, on_delete=models.CASCADE, related_name="workload_policies")
    min_minutes = models.PositiveIntegerField(default=0)
    max_minutes = models.PositiveIntegerField()
    exact_minutes = models.PositiveIntegerField(null=True, blank=True, help_text="Hard equality when set")
    theory_max_minutes = models.PositiveIntegerField(null=True, blank=True)
    lab_max_minutes = models.PositiveIntegerField(null=True, blank=True)
    tutorial_max_minutes = models.PositiveIntegerField(null=True, blank=True)
    daily_max_minutes = models.PositiveIntegerField(null=True, blank=True, help_text="Max scheduled teaching per day")
    max_consecutive_minutes = models.PositiveIntegerField(null=True, blank=True, help_text="Max back-to-back teaching")
    other_commitment_minutes = models.PositiveIntegerField(
        default=0, help_text="Official non-timetabled commitments credited to the weekly total"
    )
    source_note = models.CharField(max_length=200, blank=True, help_text="Policy reference, or 'DEMO DEFAULT'")
    approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["semester", "faculty__faculty_id"]
        verbose_name_plural = "workload policies"
        constraints = [models.UniqueConstraint(fields=["semester", "faculty"], name="uniq_policy")]

    def clean(self):
        if self.max_minutes is not None and self.min_minutes > self.max_minutes:
            raise ValidationError("Minimum exceeds maximum")
        if self.exact_minutes is not None and not (self.min_minutes <= self.exact_minutes <= (self.max_minutes or 0)):
            raise ValidationError("Exact target must lie within [min, max]")


class TeacherSubmission(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        RETURNED = "RETURNED", "Returned"
        APPROVED = "APPROVED", "Approved"

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="submissions")
    faculty = models.ForeignKey(Faculty, on_delete=models.CASCADE, related_name="submissions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    requested_minutes = models.PositiveIntegerField(null=True, blank=True, help_text="Requested weekly workload")
    notes = models.TextField(blank=True)
    return_reason = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["semester", "faculty__faculty_id"]
        constraints = [models.UniqueConstraint(fields=["semester", "faculty"], name="uniq_submission")]

    @property
    def editable_by_teacher(self):
        return self.status in (self.Status.DRAFT, self.Status.RETURNED)


class SubmissionLine(models.Model):
    class Intent(models.TextChoices):
        PREFERRED = "PREFERRED", "Preferred"
        CONFIRMED = "CONFIRMED", "Confirmed assignment"

    submission = models.ForeignKey(TeacherSubmission, on_delete=models.CASCADE, related_name="lines")
    course = models.ForeignKey(Course, on_delete=models.PROTECT)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    section = models.ForeignKey(Section, null=True, blank=True, on_delete=models.SET_NULL)
    batch = models.ForeignKey(Batch, null=True, blank=True, on_delete=models.SET_NULL)
    proposed_sessions = models.PositiveIntegerField()
    minutes_per_session = models.PositiveIntegerField()
    intent = models.CharField(max_length=10, choices=Intent.choices, default=Intent.PREFERRED)

    class Meta:
        ordering = ["submission", "id"]

    def proposed_minutes(self):
        return self.proposed_sessions * self.minutes_per_session


class SubmissionUnavailability(models.Model):
    submission = models.ForeignKey(TeacherSubmission, on_delete=models.CASCADE, related_name="unavailable")
    day = models.PositiveIntegerField()
    period = models.PositiveIntegerField()

    class Meta:
        ordering = ["day", "period"]
        constraints = [models.UniqueConstraint(fields=["submission", "day", "period"], name="uniq_unavail")]


class GenerationRun(models.Model):
    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    class Outcome(models.TextChoices):
        OPTIMAL = "OPTIMAL", "Optimal"
        FEASIBLE = "FEASIBLE", "Feasible (not proven optimal)"
        INFEASIBLE = "INFEASIBLE", "Proven infeasible"
        TIMEOUT = "TIMEOUT", "Timed out without a solution"
        INPUT_INVALID = "INPUT_INVALID", "Input failed preflight"
        ERROR = "ERROR", "Application error"

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="runs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    outcome = models.CharField(max_length=14, choices=Outcome.choices, blank=True)
    created_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    snapshot = models.JSONField(help_text="Frozen approved inputs and policies")
    input_hash = models.CharField(max_length=64)
    settings = models.JSONField(default=dict)
    solver_version = models.CharField(max_length=40, blank=True)
    preflight = models.JSONField(default=dict)
    diagnostics = models.JSONField(default=dict)
    objective = models.JSONField(default=dict)
    validation_passed = models.BooleanField(null=True)
    validation_report = models.JSONField(default=dict)
    error_message = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["semester"], condition=Q(status__in=["QUEUED", "RUNNING"]), name="one_active_run_per_semester"
            )
        ]

    def __str__(self):
        return f"Run #{self.pk} ({self.semester.code})"

    @property
    def has_candidate(self):
        return self.status == self.Status.COMPLETED and self.outcome in (self.Outcome.OPTIMAL, self.Outcome.FEASIBLE)


class ScheduledSession(models.Model):
    """One placed session instance. Every timetable view reads these rows."""

    run = models.ForeignKey(GenerationRun, on_delete=models.CASCADE, related_name="sessions")
    requirement = models.ForeignKey(CurriculumRequirement, null=True, on_delete=models.SET_NULL)
    requirement_key = models.IntegerField(help_text="Requirement id inside the snapshot")
    session_index = models.PositiveIntegerField()
    day = models.PositiveIntegerField()
    start_period = models.PositiveIntegerField()
    n_periods = models.PositiveIntegerField()
    start_minute = models.PositiveIntegerField()
    end_minute = models.PositiveIntegerField()
    room = models.ForeignKey(Room, on_delete=models.PROTECT)
    faculty = models.ManyToManyField(Faculty, related_name="scheduled_sessions")
    course_code = models.CharField(max_length=40)
    course_title = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    target_label = models.CharField(max_length=100)
    section_ids = models.JSONField(default=list, help_text="Sections whose students attend (for section views)")
    batch_ids = models.JSONField(default=list, help_text="Batches whose students attend (for batch views)")

    class Meta:
        ordering = ["run", "day", "start_period", "course_code"]
        constraints = [
            models.UniqueConstraint(fields=["run", "requirement_key", "session_index"], name="uniq_session_instance")
        ]


class AuditLog(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    semester = models.ForeignKey(Semester, null=True, blank=True, on_delete=models.CASCADE, related_name="audit")
    action = models.CharField(max_length=60)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]


def audit(actor, action, semester=None, detail=""):
    return AuditLog.objects.create(actor=actor, action=action, semester=semester, detail=detail)


class HistoricalReferenceRow(models.Model):
    """A raw row imported from a historical workbook. Reference only: NEVER read by generation.

    Faculty names in historical sheets are not official IDs; a row affects nothing until an admin
    explicitly maps it, and even then it is only shown for reference.
    """

    class Status(models.TextChoices):
        UNMAPPED = "UNMAPPED", "Unmapped"
        UNCERTAIN = "UNCERTAIN", "Uncertain – needs review"
        MAPPED = "MAPPED", "Mapped to official faculty ID"
        IGNORED = "IGNORED", "Ignored"

    source_file = models.CharField(max_length=255)
    sheet = models.CharField(max_length=100)
    row_number = models.PositiveIntegerField()
    cells = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNMAPPED)
    flags = models.JSONField(default=list)
    mapped_faculty = models.ForeignKey(Faculty, null=True, blank=True, on_delete=models.SET_NULL)
    mapped_by = models.ForeignKey(dj_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_file", "sheet", "row_number"]
        constraints = [models.UniqueConstraint(fields=["source_file", "sheet", "row_number"], name="uniq_hist_row")]

    def preview(self):
        return " | ".join(str(c) for c in self.cells if c not in (None, ""))[:200]
