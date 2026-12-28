"""Role permissions (including direct URL / API access), teacher workflow and view agreement."""
from django.test import TestCase, override_settings

from timetable import jobs, services
from timetable.models import Faculty, SubmissionLine, TeacherSubmission

from .factories import PASSWORD, World


def build():
    w = World(days="0,1", periods=((1, 540, 600), (2, 600, 660), (3, 675, 735)), code="P-SEM")
    w.section("A", 60, {"B1": 30, "B2": 30})
    w.room("P-CR1"); w.room("P-LAB1", "LAB", 35); w.room("P-LAB2", "LAB", 35)
    w.faculty("T1"); w.faculty("T2"); w.faculty("T3")
    w.req("C1", "THEORY", "A", sessions=2, staff=["T1"])
    w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["T2", "T3"])
    w.req("L1", "LAB", "A/B2", minutes=120, room_kind="LAB", staff=["T2"])
    return w


@override_settings(TIMETABLE_HEARTBEAT_SECONDS=0)
class Permissions(TestCase):
    def setUp(self):
        self.w = build()
        run = jobs.enqueue(self.w.sem, self.w.admin)
        jobs.process_run(jobs.claim_next())
        run.refresh_from_db()
        self.run = run
        services.publish(run, self.w.admin)
        self.sem = self.w.sem
        self.t1 = self.w.fac["T1"]
        self.t2 = self.w.fac["T2"]

    def client_for(self, username):
        self.client.logout()
        self.assertTrue(self.client.login(username=username, password=PASSWORD))
        return self.client

    def private_urls(self):
        s, r = self.sem.id, self.run.id
        sub = TeacherSubmission.objects.get(semester=self.sem, faculty=self.t2)
        return [
            "/manage/", f"/manage/s/{s}/", f"/manage/s/{s}/preflight/", f"/manage/s/{s}/audit/",
            f"/manage/s/{s}/submissions/{sub.id}/", f"/manage/run/{r}/", f"/manage/run/{r}/workload/",
        ]

    def test_anonymous_redirected_everywhere(self):
        s = self.sem.id
        urls = self.private_urls() + ["/teacher/", f"/teacher/s/{s}/submission/", f"/teacher/s/{s}/timetable/",
                                      f"/timetable/{s}/", f"/timetable/{s}/section/{self.w.sections['A'].id}/",
                                      f"/api/s/{s}/sessions.json?kind=section&key={self.w.sections['A'].id}"]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertIn("/accounts/login/", resp["Location"], url)
        self.assertEqual(self.client.get("/setup/").status_code, 302)

    def test_teacher_blocked_from_admin_urls_and_actions(self):
        c = self.client_for("t_t1")
        for url in self.private_urls():
            self.assertEqual(c.get(url).status_code, 403, url)
        s = self.sem.id
        self.assertEqual(c.post(f"/manage/s/{s}/generate/").status_code, 403)
        self.assertEqual(c.post(f"/manage/run/{self.run.id}/publish/").status_code, 403)
        sub = TeacherSubmission.objects.get(semester=self.sem, faculty=self.t2)
        self.assertEqual(c.post(f"/manage/s/{s}/submissions/{sub.id}/", {"action": "approve"}).status_code, 403)
        resp = c.get("/setup/timetable/workloadpolicy/")
        self.assertEqual(resp.status_code, 302)  # Django admin sends non-staff to its login page
        self.assertNotIn(b"TEST-T2", resp.content)

    def test_teacher_cannot_view_other_faculty_or_candidates(self):
        c = self.client_for("t_t1")
        s = self.sem.id
        self.assertEqual(c.get(f"/timetable/{s}/faculty/{self.t2.id}/").status_code, 403)
        self.assertEqual(c.get(f"/api/s/{s}/sessions.json?kind=faculty&key={self.t2.id}").status_code, 403)
        self.assertEqual(c.get(f"/timetable/{s}/?run={self.run.id}").status_code, 403)
        self.assertEqual(c.get(f"/timetable/{s}/section/{self.w.sections['A'].id}/?run={self.run.id}").status_code, 403)
        self.assertEqual(c.get(f"/api/s/{s}/sessions.json?kind=faculty&key={self.t1.id}&run={self.run.id}").status_code, 403)
        self.assertEqual(c.get(f"/timetable/{s}/faculty/{self.t1.id}/").status_code, 200)

    def test_teacher_cannot_see_or_edit_other_submissions(self):
        other = TeacherSubmission.objects.get(semester=self.sem, faculty=self.t2)
        other_line = SubmissionLine.objects.create(submission=other, course=self.sem.requirements.first().course,
                                                   kind="THEORY", proposed_sessions=9, minutes_per_session=60)
        other.notes = "PRIVATE-NOTE-OF-T2"
        other.save()
        c = self.client_for("t_t1")
        mine = TeacherSubmission.objects.get(semester=self.sem, faculty=self.t1)
        mine.status = "DRAFT"
        mine.save()
        page = c.get(f"/teacher/s/{self.sem.id}/submission/")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b"PRIVATE-NOTE-OF-T2", page.content)
        # forge a POST that tries to edit T2's line through T1's form
        data = {
            "form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "1", "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000",
            "form-0-id": str(other_line.id), "form-0-course": str(other_line.course_id), "form-0-kind": "THEORY",
            "form-0-proposed_sessions": "1", "form-0-minutes_per_session": "60", "form-0-intent": "PREFERRED",
            "requested_minutes": "", "notes": "", "save": "1",
        }
        c.post(f"/teacher/s/{self.sem.id}/submission/", data)
        other_line.refresh_from_db()
        self.assertEqual((other_line.submission_id, other_line.proposed_sessions), (other.id, 9))

    def test_teacher_cannot_edit_after_submission_or_approval(self):
        c = self.client_for("t_t1")
        mine = TeacherSubmission.objects.get(semester=self.sem, faculty=self.t1)
        self.assertEqual(mine.status, "APPROVED")
        data = {"form-TOTAL_FORMS": "0", "form-INITIAL_FORMS": "0", "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000", "requested_minutes": "999", "notes": "changed", "submit": "1"}
        c.post(f"/teacher/s/{self.sem.id}/submission/", data)
        mine.refresh_from_db()
        self.assertEqual((mine.status, mine.notes), ("APPROVED", ""))

    def test_faculty_id_is_read_only_for_teacher(self):
        c = self.client_for("t_t1")
        page = c.get(f"/teacher/s/{self.sem.id}/submission/")
        self.assertContains(page, "TEST-T1")
        self.assertNotContains(page, 'name="faculty_id"')

    def test_account_without_role_is_denied(self):
        from django.contrib.auth import get_user_model
        get_user_model().objects.create_user(username="norole", password=PASSWORD)
        c = self.client_for("norole")
        self.assertEqual(c.get(f"/timetable/{self.sem.id}/").status_code, 403)
        self.assertEqual(c.get("/teacher/").status_code, 403)

    def test_all_published_views_agree(self):
        c = self.client_for("t_admin")
        s = self.sem.id
        sessions = list(self.run.sessions.prefetch_related("faculty"))

        def api(kind, key):
            r = c.get(f"/api/s/{s}/sessions.json?kind={kind}&key={key}")
            self.assertEqual(r.status_code, 200)
            return {(x["course_code"], x["kind"], x["target"], x["day"], x["start"], x["room"], tuple(x["faculty_ids"]))
                    for x in r.json()["sessions"]}

        keyset = lambda ss: {(x.course_code, x.kind, x.target_label, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][x.day],
                              f"{x.start_minute // 60:02d}:{x.start_minute % 60:02d}", x.room.code,
                              tuple(sorted(f.faculty_id for f in x.faculty.all()))) for x in ss}
        sec = self.w.sections["A"]
        by_section = api("section", sec.id)
        self.assertEqual(by_section, keyset(sessions))  # every session belongs to section A or its batches
        union_batches = set()
        for code in ("A/B1", "A/B2"):
            b = self.w.batches[code]
            got = api("batch", b.id)
            self.assertEqual(got, keyset([x for x in sessions if b.id in x.batch_ids]))
            union_batches |= got
        self.assertEqual(union_batches, by_section)
        union_fac = set()
        for f in Faculty.objects.filter(faculty_id__startswith="TEST-"):
            union_fac |= api("faculty", f.id)
        self.assertEqual(union_fac, by_section)
        union_rooms = set()
        for code in ("P-CR1", "P-LAB1", "P-LAB2"):
            union_rooms |= api("room", self.w.rooms[code].id)
        self.assertEqual(union_rooms, by_section)
        # HTML views list the same sessions
        page = c.get(f"/timetable/{s}/faculty/{self.t2.id}/")
        self.assertContains(page, "L1", status_code=200)
        teacher = self.client_for("t_t2")
        mine = teacher.get(f"/teacher/s/{s}/timetable/")
        self.assertEqual(len(mine.context["sessions"]), len([x for x in sessions if self.t2 in x.faculty.all()]))


@override_settings(TIMETABLE_HEARTBEAT_SECONDS=0)
class ReviewWorkflow(TestCase):
    def setUp(self):
        self.w = build()
        self.sub = TeacherSubmission.objects.get(semester=self.w.sem, faculty=self.w.fac["T1"])
        self.sub.status = "SUBMITTED"
        self.sub.save()

    def test_return_requires_reason_and_teacher_sees_it(self):
        c = self.client
        c.login(username="t_admin", password=PASSWORD)
        url = f"/manage/s/{self.w.sem.id}/submissions/{self.sub.id}/"
        c.post(url, {"action": "return", "reason": "  "})
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, "SUBMITTED")
        c.post(url, {"action": "return", "reason": "Please add your lab batch."})
        self.sub.refresh_from_db()
        self.assertEqual((self.sub.status, self.sub.return_reason), ("RETURNED", "Please add your lab batch."))
        self.assertEqual(self.sub.reviewed_by, self.w.admin)
        c.logout()
        c.login(username="t_t1", password=PASSWORD)
        self.assertContains(c.get("/teacher/"), "Please add your lab batch.")
        self.assertTrue(self.w.sem.audit.filter(action="submission.returned").exists())
