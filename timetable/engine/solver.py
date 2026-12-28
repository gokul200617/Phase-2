"""CP-SAT timetable model.

Every approved requirement is expanded into ``sessions`` instances; each instance is assigned
exactly once to a (start, room) pair. Faculty are either fixed (FIXED mode) or chosen from the
approved eligibility pool (AUTO mode). Soft priorities are optimised lexicographically: each stage
minimises one term, then its achieved value becomes a hard bound for later stages, so a lower
term can never trade against a higher one and no stage can remove a required session.

The solver output is *not trusted*: the independent validator re-checks persisted records.
"""
import time
from collections import defaultdict
from dataclasses import dataclass, field

import ortools
from ortools.sat.python import cp_model

from .preflight import blocked_slots, compatible_rooms, span
from .snapshot import credit_scaled, valid_starts

SOLVER_VERSION = f"ortools-{ortools.__version__}"

RELAX_FAMILIES = {
    "workload": "workload bounds / exact targets / per-kind caps",
    "daily": "daily and consecutive teaching limits",
    "availability": "faculty unavailability and faculty fixed events",
    "room_blocks": "room bookings and room fixed events",
}


def _add(m, ct):
    """Add a constraint that may have collapsed to a Python bool (all-constant expression)."""
    if isinstance(ct, bool):
        if not ct:
            m.AddBoolOr([])  # constant violation -> model infeasible (never silently ignored)
        return
    m.Add(ct)


@dataclass
class SolveResult:
    outcome: str  # OPTIMAL | FEASIBLE | INFEASIBLE | TIMEOUT | ERROR
    sessions: list = field(default_factory=list)
    objective: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    message: str = ""


def _params(settings, limit_s):
    p = cp_model.CpSolver()
    p.parameters.max_time_in_seconds = max(0.01, float(limit_s))
    p.parameters.random_seed = int(settings.get("seed", 0))
    if settings.get("reproducible", True):
        p.parameters.num_workers = 1
        # deterministic time keeps runs repeatable on the same machine/solver version
        p.parameters.max_deterministic_time = max(0.01, float(limit_s))
    else:
        p.parameters.num_workers = 8
    return p


