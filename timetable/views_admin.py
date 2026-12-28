"""Administrator workflow screens (setup CRUD lives in the Django admin 'Setup' site)."""
from collections import defaultdict

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import jobs, services
from .engine.preflight import run_preflight
from .engine.snapshot import build_snapshot
from .forms import ReturnForm
from .models import (
    DAY_NAMES,
    AuditLog,
    Faculty,
    GenerationRun,
    Semester,
    TeacherSubmission,
    WorkloadPolicy,
)
from .permissions import admin_required


@admin_required
def dashboard(request):
    sems = []
    for s in Semester.objects.all():
        staffed = WorkloadPolicy.objects.filter(semester=s).count()
        approved = s.submissions.filter(status=TeacherSubmission.Status.APPROVED).count()
        sems.append({
            "semester": s,
            "submitted": s.submissions.filter(status=TeacherSubmission.Status.SUBMITTED).count(),
            "approved": approved,
            "faculty_total": staffed,
            "approved_pct": round(100 * approved / staffed) if staffed else 0,
            "requirements": s.requirements.count(),
            "sessions": sum(r.sessions_per_week for r in s.requirements.all()),
            "last_run": s.runs.first(),
        })
    awaiting = TeacherSubmission.objects.filter(status=TeacherSubmission.Status.SUBMITTED).select_related("faculty", "semester")
    stats = {
        "semesters": len(sems),
        "faculty": Faculty.objects.filter(active=True).count(),
        "awaiting": awaiting.count(),
        "published": Semester.objects.exclude(published_run=None).count(),
        "sessions": sum(r["sessions"] for r in sems),
    }
    recent = AuditLog.objects.select_related("actor", "semester")[:7]
    return render(request, "timetable/admin_dashboard.html",
                  {"sems": sems, "stats": stats, "awaiting": awaiting[:6], "recent": recent})


@admin_required
def semester_overview(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    subs = {s.faculty_id: s for s in sem.submissions.select_related("faculty", "reviewed_by")}
    fac_ids = set(subs) | set(WorkloadPolicy.objects.filter(semester=sem).values_list("faculty_id", flat=True))
    rows = [{"faculty": f, "sub": subs.get(f.id)} for f in Faculty.objects.filter(id__in=fac_ids)]
    status_filter = request.GET.get("status")
    if status_filter:
        rows = [r for r in rows if (r["sub"].status if r["sub"] else "NONE") == status_filter]
    active = sem.runs.filter(status__in=GenerationRun.ACTIVE).first()
    return render(request, "timetable/admin_semester.html", {
        "semester": sem, "rows": rows, "runs": sem.runs.select_related("created_by", "published_by")[:20],
        "active": active, "status_filter": status_filter, "statuses": TeacherSubmission.Status.choices,
    })


@admin_required
def submission_review(request, semester_id, submission_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    sub = get_object_or_404(TeacherSubmission, pk=submission_id, semester=sem)
    form = ReturnForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if sub.status != TeacherSubmission.Status.SUBMITTED:
            messages.error(request, "Only submitted submissions can be approved or returned.")
        elif action == "approve":
            n = services.approve_submission(sub, request.user)
            messages.success(request, f"Approved. {n} new staffing link(s) recorded.")
            return redirect("admin_semester", semester_id=sem.id)
        elif action == "return":
            form = ReturnForm(request.POST)
            if form.is_valid():
                services.return_submission(sub, request.user, form.cleaned_data["reason"])
                messages.success(request, "Returned to the teacher with your reason.")
                return redirect("admin_semester", semester_id=sem.id)
    unavailable = {(u.day, u.period) for u in sub.unavailable.all()}
    periods = list(sem.periods.order_by("number"))
    grid = [{"day": DAY_NAMES[d], "cells": [(d, p.number) in unavailable for p in periods]} for d in sem.days()]
    return render(request, "timetable/admin_review.html", {
        "semester": sem, "sub": sub, "review": services.line_review(sub), "totals": services.proposal_totals(sub),
        "periods": periods, "grid": grid, "form": form,
    })


@admin_required
def preflight(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    snap = build_snapshot(sem)
    result = run_preflight(snap)
    return render(request, "timetable/admin_preflight.html", {"semester": sem, "result": result, "hash": snap["hash"],
                                                              "n_req": len(snap["inputs"]["requirements"]),
                                                              "n_sessions": sum(r["sessions"] for r in snap["inputs"]["requirements"])})


@admin_required
@require_POST
def generate(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    try:
        run = jobs.enqueue(sem, request.user)
    except jobs.ActiveRunExists as exc:
        messages.error(request, str(exc))
        return redirect("admin_semester", semester_id=sem.id)
    messages.success(request, f"Run #{run.pk} queued. The background worker will pick it up.")
    return redirect("admin_run", run_id=run.pk)


def _publish_reasons(run):
    try:
        return services.check_publishable(run)
    except Exception as exc:  # pragma: no cover
        return [f"Could not evaluate publishability: {exc}"]


@admin_required
def run_detail(request, run_id):
    run = get_object_or_404(GenerationRun.objects.select_related("semester", "created_by", "published_by"), pk=run_id)
    reasons = _publish_reasons(run) if run.has_candidate else []
    meta = run.snapshot.get("meta", {})
    return render(request, "timetable/admin_run.html", {
        "run": run, "semester": run.semester, "reasons": reasons, "active": run.status in GenerationRun.ACTIVE,
        "is_published": run.semester.published_run_id == run.pk, "meta": meta,
        "n_sessions": run.sessions.count(),
    })


@admin_required
@require_POST
def publish(request, run_id):
    run = get_object_or_404(GenerationRun, pk=run_id)
    try:
        services.publish(run, request.user)
        messages.success(request, f"Run #{run.pk} is now the published timetable for {run.semester.code}.")
    except services.PublishError as exc:
        messages.error(request, f"Not published: {exc}")
    return redirect("admin_run", run_id=run.pk)


@admin_required
def workload(request, run_id):
    run = get_object_or_404(GenerationRun.objects.select_related("semester"), pk=run_id)
    counts = defaultdict(lambda: defaultdict(int))
    for s in run.sessions.prefetch_related("faculty"):
        for f in s.faculty.all():
            counts[f.id][s.kind] += 1
            counts[f.id]["ALL"] += 1
    rows = []
    for w in run.validation_report.get("workload", []):
        rows.append({**w, "counts": dict(counts.get(w["faculty"], {}))})
    q = request.GET.get("q", "").strip().lower()
    if q:
        rows = [r for r in rows if q in r["faculty_id"].lower() or q in r["name"].lower()]
    return render(request, "timetable/admin_workload.html", {"run": run, "semester": run.semester, "rows": rows, "q": q})


@admin_required
def audit_log(request, semester_id):
    sem = get_object_or_404(Semester, pk=semester_id)
    entries = AuditLog.objects.filter(semester=sem).select_related("actor")[:500]
    return render(request, "timetable/admin_audit.html", {"semester": sem, "entries": entries})
