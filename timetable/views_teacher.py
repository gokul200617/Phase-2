"""Teacher screens. A teacher only ever touches their own submission (looked up via request.faculty)."""
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import services
from .forms import LineFormSet, SubmissionHeaderForm
from .models import DAY_NAMES, Semester, SubmissionLine, SubmissionUnavailability, TeacherSubmission, WorkloadPolicy, audit
from .permissions import teacher_required
from .views_common import build_grid, sessions_for


@teacher_required
def dashboard(request):
    fac = request.faculty
    rows = []
    for sem in Semester.objects.all():
        sub = TeacherSubmission.objects.filter(semester=sem, faculty=fac).first()
        pol = WorkloadPolicy.objects.filter(semester=sem, faculty=fac, approved=True).first()
        mine = sessions_for(sem.published_run, "faculty", fac.id)
        minutes = sum(s.end_minute - s.start_minute for s in mine)
        rows.append({"semester": sem, "submission": sub, "policy": pol, "sessions": mine, "minutes": minutes,
                     "load_pct": min(100, round(100 * minutes / pol.max_minutes)) if pol and pol.max_minutes else 0})
    current = rows[-1] if rows else None
    upcoming = []
    if current and current["sessions"]:
        upcoming = sorted(current["sessions"], key=lambda s: (s.day, s.start_minute))[:6]
    return render(request, "timetable/teacher_dashboard.html",
                  {"faculty": fac, "rows": rows, "current": current, "upcoming": upcoming})


def _availability_grid(sem, unavailable):
    periods = list(sem.periods.order_by("number"))
    rows = []
    for d in sem.days():
        rows.append({"d": d, "day": DAY_NAMES[d], "cells": [{"p": p.number, "off": (d, p.number) in unavailable} for p in periods]})
    return periods, rows


@teacher_required
def submission(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    fac = request.faculty
    sub, _ = TeacherSubmission.objects.get_or_create(semester=sem, faculty=fac)
    editable = sub.editable_by_teacher
    unavailable = {(u.day, u.period) for u in sub.unavailable.all()}
    qs = SubmissionLine.objects.filter(submission=sub).select_related("course", "section", "batch")

    if request.method == "POST":
        if not editable:
            messages.error(request, f"This submission is {sub.get_status_display().lower()} and can no longer be edited.")
            return redirect("teacher_submission", semester_id=sem.id)
        header = SubmissionHeaderForm(request.POST, instance=sub)
        formset = LineFormSet(request.POST, queryset=qs, semester=sem)
        valid_days = set(sem.days())
        valid_periods = set(sem.periods.values_list("number", flat=True))
        new_unavail = set()
        for key in request.POST.getlist("unavailable"):
            try:
                d, p = (int(x) for x in key.split("-"))
            except ValueError:
                continue
            if d in valid_days and p in valid_periods:
                new_unavail.add((d, p))
        if header.is_valid() and formset.is_valid():
            with transaction.atomic():
                header.save()
                for form in formset.forms:
                    if not form.has_changed() and not form.instance.pk:
                        continue
                    if form in formset.deleted_forms:
                        if form.instance.pk:
                            form.instance.delete()
                        continue
                    line = form.save(commit=False)
                    line.submission = sub  # never trust a posted submission id
                    line.save()
                sub.unavailable.all().delete()
                SubmissionUnavailability.objects.bulk_create(
                    [SubmissionUnavailability(submission=sub, day=d, period=p) for d, p in sorted(new_unavail)]
                )
                if "submit" in request.POST:
                    if not sub.lines.exists():
                        messages.error(request, "Add at least one course line before submitting.")
                        return redirect("teacher_submission", semester_id=sem.id)
                    sub.status = TeacherSubmission.Status.SUBMITTED
                    sub.submitted_at = timezone.now()
                    sub.save()
                    audit(request.user, "submission.submitted", sem, fac.faculty_id)
                    messages.success(request, "Submitted for review.")
                else:
                    sub.status = TeacherSubmission.Status.DRAFT if sub.status == TeacherSubmission.Status.DRAFT else sub.status
                    sub.save()
                    messages.success(request, "Draft saved.")
            return redirect("teacher_submission", semester_id=sem.id)
        unavailable = new_unavail
        messages.error(request, "Please correct the errors below.")
    else:
        header = SubmissionHeaderForm(instance=sub)
        formset = LineFormSet(queryset=qs, semester=sem)

    if not editable:
        for f in list(header.fields.values()):
            f.disabled = True
    periods, grid = _availability_grid(sem, unavailable)
    totals = services.proposal_totals(sub)
    review = services.line_review(sub)
    return render(
        request,
        "timetable/teacher_submission.html",
        {
            "semester": sem, "faculty": fac, "sub": sub, "editable": editable, "header": header, "formset": formset,
            "periods": periods, "grid": grid, "totals": totals, "review": review,
        },
    )


@teacher_required
def my_timetable(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    run = sem.published_run
    sessions = sessions_for(run, "faculty", request.faculty.id)
    return render(
        request,
        "timetable/tt_view.html",
        {
            "semester": sem, "run": run, "kind": "faculty", "key": request.faculty.id,
            "label": f"{request.faculty.faculty_id} – {request.faculty.name}", "grid": build_grid(run, sessions),
            "sessions": sessions, "total_minutes": sum(s.end_minute - s.start_minute for s in sessions), "preview": False,
        },
    )