def build_model(inputs, relax=frozenset()):
    sem = inputs["semester"]
    auto = sem["mode"] == "AUTO"
    m = cp_model.CpModel()
    unit_b, fac_b, room_b = blocked_slots(inputs)
    if "availability" in relax:
        fac_b = defaultdict(set)
    if "room_blocks" in relax:
        room_b = defaultdict(set)
    fac_by_id = {f["id"]: f for f in inputs["faculty"]}
    band = {p["n"]: p["band"] for p in inputs["periods"]}
    pminutes = {p["n"]: p["end"] - p["start"] for p in inputs["periods"]}

    x = {}  # (r_id, i, start_tuple, room_id) -> var
    y = {}  # (r_id, i, start_tuple) -> var
    sess_starts = {}  # (r_id, i) -> [start tuples]
    cells_of = {}
    room_cells = defaultdict(list)
    unit_cells = defaultdict(list)
    fac_cells = defaultdict(list)
    staff_vars = {}  # (group_key, f) -> var (AUTO)
    w = {}  # (r_id, i, start, f) -> var (AUTO)
    order_index = {}

    def cells(start):
        if start not in cells_of:
            d, p, k = start
            cells_of[start] = [(d, q) for q in span(inputs, p, k)]
        return cells_of[start]

    all_starts_cache = {}
    for r in inputs["requirements"]:
        if r["minutes"] not in all_starts_cache:
            all_starts_cache[r["minutes"]] = valid_starts(inputs, r["minutes"])
        rooms = compatible_rooms(inputs, r)
        pins = {p["index"]: p for p in r["pins"]}
        staff = r["staff"]
        for i in range(r["sessions"]):
            starts = []
            for st in all_starts_cache[r["minutes"]]:
                c = cells(st)
                if any(cell in unit_b[u] for u in r["units"] for cell in c):
                    continue
                if not auto and any(cell in fac_b[f] for f in staff for cell in c):
                    continue
                pin = pins.get(i)
                if pin and (st[0], st[1]) != (pin["day"], pin["start_period"]):
                    continue
                room_vars = []
                for rm in rooms:
                    if pin and pin["room"] is not None and rm["id"] != pin["room"]:
                        continue
                    if any(cell in room_b[rm["id"]] for cell in c):
                        continue
                    v = m.NewBoolVar(f"x_{r['id']}_{i}_{st[0]}_{st[1]}_{rm['id']}")
                    x[(r["id"], i, st, rm["id"])] = v
                    room_vars.append(v)
                    for cell in c:
                        room_cells[(rm["id"], cell)].append(v)
                if not room_vars:
                    continue
                yv = m.NewBoolVar(f"y_{r['id']}_{i}_{st[0]}_{st[1]}")
                m.Add(sum(room_vars) == yv)
                y[(r["id"], i, st)] = yv
                starts.append(st)
                for cell in c:
                    for u in r["units"]:
                        unit_cells[(u, cell)].append(yv)
                    if not auto:
                        for f in staff:
                            fac_cells[(f, cell)].append((yv, pminutes[cell[1]], r, i, st))
            sess_starts[(r["id"], i)] = starts
            # H1: exactly once (an empty domain makes the model infeasible, never silently dropped)
            if starts:
                m.AddExactlyOne([y[(r["id"], i, st)] for st in starts])
            else:
                m.AddBoolOr([])
        # symmetry breaking among unpinned identical instances
        unpinned = [i for i in range(r["sessions"]) if i not in pins]
        all_st = all_starts_cache[r["minutes"]]
        idx = {st: n for n, st in enumerate(all_st)}
        for a, b in zip(unpinned, unpinned[1:]):
            pa = sum(idx[st] * y[(r["id"], a, st)] for st in sess_starts[(r["id"], a)])
            pb = sum(idx[st] * y[(r["id"], b, st)] for st in sess_starts[(r["id"], b)])
            m.Add(pa < pb)
        order_index[r["id"]] = idx

        if auto:
            groups = [("R", r["id"], None)] if r["continuity"] else [("S", r["id"], i) for i in range(r["sessions"])]
            for g in groups:
                gv = [m.NewBoolVar(f"a_{g[0]}{g[1]}_{g[2]}_{f}") for f in staff]
                for f, v in zip(staff, gv):
                    staff_vars[(g, f)] = v
                m.Add(sum(gv) == r["staff_count"])  # H7 exact staffing count
            for i in range(r["sessions"]):
                g = ("R", r["id"], None) if r["continuity"] else ("S", r["id"], i)
                for st in sess_starts[(r["id"], i)]:
                    yv = y[(r["id"], i, st)]
                    for f in staff:
                        av = staff_vars[(g, f)]
                        if any(cell in fac_b[f] for cell in cells(st)):
                            m.AddBoolOr([yv.Not(), av.Not()])  # unavailable faculty can't take this slot
                            continue
                        wv = m.NewBoolVar(f"w_{r['id']}_{i}_{st[0]}_{st[1]}_{f}")
                        m.AddImplication(wv, yv)
                        m.AddImplication(wv, av)
                        m.AddBoolOr([yv.Not(), av.Not(), wv])
                        w[(r["id"], i, st, f)] = wv
                        for cell in cells(st):
                            fac_cells[(f, cell)].append((wv, pminutes[cell[1]], r, i, st))

    # H2 / H3 / H4 no overlap
    for vs in unit_cells.values():
        if len(vs) > 1:
            m.AddAtMostOne(vs)
    for vs in room_cells.values():
        if len(vs) > 1:
            m.AddAtMostOne(vs)
    for vs in fac_cells.values():
        if len(vs) > 1:
            m.AddAtMostOne([t[0] for t in vs])

    # H8 workload
    fac_teach = defaultdict(list)  # f -> [(expr_coeff, var_or_const, kind)]
    for r in inputs["requirements"]:
        per_session = credit_scaled(inputs, r["kind"], r["minutes"])
        for f in r["staff"]:
            if not auto:
                fac_teach[f].append((per_session * r["sessions"], 1, r["kind"]))
            elif r["continuity"]:
                fac_teach[f].append((per_session * r["sessions"], staff_vars[(("R", r["id"], None), f)], r["kind"]))
            else:
                for i in range(r["sessions"]):
                    fac_teach[f].append((per_session, staff_vars[(("S", r["id"], i), f)], r["kind"]))
    if "workload" not in relax:
        for f in inputs["faculty"]:
            pol = f["policy"]
            if pol is None:
                continue
            base = (pol["other"] + f["fixed_commitment_minutes"]) * 100
            terms = fac_teach.get(f["id"], [])
            total = base + sum(c * v for c, v, _ in terms)
            _add(m, total <= pol["max"] * 100)
            _add(m, total >= pol["min"] * 100)
            if pol["exact"] is not None:
                _add(m, total == pol["exact"] * 100)
            for kind, key in (("THEORY", "theory_max"), ("LAB", "lab_max"), ("TUTORIAL", "tutorial_max")):
                if pol[key] is not None:
                    _add(m, sum(c * v for c, v, k in terms if k == kind) <= pol[key] * 100)

    # H8 daily / consecutive limits (scheduled teaching minutes)
    if "daily" not in relax:
        periods = inputs["periods"]
        for f in inputs["faculty"]:
            pol = f["policy"]
            if pol is None:
                continue
            for d in sem["days"]:
                occ = {}
                for p in periods:
                    entries = fac_cells.get((f["id"], (d, p["n"])), [])
                    occ[p["n"]] = sum(t[0] for t in entries) if entries else 0
                if pol["daily_max"] is not None:
                    day_terms = [occ[p["n"]] * pminutes[p["n"]] for p in periods if not isinstance(occ[p["n"]], int)]
                    if day_terms:
                        m.Add(sum(day_terms) <= pol["daily_max"])
                if pol["consecutive_max"] is not None:
                    for i in range(len(periods)):
                        total = 0
                        window = []
                        for j in range(i, len(periods)):
                            if j > i and periods[j]["start"] != periods[j - 1]["end"]:
                                break
                            total += pminutes[periods[j]["n"]]
                            window.append(periods[j]["n"])
                            if total > pol["consecutive_max"]:
                                exprs = [occ[n] for n in window if not isinstance(occ[n], int)]
                                if len(exprs) == len(window):
                                    m.Add(sum(exprs) <= len(window) - 1)
                                break

    # Soft terms
    terms = {}
    pref = []
    for r in inputs["requirements"]:
        if r["preferred_band"] == "ANY":
            continue
        for i in range(r["sessions"]):
            for st in sess_starts[(r["id"], i)]:
                if band[st[1]] != r["preferred_band"]:
                    pref.append(r["priority"] * y[(r["id"], i, st)])
    terms["preference"] = sum(pref) if pref else 0

    spread = []
    for r in inputs["requirements"]:
        if r["sessions"] < 2:
            continue
        for d in sem["days"]:
            vs = [y[(r["id"], i, st)] for i in range(r["sessions"]) for st in sess_starts[(r["id"], i)] if st[0] == d]
            if len(vs) > 1:
                e = m.NewIntVar(0, r["sessions"], f"spread_{r['id']}_{d}")
                m.Add(e >= sum(vs) - 1)
                spread.append(e)
    terms["spread"] = sum(spread) if spread else 0

    gaps = []
    balance = []
    nums = [p["n"] for p in inputs["periods"]]
    for u in inputs["units"]:
        umax = m.NewIntVar(0, len(nums), f"umax_{u}")
        for d in sem["days"]:
            occ = [sum(unit_cells.get((u, (d, n)), [])) for n in nums]
            day_exprs = [o for o in occ if not isinstance(o, int)]
            if day_exprs:
                m.Add(umax >= sum(day_exprs))
            seq = [0] + occ + [0]
            for a, b in zip(seq, seq[1:]):
                if isinstance(a, int) and isinstance(b, int):
                    continue
                t = m.NewBoolVar("")
                m.Add(t >= a - b)
                m.Add(t >= b - a)
                gaps.append(t)
        balance.append(umax)
    terms["gaps"] = sum(gaps) if gaps else 0
    terms["balance"] = sum(balance) if balance else 0

    rooms_used = []
    for r in inputs["requirements"]:
        by_room = defaultdict(list)
        for (rid, i, st, room), v in x.items():
            if rid == r["id"]:
                by_room[room].append(v)
        for room, vs in by_room.items():
            u = m.NewBoolVar(f"ru_{r['id']}_{room}")
            for v in vs:
                m.AddImplication(v, u)
            rooms_used.append(u)
    terms["rooms"] = sum(rooms_used) if rooms_used else 0

    ctx = {"x": x, "y": y, "staff_vars": staff_vars, "sess_starts": sess_starts, "auto": auto}
    return m, terms, ctx


