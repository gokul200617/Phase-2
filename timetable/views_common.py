"""Timetable views shared by both roles. Every view reads ``ScheduledSession`` rows of one run.

Authorisation (server side):
- admins: any view of any run of any semester (published or candidate preview);
- teachers: only the *published* run; faculty view only for their own faculty record;
  section/batch/room/lab views of the published timetable are institution-wide (non-private).
"""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from .models import DAY_NAMES, Batch, Faculty, GenerationRun, Room, ScheduledSession, Section, Semester
from .permissions import faculty_of, is_admin, signed_in_required

KINDS = ("section", "batch", "faculty", "room", "lab")


def home(request):
    if not request.user.is_authenticated:
        return redirect("login")
    if is_admin(request.user):
        return redirect("admin_dashboard")
    if faculty_of(request.user):
        return redirect("teacher_dashboard")
    raise PermissionDenied("No role assigned to this account")


def resolve_run(request, semester):
    """The run whose records are shown. Non-admins may only see the published run."""
    run_id = request.GET.get("run")
    if run_id:
        if not is_admin(request.user):
            raise PermissionDenied("Only administrators can preview unpublished candidates")
        run = get_object_or_404(GenerationRun, pk=run_id, semester=semester)
        if not run.has_candidate:
            raise Http404("This run has no candidate timetable")
        return run
    return semester.published_run


def authorize_view(request, kind, key):
    if kind not in KINDS:
        raise Http404()
    if is_admin(request.user):
        return
    me = faculty_of(request.user)
    if me is None:
        raise PermissionDenied()
    if kind == "faculty" and int(key) != me.id:
        raise PermissionDenied("Teachers can view only their own faculty timetable")


def sessions_for(run, kind, key):
    if run is None:
        return []
    qs = ScheduledSession.objects.filter(run=run).select_related("room").prefetch_related("faculty").order_by(
        "day", "start_period", "course_code", "id"
    )
    key = int(key)
    if kind == "faculty":
        return list(qs.filter(faculty__id=key))
    if kind in ("room", "lab"):
        return list(qs.filter(room_id=key))
    rows = list(qs)  # JSON list membership filtered in Python (portable across SQLite/PostgreSQL)
    if kind == "section":
        return [s for s in rows if key in s.section_ids]
    if kind == "batch":
        return [s for s in rows if key in s.batch_ids]
    return []


def entity_label(semester, kind, key):
    key = int(key)
    if kind == "section":
        return f"Section {get_object_or_404(Section, pk=key, semester=semester).code}"
    if kind == "batch":
        return f"Batch {get_object_or_404(Batch, pk=key, section__semester=semester)}"
    if kind == "faculty":
        f = get_object_or_404(Faculty, pk=key)
        return f"{f.faculty_id} – {f.name}"
    r = get_object_or_404(Room, pk=key)
    if kind == "lab" and r.kind != Room.RoomKind.LAB:
        raise Http404("Not a lab")
    return f"{'Lab' if kind == 'lab' else 'Room'} {r.code}"


def build_grid(run, sessions):
    snap = run.snapshot["inputs"] if run else None
    if not snap:
        return None
    periods = sorted(snap["periods"], key=lambda p: p["n"])
    nums = [p["n"] for p in periods]
    cells = {}
    for s in sessions:
        i = nums.index(s.start_period)
        for k, n in enumerate(nums[i : i + s.n_periods]):
            cells.setdefault((s.day, n), []).append({"s": s, "start": k == 0})
    rows = []
    for d in snap["semester"]["days"]:
        rows.append({"day": DAY_NAMES[d], "cells": [cells.get((d, n), []) for n in nums]})
    header = []
    for a, b in zip([None] + periods, periods):
        header.append({"p": b, "break_before": a is not None and a["end"] != b["start"]})
    return {"header": header, "rows": rows}


def choices(semester):
    return {
        "section": [(s.id, s.code) for s in semester.sections.all()],
        "batch": [(b.id, str(b)) for b in Batch.objects.filter(section__semester=semester).select_related("section")],
        "room": [(r.id, r.code) for r in Room.objects.filter(active=True)],
        "lab": [(r.id, r.code) for r in Room.objects.filter(active=True, kind=Room.RoomKind.LAB)],
    }


@signed_in_required
def timetable_index(request, semester_id):
    semester = get_object_or_404(Semester, pk=semester_id)
    run = resolve_run(request, semester)
    kind, _, key = (request.GET.get("r") or "").partition(":")
    if kind in KINDS and key.isdigit():
        url = f"/timetable/{semester.id}/{kind}/{key}/"
        if request.GET.get("run"):
            url += f"?run={run.pk}"
        return redirect(url)
    opts = choices(semester)
    if is_admin(request.user):
        opts["faculty"] = [(f.id, f.faculty_id) for f in Faculty.objects.filter(active=True)]
    else:
        me = faculty_of(request.user)
        opts["faculty"] = [(me.id, me.faculty_id)]
    return render(request, "timetable/tt_index.html", {"semester": semester, "run": run, "opts": opts,
                                                       "preview": bool(request.GET.get("run"))})


@signed_in_required
def timetable_view(request, semester_id, kind, key):
    semester = get_object_or_404(Semester, pk=semester_id)
    authorize_view(request, kind, key)
    run = resolve_run(request, semester)
    label = entity_label(semester, kind, key)
    sessions = sessions_for(run, kind, key)
    grid = build_grid(run, sessions)
    total = sum(s.end_minute - s.start_minute for s in sessions)
    return render(
        request,
        "timetable/tt_view.html",
        {
            "semester": semester, "run": run, "kind": kind, "key": key, "label": label, "grid": grid,
            "sessions": sessions, "total_minutes": total, "preview": bool(request.GET.get("run")),
        },
    )


@login_required
def api_sessions(request, semester_id):
    """JSON API: same records and the same authorisation as the HTML views."""
    semester = get_object_or_404(Semester, pk=semester_id)
    if not is_admin(request.user) and faculty_of(request.user) is None:
        raise PermissionDenied()
    kind, key = request.GET.get("kind"), request.GET.get("key")
    if not kind or not key or not key.isdigit():
        return JsonResponse({"error": "kind and numeric key are required"}, status=400)
    authorize_view(request, kind, key)
    run = resolve_run(request, semester)
    data = [
        {
            "course_code": s.course_code, "course_title": s.course_title, "kind": s.kind, "target": s.target_label,
            "day": DAY_NAMES[s.day], "start": f"{s.start_minute // 60:02d}:{s.start_minute % 60:02d}",
            "end": f"{s.end_minute // 60:02d}:{s.end_minute % 60:02d}", "room": s.room.code,
            "faculty_ids": sorted(f.faculty_id for f in s.faculty.all()), "session_index": s.session_index,
        }
        for s in sessions_for(run, kind, key)
    ]
    return JsonResponse({"semester": semester.code, "run": run.pk if run else None,
                         "published": bool(run and semester.published_run_id == run.pk), "sessions": data})
