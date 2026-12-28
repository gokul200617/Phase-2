"""Automatic faculty allocation from approved eligibility pools + strict workload accounting."""
from collections import Counter

from django.test import TestCase

from timetable.engine import solver
from timetable.engine.preflight import run_preflight
from timetable.engine.validator import validate
from timetable.models import StaffingLink

from .factories import S, World

P3 = ((1, 540, 600), (2, 600, 660), (3, 660, 720))


def codes(report):
    return {v["code"] for v in report["violations"]}


def load(rep, fid):
    return next(r["total_x100"] for r in rep["workload"] if r["faculty_id"] == fid)


class AutoAllocation(TestCase):
    def test_only_eligible_available_faculty_selected(self):
        w = World(mode="AUTO", days="0", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1", unavailable=[(0, 1), (0, 2), (0, 3)])  # eligible but never available
        w.faculty("F2")
        w.faculty("F3")  # available but NOT eligible
        r = w.req("C1", "THEORY", "A", sessions=2, eligible=["F1", "F2"])
        snap = w.snapshot()
        self.assertTrue(run_preflight(snap)["ok"])
        res = solver.solve(snap, time_limit_s=5)
        self.assertIn(res.outcome, ("OPTIMAL", "FEASIBLE"))
        self.assertEqual({tuple(s["faculty"]) for s in res.sessions}, {(w.fac["F2"].id,)})
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])
        forged = [S(r, 0, 0, 1, 1, w.rooms["CR1"], [w.fac["F3"]]), S(r, 1, 0, 2, 1, w.rooms["CR1"], [w.fac["F3"]])]
        self.assertIn("STAFF_NOT_ELIGIBLE", codes(validate(snap["inputs"], forged)))

    def test_unapproved_eligibility_is_ignored(self):
        w = World(mode="AUTO", days="0", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1"); w.faculty("F2")
        r = w.req("C1", "THEORY", "A", sessions=1, eligible=["F1", "F2"])
        StaffingLink.objects.filter(requirement=r, faculty=w.fac["F1"]).update(approved=False)
        res = solver.solve(w.snapshot(), time_limit_s=5)
        self.assertEqual(res.sessions[0]["faculty"], [w.fac["F2"].id])

    def test_exact_workload_targets_drive_allocation(self):
        w = World(mode="AUTO", days="0,1", periods=P3)
        for s in ("A", "B", "C"):
            w.section(s)
        w.room("CR1"); w.room("CR2"); w.room("CR3")
        w.faculty("F1", exact=360)          # must take exactly two of the three 180-min courses
        w.faculty("F2", min_minutes=180, max_minutes=180)
        for s in ("A", "B", "C"):
            w.req(f"C-{s}", "THEORY", s, sessions=3, minutes=60, eligible=["F1", "F2"])
        snap = w.snapshot()
        self.assertTrue(run_preflight(snap)["ok"], run_preflight(snap))
        res = solver.solve(snap, time_limit_s=10)
        self.assertIn(res.outcome, ("OPTIMAL", "FEASIBLE"))
        rep = validate(snap["inputs"], res.sessions)
        self.assertTrue(rep["passed"], rep["violations"])
        self.assertEqual(load(rep, "TEST-F1"), 360 * 100)
        self.assertEqual(load(rep, "TEST-F2"), 180 * 100)

    def test_continuity_same_teacher_for_all_sessions(self):
        w = World(mode="AUTO", days="0,1", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1", max_minutes=120); w.faculty("F2", max_minutes=120)
        w.req("C1", "THEORY", "A", sessions=2, eligible=["F1", "F2"], continuity=True)
        w.req("C2", "THEORY", "A", sessions=2, eligible=["F1", "F2"], continuity=True)
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        by_req = {}
        for s in res.sessions:
            by_req.setdefault(s["requirement"], set()).add(tuple(s["faculty"]))
        self.assertTrue(all(len(v) == 1 for v in by_req.values()))
        rep = validate(snap["inputs"], res.sessions)
        self.assertTrue(rep["passed"])
        mixed = [dict(s) for s in res.sessions]
        first = [s for s in mixed if s["requirement"] == mixed[0]["requirement"]]
        other = w.fac["F1"].id if first[0]["faculty"] == [w.fac["F2"].id] else w.fac["F2"].id
        first[1]["faculty"] = [other]
        self.assertIn("CONTINUITY", codes(validate(snap["inputs"], mixed)))

    def test_required_staff_count_in_auto_mode(self):
        w = World(mode="AUTO", days="0", periods=P3)
        w.section("A", 60, {"B1": 30}); w.room("LAB1", "LAB", 35)
        for k in ("F1", "F2", "F3"):
            w.faculty(k)
        w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", eligible=["F1", "F2", "F3"], staff_count=2)
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertEqual(len(res.sessions[0]["faculty"]), 2)
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])
        one = [dict(res.sessions[0], faculty=res.sessions[0]["faculty"][:1])]
        self.assertIn("STAFF_COUNT", codes(validate(snap["inputs"], one)))

    def test_pool_smaller_than_staff_count_is_preflight_error(self):
        w = World(mode="AUTO", days="0")
        w.section("A"); w.room("CR1"); w.faculty("F1")
        w.req("C1", "THEORY", "A", eligible=["F1"], staff_count=2)
        self.assertIn("STAFF_POOL", {e["code"] for e in run_preflight(w.snapshot())["errors"]})


