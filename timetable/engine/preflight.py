"""Preflight validation over a frozen snapshot. Errors block solving; warnings are informational.

Every message is actionable and names the offending record.
"""
from collections import defaultdict

from .snapshot import credit_scaled, valid_starts
from ..models import fmt_minutes


def span(inputs, start_n, k):
    """Period numbers covered by k periods starting at period number start_n (by order)."""
    nums = [p["n"] for p in inputs["periods"]]
    if start_n not in nums:
        return None
    i = nums.index(start_n)
    if i + k > len(nums):
        return None
    return nums[i : i + k]


def fmt_credit(scaled):
    """Credit in hundredths of minutes → exact string."""
    whole, frac = divmod(scaled, 100)
    if frac == 0:
        return fmt_minutes(whole)
    return f"{fmt_minutes(whole)} + {frac}/100 min"


def compatible_rooms(inputs, req):
    rooms = []
    for r in inputs["rooms"]:
        if r["kind"] != req["room_kind"]:
            continue
        if r["capacity"] < req["strength"]:
            continue
        if not set(req["equipment"]) <= set(r["equipment"]):
            continue
        if req["allowed_rooms"] and r["id"] not in req["allowed_rooms"]:
            continue
        rooms.append(r)
    return rooms


def blocked_slots(inputs):
    """Return (unit_blocked, faculty_blocked, room_blocked): dict id -> set((day, period))."""
    unit_b = defaultdict(set)
    fac_b = defaultdict(set)
    room_b = defaultdict(set)
    all_units = inputs["units"]
    all_fac = [f["id"] for f in inputs["faculty"]]
    for fe in inputs["fixed_events"]:
        cells = span(inputs, fe["start_period"], fe["n_periods"]) or []
        for p in cells:
            slot = (fe["day"], p)
            for u in all_units if fe["all"] else fe["units"]:
                unit_b[u].add(slot)
            for f in all_fac if fe["all"] else fe["faculty"]:
                fac_b[f].add(slot)
            for r in fe["rooms"]:
                room_b[r].add(slot)
    for b in inputs["bookings"]:
        for p in span(inputs, b["start_period"], b["n_periods"]) or []:
            room_b[b["room"]].add((b["day"], p))
    for f in inputs["faculty"]:
        for d, p in f["unavailable"]:
            fac_b[f["id"]].add((d, p))
    return unit_b, fac_b, room_b