def _extract(solver, inputs, ctx):
    x, staff_vars, auto = ctx["x"], ctx["staff_vars"], ctx["auto"]
    chosen = {}
    for (rid, i, st, room), v in x.items():
        if solver.Value(v):
            chosen[(rid, i)] = (st, room)
    out = []
    for r in inputs["requirements"]:
        for i in range(r["sessions"]):
            st, room = chosen[(r["id"], i)]
            if not auto:
                fac = list(r["staff"])
            else:
                g = ("R", r["id"], None) if r["continuity"] else ("S", r["id"], i)
                fac = [f for f in r["staff"] if solver.Value(staff_vars[(g, f)])]
            out.append(
                {
                    "requirement": r["id"],
                    "index": i,
                    "day": st[0],
                    "start_period": st[1],
                    "n_periods": st[2],
                    "room": room,
                    "faculty": sorted(fac),
                }
            )
    return out


def _hint(model, solver, ctx):
    model.ClearHints()
    for v in list(ctx["x"].values()) + list(ctx["staff_vars"].values()):
        model.AddHint(v, solver.Value(v))


def solve(snapshot, time_limit_s=None, relax=frozenset(), optimise=True):
    inputs, settings = snapshot["inputs"], snapshot["settings"]
    limit = float(time_limit_s if time_limit_s is not None else settings.get("time_limit_s", 60))
    t0 = time.monotonic()
    try:
        model, terms, ctx = build_model(inputs, relax)
    except Exception as exc:  # pragma: no cover - surfaced as application error
        return SolveResult("ERROR", message=f"model build failed: {exc!r}")
    order = settings.get("objective_order") or ["preference", "spread", "gaps", "rooms", "balance"]
    stages = [t for t in order if t in terms and not isinstance(terms[t], int)] if optimise else []
    deadline = t0 + limit
    proven_all = True
    objective = {}
    last_solver = None
    if not stages:
        solver = _params(settings, limit)
        st = solver.Solve(model)
        if st == cp_model.INFEASIBLE:
            return SolveResult("INFEASIBLE", stats=_stats(solver, t0))
        if st == cp_model.MODEL_INVALID:
            return SolveResult("ERROR", message=model.Validate())
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return SolveResult("TIMEOUT", stats=_stats(solver, t0))
        return SolveResult("OPTIMAL", _extract(solver, inputs, ctx), objective, _stats(solver, t0))
    for n, term in enumerate(stages):
        remaining = deadline - time.monotonic()
        stage_limit = max(0.05, remaining / (len(stages) - n))
        model.Minimize(terms[term])
        solver = _params(settings, stage_limit)
        st = solver.Solve(model)
        if st == cp_model.MODEL_INVALID:
            return SolveResult("ERROR", message=model.Validate())
        if st == cp_model.INFEASIBLE:
            if last_solver is None:
                return SolveResult("INFEASIBLE", stats=_stats(solver, t0))
            return SolveResult("ERROR", message=f"stage {term} became infeasible after hinting")
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            if last_solver is None:
                return SolveResult("TIMEOUT", stats=_stats(solver, t0))
            proven_all = False
            objective[term] = {"value": None, "proven_optimal": False, "note": "no improvement within time"}
            continue
        val = int(round(solver.ObjectiveValue()))
        proven = st == cp_model.OPTIMAL
        proven_all &= proven
        objective[term] = {"value": val, "proven_optimal": proven, "bound": int(round(solver.BestObjectiveBound()))}
        model.Add(terms[term] <= val)
        _hint(model, solver, ctx)
        last_solver = solver
        result_sessions = _extract(solver, inputs, ctx)
    return SolveResult(
        "OPTIMAL" if proven_all else "FEASIBLE",
        result_sessions,
        {"order": stages, "stages": objective},
        _stats(last_solver, t0),
    )


def _stats(solver, t0):
    return {
        "wall_seconds": round(time.monotonic() - t0, 3),
        "branches": solver.NumBranches(),
        "conflicts": solver.NumConflicts(),
        "solver_version": SOLVER_VERSION,
    }
