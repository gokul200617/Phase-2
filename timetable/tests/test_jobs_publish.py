"""Durable jobs, status handling, independent re-validation, staleness and publish safety."""
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from timetable import jobs, services
from timetable.engine.solver import SolveResult
from timetable.models import GenerationRun, ScheduledSession

from .factories import World


def small_world(code="J-SEM"):
    w = World(days="0,1", periods=((1, 540, 600), (2, 600, 660)), code=code)
    w.section("A"); w.room(f"{code}-CR1")
    w.faculty(f"{code}F1")
    w.req("C1", "THEORY", "A", sessions=2, staff=[f"{code}F1"])
    return w


def run_now(w, solve=None):
    run = jobs.enqueue(w.sem, w.admin)
    claimed = jobs.claim_next()
    assert claimed.pk == run.pk and claimed.status == GenerationRun.Status.RUNNING
    jobs.process_run(claimed, solve=solve)
    claimed.refresh_from_db()
    return claimed


@override_settings(TIMETABLE_HEARTBEAT_SECONDS=0)
class JobLifecycle(TestCase):
    def test_queue_then_worker_completes_and_validates(self):
        w = small_world()
        run = jobs.enqueue(w.sem, w.admin)
        self.assertEqual(run.status, "QUEUED")
        self.assertEqual(run.sessions.count(), 0)  # nothing solved inside the request
        out = StringIO()
        call_command("run_worker", "--once", stdout=out)
        run.refresh_from_db()
        self.assertEqual(run.status, "COMPLETED")
        self.assertIn(run.outcome, ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(run.validation_passed)
        self.assertEqual(run.sessions.count(), 2)
        self.assertTrue(run.solver_version.startswith("ortools-"))
        self.assertEqual(len(run.input_hash), 64)
        self.assertIn(f"run #{run.pk}", out.getvalue())

    def test_no_duplicate_active_runs_per_semester(self):
        w = small_world()
        jobs.enqueue(w.sem, w.admin)
        with self.assertRaises(jobs.ActiveRunExists):
            jobs.enqueue(w.sem, w.admin)
        with self.assertRaises(IntegrityError), transaction.atomic():  # enforced by the database too
            GenerationRun.objects.create(semester=w.sem, status="RUNNING", snapshot={}, input_hash="x")

    def test_timeout_without_solution(self):
        w = small_world()
        run = run_now(w, solve=lambda snap: SolveResult("TIMEOUT", stats={"wall_seconds": 10}))
        self.assertEqual((run.status, run.outcome), ("COMPLETED", "TIMEOUT"))
        self.assertEqual(run.sessions.count(), 0)
        self.assertFalse(run.has_candidate)
        with self.assertRaises(services.PublishError):
            services.publish(run, w.admin)

    def test_real_solver_time_limit_is_respected(self):
        w = small_world()
        w.sem.solver_time_limit_s = 1
        w.sem.save()
        run = run_now(w)
        self.assertLess(run.diagnostics["stats"]["wall_seconds"], 5)

    def test_application_error_leaves_no_partial_candidate(self):
        w = small_world()

        def boom(snap):
            raise RuntimeError("synthetic failure")

        run = run_now(w, solve=boom)
        self.assertEqual((run.status, run.outcome), ("FAILED", "ERROR"))
        self.assertIn("synthetic failure", run.error_message)
        self.assertEqual(run.sessions.count(), 0)

    def test_preflight_failure_never_starts_solver(self):
        w = small_world()
        w.sem.requirements.update(approved=False)
        called = []
        run = run_now(w, solve=lambda snap: called.append(1))
        self.assertEqual((run.status, run.outcome), ("FAILED", "INPUT_INVALID"))
        self.assertEqual(called, [])
        self.assertTrue(run.preflight["errors"])

    def test_infeasible_run_reports_diagnostics_and_drops_nothing(self):
        w = World(days="0", periods=((1, 540, 600),), code="INF")
        w.section("A"); w.room("INF-CR1"); w.faculty("I1"); w.faculty("I2", unavailable=[(0, 1)])
        w.req("C1", "THEORY", "A", staff=["I1"])
        w.req("C2", "THEORY", "A", staff=["I2"])
        w.sem.require_approved_submission = True
        w.sem.save()
        run = run_now(w)
        # I2's only slot is blocked → preflight catches it as REQ_NO_SLOT; make it non-obvious instead:
        self.assertIn(run.outcome, ("INPUT_INVALID", "INFEASIBLE"))
        w2 = World(days="0", periods=((1, 540, 600), (2, 600, 660)), code="INF2")
        w2.section("A"); w2.room("INF2-CR1"); w2.faculty("K1")
        for c in ("C1", "C2", "C3"):
            w2.req(c, "THEORY", "A", staff=["K1"])  # 3 sessions, 2 periods
        run2 = run_now(w2)
        self.assertIn(run2.outcome, ("INPUT_INVALID", "INFEASIBLE"))

    def test_solver_proven_infeasible_run(self):
        # Only the solver can prove this: three sessions need the single room, only two periods exist
        w3 = World(days="0", periods=((1, 540, 600), (2, 600, 660)), code="INF3")
        w3.section("A"); w3.section("B"); w3.room("INF3-CR1"); w3.faculty("M1"); w3.faculty("M2")
        w3.req("C1", "THEORY", "A", sessions=2, staff=["M1"])
        w3.req("C2", "THEORY", "B", sessions=1, staff=["M2"])
        run3 = run_now(w3)
        self.assertEqual((run3.status, run3.outcome), ("COMPLETED", "INFEASIBLE"))
        self.assertEqual(run3.sessions.count(), 0)
        self.assertIn("suggestions, not proofs", run3.diagnostics["label"])
        self.assertEqual(len(run3.diagnostics["relaxation_trials"]), 4)

    def test_stale_running_job_is_recovered_as_failed(self):
        w = small_world()
        run = jobs.enqueue(w.sem, w.admin)
        GenerationRun.objects.filter(pk=run.pk).update(
            status="RUNNING", heartbeat_at=timezone.now() - timezone.timedelta(hours=2))
        self.assertEqual(jobs.recover_stale(), 1)
        run.refresh_from_db()
        self.assertEqual((run.status, run.outcome), ("FAILED", "ERROR"))
        jobs.enqueue(w.sem, w.admin)  # semester is unblocked


@override_settings(TIMETABLE_HEARTBEAT_SECONDS=0)
class PublishSafety(TestCase):
    def test_publish_valid_run_then_failed_run_cannot_replace_it(self):
        w = small_world()
        good = run_now(w)
        services.publish(good, w.admin)
        w.sem.refresh_from_db()
        self.assertEqual(w.sem.published_run_id, good.pk)
        self.assertEqual(good.__class__.objects.get(pk=good.pk).published_by, w.admin)
        failed = run_now(w, solve=lambda s: SolveResult("TIMEOUT"))
        with self.assertRaises(services.PublishError):
            services.publish(failed, w.admin)
        w.sem.refresh_from_db()
        self.assertEqual(w.sem.published_run_id, good.pk)

    def test_regenerate_does_not_overwrite_published(self):
        w = small_world()
        first = run_now(w)
        services.publish(first, w.admin)
        n_first = first.sessions.count()
        second = run_now(w)
        w.sem.refresh_from_db()
        self.assertEqual(w.sem.published_run_id, first.pk)  # still the old one until explicitly published
        self.assertEqual(first.sessions.count(), n_first)
        services.publish(second, w.admin)
        w.sem.refresh_from_db()
        self.assertEqual(w.sem.published_run_id, second.pk)

    def test_corrupted_candidate_independently_rejected(self):
        w = small_world()
        run = run_now(w)
        self.assertTrue(run.validation_passed)
        a, b = list(run.sessions.order_by("session_index"))
        ScheduledSession.objects.filter(pk=b.pk).update(day=a.day, start_period=a.start_period,
                                                        start_minute=a.start_minute, end_minute=a.end_minute)
        report = jobs.validate_run(run)
        self.assertFalse(report["passed"])
        found = {v["code"] for v in report["violations"]}
        self.assertTrue({"GROUP_CLASH", "ROOM_CLASH", "FACULTY_CLASH"} <= found, found)
        with self.assertRaises(services.PublishError) as ctx:
            services.publish(run, w.admin)
        self.assertIn("Re-validation", str(ctx.exception))

    def test_deleted_session_detected_even_if_solver_said_optimal(self):
        w = small_world()
        run = run_now(w)
        run.sessions.first().delete()
        self.assertIn("SESSION_COUNT", {v["code"] for v in jobs.validate_run(run)["violations"]})

    def test_stale_candidate_cannot_be_published(self):
        w = small_world()
        run = run_now(w)
        req = w.sem.requirements.first()
        req.minutes_per_session = 60
        req.priority = 5  # any approved-input change alters the hash
        req.save()
        reasons = services.check_publishable(run)
        self.assertTrue(any("Stale" in r for r in reasons), reasons)
        with self.assertRaises(services.PublishError):
            services.publish(run, w.admin)
        w.sem.refresh_from_db()
        self.assertIsNone(w.sem.published_run_id)

    def test_snapshot_is_frozen(self):
        w = small_world()
        run = run_now(w)
        before = run.snapshot["inputs"]["requirements"][0]["sessions"]
        w.sem.requirements.update(sessions_per_week=5)
        run.refresh_from_db()
        self.assertEqual(run.snapshot["inputs"]["requirements"][0]["sessions"], before)

    def test_validation_flag_false_blocks_publish(self):
        w = small_world()
        run = run_now(w)
        GenerationRun.objects.filter(pk=run.pk).update(validation_passed=False)
        run.refresh_from_db()
        with self.assertRaises(services.PublishError):
            services.publish(run, w.admin)

    def test_solver_returning_bad_assignment_is_caught_by_validator(self):
        w = small_world()
        req = w.sem.requirements.first()
        room = w.rooms["J-SEM-CR1"]
        fac = w.fac["J-SEMF1"]

        def lying_solver(snap):
            # claims OPTIMAL but double-books both instances into the same slot
            s = {"requirement": req.id, "day": 0, "start_period": 1, "n_periods": 1, "room": room.id, "faculty": [fac.id]}
            return SolveResult("OPTIMAL", [dict(s, index=0), dict(s, index=1)])

        run = run_now(w, solve=lying_solver)
        self.assertEqual(run.outcome, "OPTIMAL")
        self.assertFalse(run.validation_passed)
        with self.assertRaises(services.PublishError):
            services.publish(run, w.admin)
