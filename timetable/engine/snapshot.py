"""Build a canonical, frozen snapshot of the *approved* inputs of a semester.

The snapshot is plain JSON with every list sorted, so its SHA-256 hash is stable. Only the
``inputs`` part is hashed; ``meta`` records who approved what (audit) and does not affect the hash.
"""
import hashlib
import json

from ..models import (
    CurriculumRequirement,
    Faculty,
    FixedEvent,
    ResourceBooking,
    Room,
    Semester,
    StaffingLink,
    TeacherSubmission,
    WorkloadPolicy,
)

SNAPSHOT_VERSION = 1


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def hash_inputs(inputs: dict) -> str:
    return hashlib.sha256(canonical_json(inputs).encode("ascii")).hexdigest()


def _user(u):
    return u.username if u else None


def _iso(dt):
    return dt.isoformat() if dt else None


def section_units(section):
    batches = sorted(section.batches.all(), key=lambda b: b.id)
    if batches:
        return [f"B{b.id}" for b in batches]
    return [f"S{section.id}"]


def build_snapshot(semester: Semester) -> dict:
    sem = semester
    periods = [
        {"n": p.number, "start": p.start_minute, "end": p.end_minute, "band": p.band}
        for p in sem.periods.order_by("number")
    ]
    days = sem.days()

    sections = []
    units = []
    for s in sem.sections.prefetch_related("batches").order_by("id"):
        sec_units = section_units(s)
        units.extend(sec_units)
        sections.append(
            {
                "id": s.id,
                "code": s.code,
                "strength": s.strength,
                "units": sec_units,
                "batches": [{"id": b.id, "code": b.code, "strength": b.strength} for b in s.batches.order_by("id")],
            }
        )
    sec_by_id = {s["id"]: s for s in sections}

    electives = []
    for e in sem.elective_groups.prefetch_related("sections", "batches").order_by("id"):
        u = set()
        sec_ids = set()
        batch_ids = set()
        for s in e.sections.all():
            u.update(sec_by_id[s.id]["units"])
            sec_ids.add(s.id)
            batch_ids.update(b["id"] for b in sec_by_id[s.id]["batches"])
        for b in e.batches.all():
            u.add(f"B{b.id}")
            sec_ids.add(b.section_id)
            batch_ids.add(b.id)
        electives.append(
            {
                "id": e.id,
                "code": e.code,
                "strength": e.strength,
                "units": sorted(u),
                "section_ids": sorted(sec_ids),
                "batch_ids": sorted(batch_ids),
            }
        )
    el_by_id = {e["id"]: e for e in electives}

    rooms = []
    for r in Room.objects.filter(active=True).prefetch_related("equipment").order_by("id"):
        rooms.append(
            {
                "id": r.id,
                "code": r.code,
                "kind": r.kind,
                "capacity": r.capacity,
                "equipment": sorted(eq.code for eq in r.equipment.all()),
            }
        )

    bookings = [
        {
            "id": b.id,
            "room": b.room_id,
            "day": b.day,
            "start_period": b.start_period,
            "n_periods": b.n_periods,
            "booked_by": b.booked_by,
        }
        for b in ResourceBooking.objects.filter(semester=sem).order_by("id")
    ]

    fixed_events = []
    for fe in FixedEvent.objects.filter(semester=sem).prefetch_related("sections", "batches", "faculty", "rooms").order_by("id"):
        u = set()
        for s in fe.sections.all():
            u.update(sec_by_id[s.id]["units"])
        for b in fe.batches.all():
            u.add(f"B{b.id}")
        fixed_events.append(
            {
                "id": fe.id,
                "title": fe.title,
                "day": fe.day,
                "start_period": fe.start_period,
                "n_periods": fe.n_periods,
                "all": fe.applies_to_all,
                "units": sorted(u),
                "faculty": sorted(f.id for f in fe.faculty.all()),
                "rooms": sorted(r.id for r in fe.rooms.all()),
                "counts_toward_workload": fe.counts_toward_workload,
            }
        )

    role = StaffingLink.Role.ASSIGNED if sem.mode == Semester.Mode.FIXED else StaffingLink.Role.ELIGIBLE
    requirements = []
    meta_req = {}
    unapproved_requirements = []
    staffed_faculty = set()
    for r in (
        CurriculumRequirement.objects.filter(semester=sem)
        .select_related("course", "section", "batch", "elective_group", "approved_by")
        .prefetch_related("required_equipment", "allowed_rooms", "staffing", "pins")
        .order_by("id")
    ):
        if not r.approved:
            unapproved_requirements.append({"id": r.id, "label": str(r)})
            continue
        if r.section_id:
            target = {"type": "section", "id": r.section_id, "label": f"Section {r.section.code}"}
            req_units = sec_by_id[r.section_id]["units"]
            section_ids = [r.section_id]
            batch_ids = [b["id"] for b in sec_by_id[r.section_id]["batches"]]
            strength = r.section.strength
        elif r.batch_id:
            target = {"type": "batch", "id": r.batch_id, "label": f"Batch {r.batch.section.code}/{r.batch.code}"}
            req_units = [f"B{r.batch_id}"]
            section_ids = [r.batch.section_id]
            batch_ids = [r.batch_id]
            strength = r.batch.strength
        elif r.elective_group_id:
            el = el_by_id[r.elective_group_id]
            target = {"type": "elective", "id": r.elective_group_id, "label": f"Elective {el['code']}"}
            req_units = el["units"]
            section_ids = el["section_ids"]
            batch_ids = el["batch_ids"]
            strength = el["strength"]
        else:
            target = {"type": "none", "id": None, "label": "(no target)"}
            req_units, section_ids, batch_ids, strength = [], [], [], 0

        links = [l for l in r.staffing.all() if l.role == role and l.approved]
        staff = sorted({l.faculty_id for l in links})
        staffed_faculty.update(staff)
        requirements.append(
            {
                "id": r.id,
                "course_code": r.course.code,
                "course_title": r.course.title,
                "kind": r.kind,
                "target": target,
                "units": sorted(req_units),
                "section_ids": sorted(section_ids),
                "batch_ids": sorted(batch_ids),
                "strength": strength,
                "sessions": r.sessions_per_week,
                "minutes": r.minutes_per_session,
                "room_kind": r.room_kind,
                "equipment": sorted(eq.code for eq in r.required_equipment.all()),
                "allowed_rooms": sorted(rm.id for rm in r.allowed_rooms.all()),
                "staff_count": r.staff_count,
                "priority": r.priority,
                "preferred_band": r.preferred_band,
                "continuity": r.continuity,
                "staff": staff,
                "pins": sorted(
                    (
                        {"index": p.session_index, "day": p.day, "start_period": p.start_period, "room": p.room_id}
                        for p in r.pins.all()
                    ),
                    key=lambda p: p["index"],
                ),
            }
        )
        meta_req[str(r.id)] = {
            "approved_by": _user(r.approved_by),
            "approved_at": _iso(r.approved_at),
            "staffing_approved_by": sorted({_user(l.approved_by) or "" for l in links}),
        }

    # Faculty: everyone active who is staffed, has a policy, or a fixed commitment this semester.
    policy_by_fac = {
        p.faculty_id: p for p in WorkloadPolicy.objects.filter(semester=sem).select_related("approved_by")
    }
    fe_fac = {f for fe in fixed_events for f in fe["faculty"]}
    fac_ids = staffed_faculty | set(policy_by_fac) | fe_fac
    submissions = {
        s.faculty_id: s
        for s in TeacherSubmission.objects.filter(semester=sem).prefetch_related("unavailable").select_related("reviewed_by")
    }
    period_minutes = {p["n"]: p["end"] - p["start"] for p in periods}
    faculty = []
    meta_fac = {}
    for f in Faculty.objects.filter(id__in=fac_ids).order_by("id"):
        pol = policy_by_fac.get(f.id)
        sub = submissions.get(f.id)
        approved_sub = sub is not None and sub.status == TeacherSubmission.Status.APPROVED
        unavailable = (
            sorted([u.day, u.period] for u in sub.unavailable.all()) if approved_sub else []
        )
        fixed_commit = 0
        for fe in fixed_events:
            if fe["counts_toward_workload"] and f.id in fe["faculty"]:
                fixed_commit += sum(
                    period_minutes.get(fe["start_period"] + k, 0) for k in range(fe["n_periods"])
                )
        policy = None
        if pol is not None and pol.approved:
            policy = {
                "min": pol.min_minutes,
                "max": pol.max_minutes,
                "exact": pol.exact_minutes,
                "theory_max": pol.theory_max_minutes,
                "lab_max": pol.lab_max_minutes,
                "tutorial_max": pol.tutorial_max_minutes,
                "daily_max": pol.daily_max_minutes,
                "consecutive_max": pol.max_consecutive_minutes,
                "other": pol.other_commitment_minutes,
            }
        faculty.append(
            {
                "id": f.id,
                "faculty_id": f.faculty_id,
                "name": f.name,
                "active": f.active,
                "approved_submission": approved_sub,
                "unavailable": unavailable,
                "policy": policy,
                "policy_unapproved": pol is not None and not pol.approved,
                "fixed_commitment_minutes": fixed_commit,
            }
        )
        meta_fac[str(f.id)] = {
            "faculty_id": f.faculty_id,
            "submission_status": sub.status if sub else None,
            "submission_reviewed_by": _user(sub.reviewed_by) if sub else None,
            "submission_reviewed_at": _iso(sub.reviewed_at) if sub else None,
            "policy_approved_by": _user(pol.approved_by) if pol else None,
            "policy_source": pol.source_note if pol else None,
        }

    inputs = {
        "version": SNAPSHOT_VERSION,
        "semester": {
            "id": sem.id,
            "code": sem.code,
            "mode": sem.mode,
            "days": days,
            "credit_policy": sem.credit_policy,
            "credit_pct": {
                "THEORY": sem.theory_credit_pct,
                "LAB": sem.lab_credit_pct,
                "TUTORIAL": sem.tutorial_credit_pct,
            },
            "require_approved_submission": sem.require_approved_submission,
        },
        "periods": periods,
        "units": sorted(units),
        "sections": sections,
        "electives": electives,
        "rooms": rooms,
        "bookings": bookings,
        "fixed_events": fixed_events,
        "requirements": requirements,
        "unapproved_requirements": unapproved_requirements,
        "faculty": faculty,
    }
    settings = {
        "objective_order": [t.strip() for t in sem.objective_order.split(",") if t.strip()],
        "time_limit_s": sem.solver_time_limit_s,
        "seed": sem.solver_seed,
        "reproducible": sem.reproducible,
    }
    return {
        "inputs": inputs,
        "settings": settings,
        "hash": hash_inputs(inputs),
        "meta": {"requirements": meta_req, "faculty": meta_fac},
    }


# ---- helpers shared by preflight / solver / validator (pure functions over the snapshot) ----

def credit_scaled(inputs, kind, minutes):
    """Workload credit in hundredths of a minute (exact integer)."""
    sem = inputs["semester"]
    pct = 100 if sem["credit_policy"] == "ACTUAL" else sem["credit_pct"][kind]
    return minutes * pct


def valid_starts(inputs, minutes):
    """All (day, start_period, n_periods) whose contiguous periods sum to exactly ``minutes``."""
    periods = inputs["periods"]
    out = []
    for d in inputs["semester"]["days"]:
        for i, p in enumerate(periods):
            total = 0
            j = i
            while j < len(periods):
                if j > i and periods[j]["start"] != periods[j - 1]["end"]:
                    break  # a break/gap: sessions may not span it
                total += periods[j]["end"] - periods[j]["start"]
                if total >= minutes:
                    break
                j += 1
            if total == minutes and j < len(periods):
                out.append((d, p["n"], j - i + 1))
    return out
