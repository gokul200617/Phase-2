"""Durable, database-backed generation jobs.

``enqueue`` only freezes the snapshot and inserts a QUEUED row (fast, inside the request).
``manage.py run_worker`` claims QUEUED rows atomically and runs ``process_run`` outside the
request thread. A partial unique constraint prevents two active runs for one semester.
"""
import threading
import traceback

from django.conf import settings as dj_settings
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone

from .engine import diagnostics, solver as solver_mod
from .engine.preflight import run_preflight
from .engine.snapshot import build_snapshot
from .engine.validator import sessions_from_run, validate
from .models import CurriculumRequirement, Faculty, GenerationRun, Room, ScheduledSession, audit


class ActiveRunExists(Exception):
    pass


def enqueue(semester, user):
    snap = build_snapshot(semester)
    try:
        with transaction.atomic():
            run = GenerationRun.objects.create(
                semester=semester,
                status=GenerationRun.Status.QUEUED,
                created_by=user,
                snapshot={"inputs": snap["inputs"], "meta": snap["meta"]},
                input_hash=snap["hash"],
                settings=snap["settings"],
                solver_version=solver_mod.SOLVER_VERSION,
            )
    except IntegrityError:
        raise ActiveRunExists(f"A generation run for {semester.code} is already queued or running.")
    audit(user, "generate.queued", semester, f"run #{run.pk} input hash {snap['hash'][:12]}")
    return run


def _full_snapshot(run):
    return {"inputs": run.snapshot["inputs"], "settings": run.settings, "hash": run.input_hash}


class _Heartbeat(threading.Thread):
    def __init__(self, run_id, interval=10):
        super().__init__(daemon=True)
        self.run_id, self.interval = run_id, interval
        self.stop = threading.Event()

    def run(self):
        try:
            while not self.stop.wait(self.interval):
                try:
                    GenerationRun.objects.filter(pk=self.run_id, status=GenerationRun.Status.RUNNING).update(
                        heartbeat_at=timezone.now()
                    )
                except Exception:  # a missed heartbeat is tolerated; staleness uses a long cutoff
                    pass
        finally:
            connection.close()


def persist_sessions(run, sessions):
    inputs = run.snapshot["inputs"]
    req_by_id = {r["id"]: r for r in inputs["requirements"]}
    plist = sorted(inputs["periods"], key=lambda p: p["n"])
    nums = [p["n"] for p in plist]
    existing_reqs = set(CurriculumRequirement.objects.filter(id__in=req_by_id).values_list("id", flat=True))
    rooms = {r.id: r for r in Room.objects.filter(id__in={s["room"] for s in sessions})}
    with transaction.atomic():
        run.sessions.all().delete()
        for s in sessions:
            r = req_by_id[s["requirement"]]
            i = nums.index(s["start_period"])
            cells = plist[i : i + s["n_periods"]]
            obj = ScheduledSession.objects.create(
                run=run,
                requirement_id=r["id"] if r["id"] in existing_reqs else None,
                requirement_key=r["id"],
                session_index=s["index"],
                day=s["day"],
                start_period=s["start_period"],
                n_periods=s["n_periods"],
                start_minute=cells[0]["start"],
                end_minute=cells[-1]["end"],
                room=rooms[s["room"]],
                course_code=r["course_code"],
                course_title=r["course_title"],
                kind=r["kind"],
                target_label=r["target"]["label"],
                section_ids=r["section_ids"],
                batch_ids=r["batch_ids"],
            )
            obj.faculty.set(Faculty.objects.filter(id__in=s["faculty"]))


def validate_run(run):
    report = validate(run.snapshot["inputs"], sessions_from_run(run))
    return report


def process_run(run, solve=None):
    """Execute one claimed run. ``solve`` is injectable for tests (defaults to CP-SAT)."""
    solve = solve or solver_mod.solve
    interval = getattr(dj_settings, "TIMETABLE_HEARTBEAT_SECONDS", 10)
    hb = _Heartbeat(run.pk, interval)
    if interval > 0:
        hb.start()
    try:
        snap = _full_snapshot(run)
        pre = run_preflight(snap)
        run.preflight = pre
        if not pre["ok"]:
            run.status = GenerationRun.Status.FAILED
            run.outcome = GenerationRun.Outcome.INPUT_INVALID
            run.error_message = f"{len(pre['errors'])} preflight error(s); solver not started."
            return
        result = solve(snap)
        run.objective = result.objective
        run.diagnostics = {"stats": result.stats}
        if result.outcome in ("OPTIMAL", "FEASIBLE"):
            persist_sessions(run, result.sessions)
            report = validate_run(run)
            run.validation_passed = report["passed"]
            run.validation_report = report
            run.outcome = result.outcome
            run.status = GenerationRun.Status.COMPLETED
        elif result.outcome == "INFEASIBLE":
            run.outcome = GenerationRun.Outcome.INFEASIBLE
            run.status = GenerationRun.Status.COMPLETED
            per_try = max(2.0, min(10.0, float(run.settings.get("time_limit_s", 60)) / 6))
            run.diagnostics = {"stats": result.stats, **diagnostics.suggest(snap, per_try)}
        elif result.outcome == "TIMEOUT":
            run.outcome = GenerationRun.Outcome.TIMEOUT
            run.status = GenerationRun.Status.COMPLETED
            run.diagnostics = {
                "stats": result.stats,
                "suggestions": ["No solution was found within the time limit; this does not prove infeasibility. "
                                "Increase the time limit or review tight constraints."],
            }
        else:
            run.outcome = GenerationRun.Outcome.ERROR
            run.status = GenerationRun.Status.FAILED
            run.error_message = result.message or "solver error"
    except Exception:
        run.outcome = GenerationRun.Outcome.ERROR
        run.status = GenerationRun.Status.FAILED
        run.error_message = traceback.format_exc()[-4000:]
        ScheduledSession.objects.filter(run=run).delete()  # never leave a partial candidate
    finally:
        hb.stop.set()
        run.finished_at = timezone.now()
        run.save()
        audit(run.created_by, "generate.finished", run.semester, f"run #{run.pk}: {run.status} / {run.outcome}")


def claim_next():
    for run in GenerationRun.objects.filter(status=GenerationRun.Status.QUEUED).order_by("created_at", "id"):
        now = timezone.now()
        if GenerationRun.objects.filter(pk=run.pk, status=GenerationRun.Status.QUEUED).update(
            status=GenerationRun.Status.RUNNING, started_at=now, heartbeat_at=now
        ):
            run.refresh_from_db()
            return run
    return None


def recover_stale():
    cutoff = timezone.now() - timezone.timedelta(seconds=dj_settings.TIMETABLE_STALE_RUN_SECONDS)
    n = 0
    for run in GenerationRun.objects.filter(status=GenerationRun.Status.RUNNING, heartbeat_at__lt=cutoff):
        ScheduledSession.objects.filter(run=run).delete()
        run.status = GenerationRun.Status.FAILED
        run.outcome = GenerationRun.Outcome.ERROR
        run.error_message = "Worker stopped responding (no heartbeat); run marked failed. Generate again."
        run.finished_at = timezone.now()
        run.save()
        n += 1
    return n


def work_once():
    close_old_connections()
    recover_stale()
    run = claim_next()
    if run is None:
        return None
    process_run(run)
    return run
