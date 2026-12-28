"""Infeasibility *suggestions*.

These are heuristics obtained by re-solving with one constraint family relaxed. A family whose
relaxation makes the model feasible is reported as a *likely bottleneck*. This is a suggestion,
not a proof: several families may interact, and the real fix may be elsewhere.
"""
from collections import defaultdict

from . import solver as solver_mod
from .preflight import blocked_slots, span, unit_label


def suggest(snapshot, per_try_seconds=10.0):
    out = []
    for fam, desc in solver_mod.RELAX_FAMILIES.items():
        res = solver_mod.solve(snapshot, time_limit_s=per_try_seconds, relax=frozenset([fam]), optimise=False)
        out.append(
            {
                "family": fam,
                "description": desc,
                "feasible_when_relaxed": res.outcome in ("OPTIMAL", "FEASIBLE"),
                "outcome_when_relaxed": res.outcome,
            }
        )
    all_res = solver_mod.solve(
        snapshot, time_limit_s=per_try_seconds, relax=frozenset(solver_mod.RELAX_FAMILIES), optimise=False
    )
    suggestions = []
    for o in out:
        if o["feasible_when_relaxed"]:
            suggestions.append(
                f"Suggestion (not a proof): relaxing {o['description']} makes the timetable feasible; "
                "review those limits/inputs first."
            )
    if all_res.outcome == "INFEASIBLE":
        suggestions.append(
            "Suggestion (not a proof): even with workload, daily, availability and room-booking rules relaxed the "
            "model is infeasible — check student-group demand vs free periods, room capacity/equipment and pinned sessions."
        )
    suggestions.extend(load_hints(snapshot["inputs"]))
    return {"relaxation_trials": out, "suggestions": suggestions, "label": "Inferred bottlenecks — suggestions, not proofs"}


def load_hints(inputs):
    """Tightness indicators: groups / rooms of a kind with demand close to free capacity."""
    hints = []
    unit_b, fac_b, _ = blocked_slots(inputs)
    total = len(inputs["semester"]["days"]) * len(inputs["periods"])
    pmin = sorted(p["end"] - p["start"] for p in inputs["periods"])
    smallest = pmin[0] if pmin else 60
    demand = defaultdict(int)
    for r in inputs["requirements"]:
        for u in r["units"]:
            demand[u] += r["sessions"] * max(1, -(-r["minutes"] // max(pmin[-1] if pmin else 60, 1)))
    for u, need in sorted(demand.items()):
        free = total - len(unit_b[u])
        if free and need / free >= 0.85:
            hints.append(f"Suggestion: student group {unit_label(inputs, u)} uses about {need}/{free} free periods (tight).")
    kind_need = defaultdict(int)
    kind_rooms = defaultdict(int)
    for r in inputs["requirements"]:
        kind_need[r["room_kind"]] += r["sessions"] * r["minutes"]
    for rm in inputs["rooms"]:
        kind_rooms[rm["kind"]] += 1
    week_minutes = sum(p["end"] - p["start"] for p in inputs["periods"]) * len(inputs["semester"]["days"])
    for k, need in kind_need.items():
        cap = kind_rooms.get(k, 0) * week_minutes
        if cap and need / cap >= 0.85:
            hints.append(f"Suggestion: {k.lower()} rooms are about {round(100 * need / cap)}% utilised (tight).")
    return hints
