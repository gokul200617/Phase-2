"""Fixed-assignment mode: preflight, CP-SAT and the independent validator."""
from django.test import TestCase

from timetable import services
from timetable.engine import solver
from timetable.engine.preflight import run_preflight
from timetable.engine.validator import validate
from timetable.models import SubmissionLine, TeacherSubmission

from .factories import S, World

LAB_PERIODS = ((1, 540, 600), (2, 600, 660), (3, 675, 735))  # P1-P2 contiguous, break, P3


def codes(report):
    return {v["code"] for v in report["violations"]}


def err_codes(pre):
    return {e["code"] for e in pre["errors"]}


class ExactCountsAndDurations(TestCase):
    def setUp(self):
        w = self.w = World(days="0,1,2", periods=LAB_PERIODS)
        w.section("A", 60, {"B1": 30, "B2": 30})
        w.room("CR1"); w.room("LAB1", "LAB", 35, ["PC"])
        w.faculty("F1"); w.faculty("F2")
        self.theory = w.req("C1", "THEORY", "A", sessions=3, minutes=60, staff=["F1"])
        self.lab = w.req("C1", "LAB", "A/B1", sessions=1, minutes=120, room_kind="LAB", staff=["F2"], equipment=["PC"])

    def test_solution_matches_curriculum_exactly_and_validates(self):
        snap = self.w.snapshot()
        self.assertTrue(run_preflight(snap)["ok"])
        res = solver.solve(snap, time_limit_s=10)
        self.assertIn(res.outcome, ("OPTIMAL", "FEASIBLE"))
        th = [s for s in res.sessions if s["requirement"] == self.theory.id]
        lb = [s for s in res.sessions if s["requirement"] == self.lab.id]
        self.assertEqual(len(th), 3)
        self.assertTrue(all(s["n_periods"] == 1 for s in th))
        self.assertEqual(len(lb), 1)
        # 120-minute lab can only use contiguous P1-P2 (P2-P3 spans the break)
        self.assertEqual((lb[0]["start_period"], lb[0]["n_periods"]), (1, 2))
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])

    def test_spread_soft_priority_places_repeats_on_different_days(self):
        res = solver.solve(self.w.snapshot(), time_limit_s=10)
        days = [s["day"] for s in res.sessions if s["requirement"] == self.theory.id]
        self.assertEqual(len(set(days)), 3)

    def test_validator_rejects_mismatched_session_count(self):
        snap = self.w.snapshot()
        res = solver.solve(snap, time_limit_s=10)
        missing_one = [s for s in res.sessions if not (s["requirement"] == self.theory.id and s["index"] == 2)]
        self.assertIn("SESSION_COUNT", codes(validate(snap["inputs"], missing_one)))
        extra = res.sessions + [dict(res.sessions[0], index=7)]
        self.assertFalse(validate(snap["inputs"], extra)["passed"])

    def test_validator_rejects_wrong_duration_and_break_spanning(self):
        w = self.w
        snap = w.snapshot()
        bad = [S(self.theory, i, i, 1, 1, w.rooms["CR1"], [w.fac["F1"]]) for i in range(3)]
        bad.append(S(self.lab, 0, 0, 2, 2, w.rooms["LAB1"], [w.fac["F2"]]))  # P2+P3 spans break
        c = codes(validate(snap["inputs"], bad))
        self.assertIn("NOT_CONTIGUOUS", c)
        short = [S(self.theory, i, i, 1, 1, w.rooms["CR1"], [w.fac["F1"]]) for i in range(3)]
        short.append(S(self.lab, 0, 0, 1, 1, w.rooms["LAB1"], [w.fac["F2"]]))
        self.assertIn("DURATION", codes(validate(snap["inputs"], short)))

    def test_teacher_proposal_cannot_reduce_required_sessions(self):
        sub = TeacherSubmission.objects.get(semester=self.w.sem, faculty=self.w.fac["F1"])
        line = SubmissionLine.objects.create(submission=sub, course=self.theory.course, kind="THEORY",
                                             section=self.w.sections["A"], proposed_sessions=1, minutes_per_session=60)
        rows = services.line_review(sub)
        self.assertTrue(any("Curriculum governs" in n for n in rows[0]["notes"]))
        snap = self.w.snapshot()
        req = next(r for r in snap["inputs"]["requirements"] if r["id"] == self.theory.id)
        self.assertEqual(req["sessions"], 3)
        line.delete()

    def test_reproducible_with_fixed_seed_single_worker(self):
        snap = self.w.snapshot()
        a = solver.solve(snap, time_limit_s=10)
        b = solver.solve(snap, time_limit_s=10)
        self.assertEqual(a.sessions, b.sessions)

    def test_unapproved_requirement_blocks_rather_than_dropping(self):
        self.theory.approved = False
        self.theory.save()
        pre = run_preflight(self.w.snapshot())
        self.assertIn("REQ_UNAPPROVED", err_codes(pre))