class InfeasibleIsReportedNotRelaxed(TestCase):
    def test_impossible_exact_target_is_infeasible_with_no_classes_dropped(self):
        w = World(mode="AUTO", days="0,1", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1", exact=90)  # 60-minute sessions can never sum to 90
        w.faculty("F2")
        w.req("C1", "THEORY", "A", sessions=3, eligible=["F1", "F2"], continuity=False)
        snap = w.snapshot()
        self.assertTrue(run_preflight(snap)["ok"])  # not obvious → reaches the solver
        res = solver.solve(snap, time_limit_s=5)
        self.assertEqual(res.outcome, "INFEASIBLE")
        self.assertEqual(res.sessions, [])

    def test_auto_capacity_shortfall_is_preflight_error(self):
        w = World(mode="AUTO", days="0,1", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1", max_minutes=120)
        w.req("C1", "THEORY", "A", sessions=3, eligible=["F1"])
        codes_ = {e["code"] for e in run_preflight(w.snapshot())["errors"]}
        self.assertIn("AUTO_CAPACITY", codes_)


class CreditPolicy(TestCase):
    def test_weighted_credit_is_exact_integer_and_bounds_enforced(self):
        w = World(mode="AUTO", days="0,1", periods=((1, 540, 600), (2, 600, 660)),
                  credit_policy="WEIGHTED", lab_credit_pct=150)
        w.section("A", 60, {"B1": 30}); w.room("LAB1", "LAB", 35)
        w.faculty("F1", max_minutes=179)   # 120 min lab credits 180 → over by exactly 1 minute
        w.faculty("F2", max_minutes=180)
        w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", eligible=["F1", "F2"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        self.assertEqual(res.sessions[0]["faculty"], [w.fac["F2"].id])
        rep = validate(snap["inputs"], res.sessions)
        self.assertTrue(rep["passed"])
        self.assertEqual(load(rep, "TEST-F2"), 180 * 100)
        forced = [dict(res.sessions[0], faculty=[w.fac["F1"].id])]
        self.assertIn("WORKLOAD_MAX", codes(validate(snap["inputs"], forced)))
        # With only F1 eligible, the 1-minute weighted overload must make the model infeasible
        StaffingLink.objects.filter(faculty=w.fac["F2"]).delete()
        snap2 = w.snapshot()
        self.assertEqual(solver.solve(snap2, time_limit_s=5).outcome, "INFEASIBLE")
        self.assertIn("AUTO_CAPACITY", {e["code"] for e in run_preflight(snap2)["errors"]})

    def test_other_commitments_and_fixed_commitments_count_once(self):
        w = World(mode="FIXED", days="0", periods=P3)
        w.section("A"); w.room("CR1")
        w.faculty("F1", max_minutes=180, other_commitment_minutes=60)
        w.fixed_event("Committee", 0, 3, faculty=["F1"], counts_toward_workload=True)
        w.req("C1", "THEORY", "A", sessions=1, staff=["F1"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        rep = validate(snap["inputs"], res.sessions)
        self.assertTrue(rep["passed"], rep["violations"])
        self.assertEqual(load(rep, "TEST-F1"), (60 + 60 + 60) * 100)
        self.assertNotEqual(res.sessions[0]["start_period"], 3)

    def test_per_kind_cap(self):
        w = World(mode="AUTO", days="0,1", periods=P3)
        w.section("A", 60, {"B1": 30}); w.room("CR1"); w.room("LAB1", "LAB", 35)
        w.faculty("F1", lab_max_minutes=0); w.faculty("F2")
        w.req("L1", "LAB", "A/B1", minutes=120, room_kind="LAB", eligible=["F1", "F2"])
        w.req("C1", "THEORY", "A", eligible=["F1"])
        snap = w.snapshot()
        res = solver.solve(snap, time_limit_s=5)
        fac_by_kind = Counter((s["requirement"], tuple(s["faculty"])) for s in res.sessions)
        lab = next(s for s in res.sessions if s["n_periods"] == 2)
        self.assertEqual(lab["faculty"], [w.fac["F2"].id])
        self.assertTrue(validate(snap["inputs"], res.sessions)["passed"])
        self.assertTrue(fac_by_kind)