def run_preflight(snapshot):
    inputs = snapshot["inputs"]
    sem = inputs["semester"]
    errors, warnings = [], []

    def err(code, msg):
        errors.append({"code": code, "message": msg})

    def warn(code, msg):
        warnings.append({"code": code, "message": msg})

    periods = inputs["periods"]
    if not periods:
        err("NO_PERIODS", "The semester has no periods defined.")
    if not sem["days"]:
        err("NO_DAYS", "The semester has no working days.")
    nums = [p["n"] for p in periods]
    if len(nums) != len(set(nums)):
        err("DUP_PERIOD", "Duplicate period numbers.")
    for a, b in zip(periods, periods[1:]):
        if b["start"] < a["end"]:
            err("PERIOD_OVERLAP", f"Period P{a['n']} overlaps P{b['n']}.")
    for p in periods:
        if p["end"] <= p["start"]:
            err("PERIOD_BAD", f"Period P{p['n']} ends before it starts.")

    for u in inputs["unapproved_requirements"]:
        err(
            "REQ_UNAPPROVED",
            f"Curriculum requirement '{u['label']}' is not approved. Approve it or remove it; "
            "unapproved demand is never silently dropped.",
        )
    if not inputs["requirements"]:
        err("NO_REQUIREMENTS", "No approved curriculum requirements.")

    for s in inputs["sections"]:
        total = sum(b["strength"] for b in s["batches"])
        if s["batches"] and total > s["strength"]:
            err("BATCH_STRENGTH", f"Batches of section {s['code']} total {total} students > section strength {s['strength']}.")
        if s["batches"] and total < s["strength"]:
            warn("BATCH_PARTIAL", f"Batches of section {s['code']} cover {total} of {s['strength']} students.")

    fac_by_id = {f["id"]: f for f in inputs["faculty"]}
    room_by_id = {r["id"]: r for r in inputs["rooms"]}
    unit_b, fac_b, room_b = blocked_slots(inputs)

    # Duplicate requirements
    seen = {}
    for r in inputs["requirements"]:
        key = (r["course_code"], r["kind"], r["target"]["type"], r["target"]["id"])
        if key in seen:
            err("REQ_DUPLICATE", f"Duplicate requirement {r['course_code']} {r['kind']} for {r['target']['label']} (ids {seen[key]} and {r['id']}).")
        seen[key] = r["id"]

    starts_cache = {}
    req_starts = {}
    for r in inputs["requirements"]:
        label = f"{r['course_code']} {r['kind']} · {r['target']['label']}"
        if r["target"]["type"] == "none" or not r["units"]:
            err("REQ_NO_TARGET", f"{label}: no student group (or the group has no students).")
        if r["strength"] <= 0:
            err("REQ_NO_STRENGTH", f"{label}: target strength is zero.")
        if r["minutes"] not in starts_cache:
            starts_cache[r["minutes"]] = valid_starts(inputs, r["minutes"])
        starts = starts_cache[r["minutes"]]
        if not starts:
            err(
                "REQ_DURATION",
                f"{label}: no run of contiguous periods (without a break) lasts exactly {r['minutes']} min.",
            )
        rooms = compatible_rooms(inputs, r)
        if not rooms:
            err(
                "REQ_NO_ROOM",
                f"{label}: no active {r['room_kind'].lower()} with capacity ≥ {r['strength']}"
                + (f" and equipment {', '.join(r['equipment'])}" if r["equipment"] else "")
                + (" among the allowed rooms" if r["allowed_rooms"] else "")
                + ".",
            )
        # staffing
        if sem["mode"] == "FIXED":
            if len(r["staff"]) != r["staff_count"]:
                err(
                    "STAFF_FIXED",
                    f"{label}: requires {r['staff_count']} assigned instructor(s), {len(r['staff'])} approved assignment(s) found.",
                )
        else:
            if len(r["staff"]) < r["staff_count"]:
                err(
                    "STAFF_POOL",
                    f"{label}: requires {r['staff_count']} instructor(s) but the approved eligibility pool has {len(r['staff'])}.",
                )
        for fid in r["staff"]:
            f = fac_by_id.get(fid)
            if f is None or not f["active"]:
                err("STAFF_INACTIVE", f"{label}: staffed faculty #{fid} is inactive or missing.")
        # feasible placements considering blocks
        usable = []
        for d, p, k in starts:
            cells = [(d, q) for q in span(inputs, p, k)]
            if any(c in unit_b[u] for u in r["units"] for c in cells):
                continue
            if sem["mode"] == "FIXED" and any(c in fac_b[f] for f in r["staff"] for c in cells):
                continue
            if not any(all(c not in room_b[rm["id"]] for c in cells) for rm in rooms):
                continue
            usable.append((d, p, k))
        req_starts[r["id"]] = usable
        if starts and rooms and not usable:
            err("REQ_NO_SLOT", f"{label}: no start time where students, assigned staff and a compatible room are all free.")
        # pins
        for pin in r["pins"]:
            if pin["index"] >= r["sessions"]:
                err("PIN_INDEX", f"{label}: pinned session #{pin['index']} but only {r['sessions']} sessions/week.")
            if (pin["day"], pin["start_period"]) not in {(d, p) for d, p, _ in starts}:
                err("PIN_SLOT", f"{label}: pinned start {pin['day']}/P{pin['start_period']} is not a valid start for {r['minutes']} min.")
            if pin["room"] is not None and pin["room"] not in {rm["id"] for rm in rooms}:
                err("PIN_ROOM", f"{label}: pinned room is not compatible.")

    # Unit demand vs capacity
    total_cells = len(sem["days"]) * len(periods)
    unit_demand = defaultdict(int)
    for r in inputs["requirements"]:
        k = min((st[2] for st in starts_cache.get(r["minutes"]) or []), default=0)
        for u in r["units"]:
            unit_demand[u] += r["sessions"] * k
    for u, need in sorted(unit_demand.items()):
        free = total_cells - len(unit_b[u])
        if need > free:
            err("UNIT_OVERLOAD", f"Student group {unit_label(inputs, u)} needs {need} periods/week but only {free} are free.")

    # Fixed-event conflicts
    occ = defaultdict(list)
    for fe in inputs["fixed_events"]:
        for p in span(inputs, fe["start_period"], fe["n_periods"]) or []:
            for rid in fe["rooms"]:
                occ[("room", rid, fe["day"], p)].append(fe["title"])
            for fid in fe["faculty"]:
                occ[("fac", fid, fe["day"], p)].append(fe["title"])
            for u in fe["units"]:
                occ[("unit", u, fe["day"], p)].append(fe["title"])
        if span(inputs, fe["start_period"], fe["n_periods"]) is None or fe["day"] not in sem["days"]:
            err("FIXED_BAD_SLOT", f"Fixed event '{fe['title']}' lies outside the timetable grid.")
    for b in inputs["bookings"]:
        for p in span(inputs, b["start_period"], b["n_periods"]) or []:
            occ[("room", b["room"], b["day"], p)].append(f"booking by {b['booked_by']}")
        if span(inputs, b["start_period"], b["n_periods"]) is None:
            err("BOOKING_BAD_SLOT", f"Room booking #{b['id']} lies outside the timetable grid.")
    for key, titles in sorted(occ.items(), key=lambda kv: str(kv[0])):
        if len(titles) > 1:
            what, rid, d, p = key
            name = room_by_id.get(rid, {}).get("code", rid) if what == "room" else (
                fac_by_id.get(rid, {}).get("faculty_id", rid) if what == "fac" else unit_label(inputs, rid))
            err("FIXED_CONFLICT", f"Conflicting fixed bookings for {what} {name} on day {d} P{p}: {', '.join(titles)}.")

    # Faculty-level checks
    staffed_dd = defaultdict(list)
    for r in inputs["requirements"]:
        for fid in r["staff"]:
            staffed_dd[fid].append(r)
    staffed = dict(staffed_dd)  # plain dict: lookups below must not insert keys
    for f in inputs["faculty"]:
        fid = f["id"]
        name = f"{f['faculty_id']} ({f['name']})"
        if fid in staffed and sem["require_approved_submission"] and not f["approved_submission"]:
            err("SUBMISSION_MISSING", f"{name} is staffed but has no approved submission (availability unknown).")
        pol = f["policy"]
        if fid in staffed and pol is None:
            err(
                "POLICY_MISSING",
                f"{name} has no approved workload policy" + (" (a policy exists but is not approved)." if f["policy_unapproved"] else "."),
            )
            continue
        if pol is None:
            continue
        if pol["min"] > pol["max"]:
            err("POLICY_BAD", f"{name}: minimum {pol['min']} > maximum {pol['max']} minutes.")
        if pol["exact"] is not None and not (pol["min"] <= pol["exact"] <= pol["max"]):
            err("POLICY_BAD", f"{name}: exact target {pol['exact']} outside [{pol['min']}, {pol['max']}].")
        base = (pol["other"] + f["fixed_commitment_minutes"]) * 100
        if sem["mode"] == "FIXED":
            total = base
            by_kind = defaultdict(int)
            for r in staffed.get(fid, []):
                c = credit_scaled(inputs, r["kind"], r["minutes"]) * r["sessions"]
                total += c
                by_kind[r["kind"]] += c
            _check_bounds(err, name, pol, total, by_kind)
            periods_needed = 0
            for r in staffed.get(fid, []):
                k = min((st[2] for st in starts_cache.get(r["minutes"]) or []), default=0)
                periods_needed += r["sessions"] * k
            free = total_cells - len(fac_b[fid])
            if periods_needed > free:
                err("FAC_OVERLOAD", f"{name} is assigned {periods_needed} periods/week but is available for only {free}.")
        else:
            possible = base + sum(credit_scaled(inputs, r["kind"], r["minutes"]) * r["sessions"] for r in staffed.get(fid, []))
            target_min = pol["exact"] if pol["exact"] is not None else pol["min"]
            if possible < target_min * 100:
                err(
                    "POOL_TOO_SMALL",
                    f"{name}: even teaching every eligible class gives {fmt_credit(possible)} < required {fmt_minutes(target_min)}.",
                )
            if base > pol["max"] * 100:
                err("FIXED_COMMIT_OVER", f"{name}: other/fixed commitments alone exceed maximum {fmt_minutes(pol['max'])}.")

    if sem["mode"] == "AUTO":
        demand = sum(
            credit_scaled(inputs, r["kind"], r["minutes"]) * r["sessions"] * r["staff_count"] for r in inputs["requirements"]
        )
        cap = 0
        for f in inputs["faculty"]:
            if f["id"] in staffed and f["policy"]:
                p = f["policy"]
                lim = p["exact"] if p["exact"] is not None else p["max"]
                cap += max(0, lim * 100 - (p["other"] + f["fixed_commitment_minutes"]) * 100)
        if demand > cap:
            err(
                "AUTO_CAPACITY",
                f"Total staffing demand {fmt_credit(demand)} exceeds the combined remaining capacity {fmt_credit(cap)} of eligible faculty.",
            )

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _check_bounds(err, name, pol, total, by_kind):
    if pol["exact"] is not None and total != pol["exact"] * 100:
        diff = total - pol["exact"] * 100
        err(
            "WORKLOAD_EXACT",
            f"{name}: assigned load {fmt_credit(total)} ≠ exact target {fmt_minutes(pol['exact'])} "
            f"({'over' if diff > 0 else 'short'} by {fmt_credit(abs(diff))}).",
        )
    if total > pol["max"] * 100:
        err("WORKLOAD_MAX", f"{name}: assigned load {fmt_credit(total)} exceeds maximum {fmt_minutes(pol['max'])} by {fmt_credit(total - pol['max'] * 100)}.")
    if total < pol["min"] * 100:
        err("WORKLOAD_MIN", f"{name}: assigned load {fmt_credit(total)} is below minimum {fmt_minutes(pol['min'])} by {fmt_credit(pol['min'] * 100 - total)}.")
    for kind, key in (("THEORY", "theory_max"), ("LAB", "lab_max"), ("TUTORIAL", "tutorial_max")):
        if pol[key] is not None and by_kind.get(kind, 0) > pol[key] * 100:
            err("WORKLOAD_KIND", f"{name}: {kind.lower()} load {fmt_credit(by_kind[kind])} exceeds {kind.lower()} cap {fmt_minutes(pol[key])}.")


def unit_label(inputs, u):
    if u.startswith("B"):
        bid = int(u[1:])
        for s in inputs["sections"]:
            for b in s["batches"]:
                if b["id"] == bid:
                    return f"{s['code']}/{b['code']}"
    else:
        sid = int(u[1:])
        for s in inputs["sections"]:
            if s["id"] == sid:
                return s["code"]
    return u