class StudentGroupCollisions(TestCase):
    def world(self, periods):
        w = World(days="0", periods=periods)
        w.section("A", 60, {"B1": 30, "B2": 30})
        w.room("CR1"); w.room("CR2"); w.room("LAB1", "LAB", 35); w.room("LAB2", "LAB", 35)
        for k in ("F1", "F2", "F3"):
            w.faculty(k)
        return w

    def test_full_section_class_blocks_constituent_batches(self):
        w = self.world(((1, 540, 600),))
        full = w.req("C1", "THEORY", "A", staff=["F1"])
        b1 = w.req("C2", "TUTORIAL", "A/B1", staff=["F2"])
        snap = w.snapshot()
        self.assertEqual(solver.solve(snap, time_limit_s=5).outcome, "INFEASIBLE")
        overlap = [S(full, 0, 0, 1, 1, w.rooms["CR1"], [w.fac["F1"]]), S(b1, 0, 0, 1, 1, w.rooms["CR2"], [w.fac["F2"]])]
        self.assertIn("GROUP_CLASH", codes(validate(snap["inputs"], overlap)))

    def test_full_section_and_batch_feasible_in_separate_periods(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        w.req("C1", "THEORY", "A", staff=["F1"])
        w.req("C2", "TUTORIAL", "A/B1", staff=["F2"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertIn(res.outcome, ("OPTIMAL", "FEASIBLE"))
        self.assertNotEqual(res.sessions[0]["start_period"], res.sessions[1]["start_period"])

    def test_same_batch_lab_collision(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        l1 = w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1"])
        l2 = w.req("L2", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F2"])
        snap = w.snapshot()
        self.assertEqual(solver.solve(snap, time_limit_s=5).outcome, "INFEASIBLE")
        clash = [S(l1, 0, 0, 1, 2, w.rooms["LAB1"], [w.fac["F1"]]), S(l2, 0, 0, 1, 2, w.rooms["LAB2"], [w.fac["F2"]])]
        self.assertIn("GROUP_CLASH", codes(validate(snap["inputs"], clash)))

    def test_valid_parallel_b1_b2_labs(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1"])
        w.req("L1", "LAB", "A/B2", minutes=120, room_kind="LAB", staff=["F2"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertIn(res.outcome, ("OPTIMAL", "FEASIBLE"))
        a, b = res.sessions
        self.assertEqual((a["day"], a["start_period"]), (b["day"], b["start_period"]))  # only one slot exists
        self.assertNotEqual(a["room"], b["room"])
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])

    def test_parallel_batches_rejected_if_they_share_a_room(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        l1 = w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1"])
        l2 = w.req("L1", "LAB", "A/B2", minutes=120, room_kind="LAB", staff=["F2"])
        snap = w.snapshot()
        same_room = [S(l1, 0, 0, 1, 2, w.rooms["LAB1"], [w.fac["F1"]]), S(l2, 0, 0, 1, 2, w.rooms["LAB1"], [w.fac["F2"]])]
        self.assertIn("ROOM_CLASH", codes(validate(snap["inputs"], same_room)))

    def test_co_teacher_collision(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        w.section("X", 60)
        lab = w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1", "F2"])
        other = w.req("C9", "THEORY", "X", staff=["F2"])
        snap = w.snapshot()
        self.assertEqual(solver.solve(snap, time_limit_s=5).outcome, "INFEASIBLE")  # F2 busy for the only lab slot
        clash = [S(lab, 0, 0, 1, 2, w.rooms["LAB1"], [w.fac["F1"], w.fac["F2"]]),
                 S(other, 0, 0, 2, 1, w.rooms["CR1"], [w.fac["F2"]])]
        self.assertIn("FACULTY_CLASH", codes(validate(snap["inputs"], clash)))

    def test_co_taught_session_books_room_once_and_occupies_both(self):
        w = self.world(((1, 540, 600), (2, 600, 660)))
        w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1", "F2"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertEqual(len(res.sessions), 1)
        self.assertEqual(res.sessions[0]["faculty"], sorted([w.fac["F1"].id, w.fac["F2"].id]))
        rep = validate(snap["inputs"], res.sessions)
        self.assertTrue(rep["passed"])
        totals = {r["faculty_id"]: r["total_x100"] for r in rep["workload"]}
        self.assertEqual(totals["TEST-F1"], 120 * 100)  # full credit to each co-teacher
        self.assertEqual(totals["TEST-F2"], 120 * 100)


class RoomsAndEquipment(TestCase):
    def setUp(self):
        w = self.w = World(days="0", periods=((1, 540, 600), (2, 600, 660)))
        w.section("A", 60, {"B1": 40})
        w.faculty("F1")
        w.room("SMALL", "LAB", 30, ["PC"])
        w.room("NOPC", "LAB", 50)

    def test_lab_with_inadequate_capacity_or_equipment_is_reported(self):
        lab = self.w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1"], equipment=["PC"])
        snap = self.w.snapshot()
        pre = run_preflight(snap)
        self.assertIn("REQ_NO_ROOM", err_codes(pre))
        self.assertEqual(solver.solve(snap, time_limit_s=5).outcome, "INFEASIBLE")
        c = codes(validate(snap["inputs"], [S(lab, 0, 0, 1, 2, self.w.rooms["SMALL"], [self.w.fac["F1"]])]))
        self.assertIn("ROOM_CAPACITY", c)
        c = codes(validate(snap["inputs"], [S(lab, 0, 0, 1, 2, self.w.rooms["NOPC"], [self.w.fac["F1"]])]))
        self.assertIn("ROOM_EQUIPMENT", c)

    def test_adequate_lab_is_used(self):
        good = self.w.room("BIG", "LAB", 45, ["PC"])
        self.w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", staff=["F1"], equipment=["PC"])
        res = solver.solve(self.w.snapshot(), time_limit_s=5)
        self.assertEqual(res.sessions[0]["room"], good.id)


class BlocksAndBookings(TestCase):
    def test_fixed_events_bookings_and_unavailability_respected(self):
        w = World(days="0", periods=((1, 540, 600), (2, 600, 660), (3, 660, 720)))
        w.section("A", 60)
        w.room("CR1"); w.room("CR2")
        w.faculty("F1", unavailable=[(0, 2)])
        w.fixed_event("Assembly", 0, 1, sections=["A"])
        w.booking("CR1", 0, 3)
        w.req("C1", "THEORY", "A", sessions=1, staff=["F1"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        s = res.sessions[0]
        self.assertEqual(s["start_period"], 3)
        self.assertEqual(s["room"], w.rooms["CR2"].id)
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])
        bad = codes(validate(snap["inputs"], [dict(s, start_period=2, room=w.rooms["CR1"].id)]))
        self.assertIn("FACULTY_UNAVAILABLE", bad)
        bad = codes(validate(snap["inputs"], [dict(s, room=w.rooms["CR1"].id)]))
        self.assertIn("ROOM_BLOCKED", bad)
        bad = codes(validate(snap["inputs"], [dict(s, start_period=1)]))
        self.assertIn("GROUP_BLOCKED", bad)

    def test_conflicting_fixed_bookings_flagged(self):
        w = World(days="0")
        w.section("A"); w.room("CR1"); w.faculty("F1")
        w.fixed_event("E1", 0, 1, rooms=["CR1"])
        w.booking("CR1", 0, 1)
        w.req("C1", "THEORY", "A", staff=["F1"])
        self.assertIn("FIXED_CONFLICT", err_codes(run_preflight(w.snapshot())))


class FixedWorkload(TestCase):
    def world(self, max_minutes=None, exact=None, min_minutes=0):
        w = World(days="0,1", periods=((1, 540, 600), (2, 600, 660), (3, 660, 720)))
        w.section("A"); w.room("CR1")
        kw = {"min_minutes": min_minutes, "exact": exact}
        if max_minutes is not None:
            kw["max_minutes"] = max_minutes
        w.faculty("F1", **kw)
        w.req("C1", "THEORY", "A", sessions=3, minutes=60, staff=["F1"])  # 180 min
        return w

    def test_one_minute_overload_rejected_everywhere(self):
        w = self.world(max_minutes=179)
        snap = w.snapshot()
        pre = run_preflight(snap)
        msgs = [e["message"] for e in pre["errors"] if e["code"] == "WORKLOAD_MAX"]
        self.assertTrue(msgs and "by 1 min" in msgs[0], msgs)
        self.assertEqual(solver.solve(snap, time_limit_s=5).outcome, "INFEASIBLE")  # never relaxed

    def test_validator_flags_one_minute_overload(self):
        w = self.world(max_minutes=180)
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])  # exactly at cap is allowed
        snap["inputs"]["faculty"][0]["policy"]["max"] = 179
        rep = validate(snap["inputs"], res.sessions)
        self.assertIn("WORKLOAD_MAX", codes(rep))
        self.assertTrue(any("over by 1 min" in v["message"] for v in rep["violations"]))

    def test_minimum_and_exact_target(self):
        w = self.world(min_minutes=181)
        self.assertIn("WORKLOAD_MIN", err_codes(run_preflight(w.snapshot())))
        w2 = World(days="0", code="T2")
        w2.section("A"); w2.room("CR9"); w2.faculty("G1", exact=120)
        w2.req("C1", "THEORY", "A", sessions=1, minutes=60, staff=["G1"])
        self.assertIn("WORKLOAD_EXACT", err_codes(run_preflight(w2.snapshot())))

    def test_daily_limit_hard_when_configured(self):
        w = World(days="0,1", periods=((1, 540, 600), (2, 600, 660)))
        w.section("A"); w.room("CR1")
        w.faculty("F1", daily_max_minutes=60)
        w.req("C1", "THEORY", "A", sessions=2, staff=["F1"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertEqual(len({s["day"] for s in res.sessions}), 2)
        both_monday = [dict(res.sessions[0], day=0, start_period=1), dict(res.sessions[1], day=0, start_period=2)]
        self.assertIn("DAILY_MAX", codes(validate(snap["inputs"], both_monday)))

    def test_consecutive_limit(self):
        w = World(days="0", periods=((1, 540, 600), (2, 600, 660), (3, 660, 720)))
        w.section("A"); w.room("CR1")
        w.faculty("F1", max_consecutive_minutes=120)
        w.req("C1", "THEORY", "A", sessions=3, staff=["F1"])
        self.assertEqual(solver.solve(w.snapshot(), time_limit_s=5).outcome, "INFEASIBLE")
