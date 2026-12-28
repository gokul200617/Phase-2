"""Publishing and approval services (all authorisation is checked by the calling views)."""
from django.db import transaction
from django.utils import timezone

from .engine.snapshot import build_snapshot
from .jobs import validate_run
from .models import GenerationRun, Semester, StaffingLink, SubmissionLine, TeacherSubmission, audit


class PublishError(Exception):
    pass


def check_publishable(run):
    """Return a list of blocking reasons (empty = publishable)."""
    reasons = []
    if not run.has_candidate:
        reasons.append(f"Run status is {run.status}/{run.outcome or '—'}; only completed optimal/feasible runs can be published.")
        return reasons
    if run.validation_passed is not True:
        reasons.append("Independent validation did not pass.")
    report = validate_run(run)
    if not report["passed"]:
        reasons.append(f"Re-validation of the stored candidate found {report['violation_count']} violation(s).")
    current = build_snapshot(run.semester)
    if current["hash"] != run.input_hash:
        reasons.append("Stale: approved inputs or policies changed since this run was generated. Generate again.")
    if run.semester.published_run_id == run.pk:
        reasons.append("This run is already the published version.")
    return reasons


def publish(run, user):
    with transaction.atomic():
        sem = Semester.objects.select_for_update().get(pk=run.semester_id)
        run = GenerationRun.objects.select_for_update().get(pk=run.pk)
        reasons = check_publishable(run)
        if reasons:
            raise PublishError(" ".join(reasons))
        previous = sem.published_run_id
        run.published_at = timezone.now()
        run.published_by = user
        run.save(update_fields=["published_at", "published_by"])
        sem.published_run = run
        sem.save(update_fields=["published_run"])
        audit(user, "publish", sem, f"run #{run.pk} published (replaces {('#' + str(previous)) if previous else 'nothing'})")
    return run


def match_requirements(line, semester):
    """Requirements that a submission line refers to (curriculum always governs counts/durations)."""
    qs = semester.requirements.filter(course=line.course, kind=line.kind)
    if line.batch_id:
        qs = qs.filter(batch_id=line.batch_id)
    elif line.section_id:
        qs = qs.filter(section_id=line.section_id) | semester.requirements.filter(
            course=line.course, kind=line.kind, batch__section_id=line.section_id
        )
    return list(qs.distinct().order_by("id"))


def line_review(sub):
    """Per-line matching + discrepancy messages for the admin review screen."""
    sem = sub.semester
    rows = []
    for line in sub.lines.select_related("course", "section", "batch"):
        reqs = match_requirements(line, sem)
        notes = []
        if not reqs:
            notes.append("No matching curriculum requirement — this line will not affect generation.")
        for r in reqs:
            if r.sessions_per_week != line.proposed_sessions or r.minutes_per_session != line.minutes_per_session:
                notes.append(
                    f"Discrepancy with {r}: curriculum requires {r.sessions_per_week} × {r.minutes_per_session} min; "
                    f"teacher proposed {line.proposed_sessions} × {line.minutes_per_session} min. Curriculum governs."
                )
        if sem.mode == Semester.Mode.FIXED and len(reqs) > 1:
            notes.append("Ambiguous in fixed mode (matches several requirements); specify section/batch or assign manually.")
        rows.append({"line": line, "requirements": reqs, "notes": notes})
    return rows


def approve_submission(sub, user):
    sem = sub.semester
    role = StaffingLink.Role.ASSIGNED if sem.mode == Semester.Mode.FIXED else StaffingLink.Role.ELIGIBLE
    now = timezone.now()
    created = 0
    with transaction.atomic():
        for row in line_review(sub):
            reqs = row["requirements"]
            if sem.mode == Semester.Mode.FIXED and len(reqs) != 1:
                continue
            for r in reqs:
                link, was_created = StaffingLink.objects.get_or_create(
                    requirement=r, faculty=sub.faculty, role=role,
                    defaults={"source": f"submission:{sub.pk}"},
                )
                link.approved, link.approved_by, link.approved_at = True, user, now
                link.save()
                created += int(was_created)
        sub.status = TeacherSubmission.Status.APPROVED
        sub.reviewed_by, sub.reviewed_at, sub.return_reason = user, now, ""
        sub.save()
        audit(user, "submission.approved", sem, f"{sub.faculty.faculty_id}: {created} new staffing link(s) ({role})")
    return created


def return_submission(sub, user, reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("A reason is required when returning a submission.")
    sub.status = TeacherSubmission.Status.RETURNED
    sub.return_reason = reason
    sub.reviewed_by, sub.reviewed_at = user, timezone.now()
    sub.save()
    audit(user, "submission.returned", sub.semester, f"{sub.faculty.faculty_id}: {reason}")


def proposal_totals(sub, lines=None):
    """Calculated weekly totals of a teacher's proposal vs the official policy (integer minutes)."""
    from .models import WorkloadPolicy, fmt_minutes

    lines = list(sub.lines.all()) if lines is None else lines
    by_kind = {"THEORY": [0, 0], "LAB": [0, 0], "TUTORIAL": [0, 0]}
    for l in lines:
        by_kind[l.kind][0] += l.proposed_sessions
        by_kind[l.kind][1] += l.proposed_sessions * l.minutes_per_session
    total = sum(v[1] for v in by_kind.values())
    pol = WorkloadPolicy.objects.filter(semester=sub.semester, faculty=sub.faculty, approved=True).first()
    msgs = []
    if pol is None:
        msgs.append("No approved workload policy is on record yet; the administrator sets it.")
    else:
        grand = total + pol.other_commitment_minutes
        if grand > pol.max_minutes:
            msgs.append(f"Proposal ({fmt_minutes(grand)} incl. other commitments) exceeds the maximum {fmt_minutes(pol.max_minutes)} by {grand - pol.max_minutes} min.")
        if grand < pol.min_minutes:
            msgs.append(f"Proposal ({fmt_minutes(grand)} incl. other commitments) is below the minimum {fmt_minutes(pol.min_minutes)} by {pol.min_minutes - grand} min.")
        if pol.exact_minutes is not None and grand != pol.exact_minutes:
            msgs.append(f"Policy sets an exact weekly total of {fmt_minutes(pol.exact_minutes)}; proposal differs by {grand - pol.exact_minutes:+d} min.")
        for kind, cap in (("THEORY", pol.theory_max_minutes), ("LAB", pol.lab_max_minutes), ("TUTORIAL", pol.tutorial_max_minutes)):
            if cap is not None and by_kind[kind][1] > cap:
                msgs.append(f"{kind.title()} proposal {fmt_minutes(by_kind[kind][1])} exceeds the {kind.lower()} cap {fmt_minutes(cap)}.")
    return {
        "by_kind": [(k.title(), v[0], v[1]) for k, v in by_kind.items()],
        "total_sessions": sum(v[0] for v in by_kind.values()),
        "total_minutes": total,
        "policy": pol,
        "messages": msgs,
        "note": "Final workload is computed from the official curriculum and the generated timetable, not from these proposals.",
    }
