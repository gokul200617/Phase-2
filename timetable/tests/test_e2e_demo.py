"""End-to-end acceptance on the synthetic demo dataset, driven only through HTTP (no manual slot edits)."""
from collections import Counter

from django.test import TestCase, override_settings

from timetable import jobs
from timetable.demo import ASSIGN, DEMO_PASSWORD, build_demo
from timetable.models import Course, Faculty, GenerationRun, Semester, TeacherSubmission


@override_settings(TIMETABLE_HEARTBEAT_SECONDS=0)
class DemoEndToEnd(TestCase):
    def test_teacher_submits_admin_approves_one_click_generate_publish(self):
        sem = build_demo()
        sem.solver_time_limit_s = 20
        sem.save()
        f1 = Faculty.objects.get(faculty_id="DEMO-F001")

        # --- Teacher DEMO-F001 enters proposals + availability, saves a draft, then submits
        t = self.client_class()
        self.assertTrue(t.login(username="demo_t01", password=DEMO_PASSWORD))
        url = f"/teacher/s/{sem.id}/submission/"
        self.assertContains(t.get(url), "DEMO-F001")
        lines = ASSIGN[1]
        data = {"form-TOTAL_FORMS": str(len(lines)), "form-INITIAL_FORMS": "0", "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000", "requested_minutes": "480", "notes": "Synthetic demo submission",
                "unavailable": ["4-1"]}
        for i, (course, kind, target) in enumerate(lines):
            sec_code, _, batch_code = target.partition("/")
            section = sem.sections.get(code=sec_code)
            data.update({
                f"form-{i}-course": str(Course.objects.get(code=course).id), f"form-{i}-kind": kind,
                f"form-{i}-section": str(section.id),
                f"form-{i}-batch": str(section.batches.get(code=batch_code).id) if batch_code else "",
                f"form-{i}-proposed_sessions": "1" if kind == "LAB" else "2",  # deliberately fewer than curriculum (3)
                f"form-{i}-minutes_per_session": "120" if kind == "LAB" else "60",
                f"form-{i}-intent": "CONFIRMED",
            })
        r = t.post(url, {**data, "save": "1"})
        self.assertEqual(r.status_code, 302)
        sub = TeacherSubmission.objects.get(semester=sem, faculty=f1)
        self.assertEqual((sub.status, sub.lines.count()), ("DRAFT", 3))
        page = t.get(url)
        self.assertContains(page, "Calculated weekly totals")
        self.assertContains(page, "Curriculum governs")
        data["form-INITIAL_FORMS"] = "3"
        for i, line in enumerate(sub.lines.order_by("id")):
            data[f"form-{i}-id"] = str(line.id)
        r = t.post(url, {**data, "submit": "1"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "SUBMITTED")
        self.assertEqual(sub.unavailable.count(), 1)

        # --- Admin: preflight shows the submission is the only gap, approves, generates once
        a = self.client_class()
        self.assertTrue(a.login(username="demo_admin", password=DEMO_PASSWORD))
        pre = a.get(f"/manage/s/{sem.id}/preflight/")
        self.assertContains(pre, "blocking error")
        a.post(f"/manage/s/{sem.id}/submissions/{sub.id}/", {"action": "approve"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "APPROVED")
        self.assertContains(a.get(f"/manage/s/{sem.id}/preflight/"), "No blocking errors")
        r = a.post(f"/manage/s/{sem.id}/generate/")
        self.assertEqual(r.status_code, 302)
        run = GenerationRun.objects.get(semester=sem)
        self.assertEqual(run.status, "QUEUED")
        self.assertIsNotNone(jobs.work_once())  # the background worker loop body
        run.refresh_from_db()
        self.assertEqual(run.status, "COMPLETED")
        self.assertIn(run.outcome, ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(run.validation_passed, run.validation_report.get("violations"))

        # exact counts and durations match the approved curriculum
        placed = Counter(s.requirement_key for s in run.sessions.all())
        for req in sem.requirements.all():
            self.assertEqual(placed[req.id], req.sessions_per_week, str(req))
        for s in run.sessions.all():
            self.assertEqual(s.end_minute - s.start_minute, s.requirement.minutes_per_session)
        # teacher DEMO-F001 got the curriculum's 3 sessions (not the 2 they proposed) and avoided Fri P1
        f1_sessions = run.sessions.filter(faculty=f1)
        self.assertEqual(f1_sessions.count(), 3 + 3 + 1)
        self.assertFalse(f1_sessions.filter(day=4, start_period=1).exists())
        # workload within policy for everyone; exact target hit
        for row in run.validation_report["workload"]:
            pol = row["policy"]
            self.assertLessEqual(row["total_x100"], pol["max"] * 100)
            self.assertGreaterEqual(row["total_x100"], pol["min"] * 100)
            if pol["exact"] is not None:
                self.assertEqual(row["total_x100"], pol["exact"] * 100)
        self.assertContains(a.get(f"/manage/run/{run.id}/workload/"), "DEMO-F009")

        # teacher sees nothing until publish
        self.assertContains(t.get(f"/teacher/s/{sem.id}/timetable/"), "No timetable has been published")
        a.post(f"/manage/run/{run.id}/publish/")
        sem.refresh_from_db()
        self.assertEqual(sem.published_run_id, run.id)
        mine = t.get(f"/teacher/s/{sem.id}/timetable/")
        self.assertEqual(len(mine.context["sessions"]), 7)
        self.assertContains(mine, "DMO301")
        actions = set(sem.audit.values_list("action", flat=True))
        self.assertTrue({"submission.submitted", "submission.approved", "generate.queued", "generate.finished", "publish"} <= actions)
        run.refresh_from_db()
        self.assertEqual(run.published_by.username, "demo_admin")
        self.assertEqual(run.created_by.username, "demo_admin")
