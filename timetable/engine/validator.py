"""Independent hard-constraint validator.

Reads persisted ``ScheduledSession`` rows and the frozen snapshot. It intentionally does NOT import
the solver or preflight modules and does not look at the solver status: it re-derives the time grid,
blocked cells and workload from the snapshot and checks every hard rule from scratch.
"""
from collections import defaultdict

DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _period_list(inputs):
    return sorted(inputs["periods"], key=lambda p: p["n"])


def _cells(plist, start_n, k):
    nums = [p["n"] for p in plist]
    if start_n not in nums:
        return None
    i = nums.index(start_n)
    if k < 1 or i + k > len(nums):
        return None
    return plist[i : i + k]


def sessions_from_run(run):
    """Load persisted candidate rows as plain dicts (what the validator checks)."""
    out = []
    for s in run.sessions.prefetch_related("faculty").order_by("id"):
        out.append(
            {
                "requirement": s.requirement_key,
                "index": s.session_index,
                "day": s.day,
                "start_period": s.start_period,
                "n_periods": s.n_periods,
                "start_minute": s.start_minute,
                "end_minute": s.end_minute,
                "room": s.room_id,
                "faculty": sorted(f.id for f in s.faculty.all()),
            }
        )
    return out


def validate(inputs, sessions):
    v = []  # violations

    def bad(code, msg):
        v.append({"code": code, "message": msg})

    sem = inputs["semester"]
    plist = _period_list(inputs)
    pmin = {p["n"]: p["end"] - p["start"] for p in plist}
    req_by_id = {r["id"]: r for r in inputs["requirements"]}
    room_by_id = {r["id"]: r for r in inputs["rooms"]}
    fac_by_id = {f["id"]: f for f in inputs["faculty"]}
    all_units = list(inputs["units"])

    if inputs.get("unapproved_requirements"):
        bad("UNAPPROVED_INPUT", f"{len(inputs['unapproved_requirements'])} unapproved requirement(s) in snapshot")

    # ---- blocked cells (re-derived) ----
    unit_block = defaultdict(set)
    fac_block = defaultdict(set)
    room_block = defaultdict(set)
    for fe in inputs["fixed_events"]:
        cs = _cells(plist, fe["start_period"], fe["n_periods"]) or []
        for p in cs:
            cell = (fe["day"], p["n"])
            for u in (all_units if fe["all"] else fe["units"]):
                unit_block[u].add(cell)
            for f in ([f["id"] for f in inputs["faculty"]] if fe["all"] else fe["faculty"]):
                fac_block[f].add(cell)
            for r in fe["rooms"]:
                room_block[r].add(cell)
    for b in inputs["bookings"]:
        for p in _cells(plist, b["start_period"], b["n_periods"]) or []:
            room_block[b["room"]].add((b["day"], p["n"]))
    for f in inputs["faculty"]:
        for d, p in f["unavailable"]:
            fac_block[f["id"]].add((d, p))

    # ---- H1 counts / duplicates ----
    seen = defaultdict(list)
    for s in sessions:
        seen[(s["requirement"], s["index"])].append(s)
        if s["requirement"] not in req_by_id:
            bad("UNKNOWN_REQUIREMENT", f"Session references requirement #{s['requirement']} not in the approved snapshot")
    for key, lst in seen.items():
        if len(lst) > 1:
            bad("DUPLICATE_SESSION", f"Requirement #{key[0]} instance {key[1]} placed {len(lst)} times")
    for r in inputs["requirements"]:
        placed = [s for s in sessions if s["requirement"] == r["id"]]
        label = f"{r['course_code']} {r['kind']} · {r['target']['label']}"
        if len(placed) != r["sessions"]:
            bad("SESSION_COUNT", f"{label}: {len(placed)} sessions scheduled, curriculum requires exactly {r['sessions']}")
        idxs = sorted(s["index"] for s in placed)
        if idxs != list(range(r["sessions"])) and len(placed) == r["sessions"]:
            bad("SESSION_INDEX", f"{label}: instance numbers {idxs} are not 0..{r['sessions'] - 1}")

    unit_occ = defaultdict(list)
    room_occ = defaultdict(list)
    fac_occ = defaultdict(list)
    fac_day_minutes = defaultdict(int)
    fac_credit = defaultdict(int)
    fac_kind_credit = defaultdict(lambda: defaultdict(int))
    req_staff_sets = defaultdict(set)
    days = set(sem["days"])

    for s in sessions:
        r = req_by_id.get(s["requirement"])
        if r is None:
            continue
        label = f"{r['course_code']} {r['kind']} · {r['target']['label']} #{s['index'] + 1}"
        # H1 duration / contiguity / day
        if s["day"] not in days:
            bad("BAD_DAY", f"{label}: day {s['day']} is not a working day")
        cs = _cells(plist, s["start_period"], s["n_periods"])
        if cs is None:
            bad("BAD_PERIOD", f"{label}: periods P{s['start_period']}+{s['n_periods']} outside the grid")
            continue
        for a, b in zip(cs, cs[1:]):
            if b["start"] != a["end"]:
                bad("NOT_CONTIGUOUS", f"{label}: spans a break between P{a['n']} and P{b['n']}")
        dur = sum(p["end"] - p["start"] for p in cs)
        if dur != r["minutes"]:
            bad("DURATION", f"{label}: lasts {dur} min, curriculum requires exactly {r['minutes']} min")
        if s.get("start_minute") is not None and (s["start_minute"] != cs[0]["start"] or s["end_minute"] != cs[-1]["end"]):
            bad("TIME_MISMATCH", f"{label}: stored clock times do not match the periods")
        cells = [(s["day"], p["n"]) for p in cs]
        # H5 room
        room = room_by_id.get(s["room"])
        if room is None:
            bad("ROOM_UNKNOWN", f"{label}: room #{s['room']} not in snapshot / inactive")
        else:
            if room["kind"] != r["room_kind"]:
                bad("ROOM_KIND", f"{label}: room {room['code']} is {room['kind']}, requires {r['room_kind']}")
            if room["capacity"] < r["strength"]:
                bad("ROOM_CAPACITY", f"{label}: room {room['code']} holds {room['capacity']} < {r['strength']} students")
            missing = set(r["equipment"]) - set(room["equipment"])
            if missing:
                bad("ROOM_EQUIPMENT", f"{label}: room {room['code']} lacks {', '.join(sorted(missing))}")
            if r["allowed_rooms"] and room["id"] not in r["allowed_rooms"]:
                bad("ROOM_NOT_ALLOWED", f"{label}: room {room['code']} not in allowed list")
            for c in cells:
                if c in room_block[room["id"]]:
                    bad("ROOM_BLOCKED", f"{label}: room {room['code']} is booked/fixed at {DAY[c[0]]} P{c[1]}")
                room_occ[(room["id"], c)].append(label)
        # H2 students
        for u in r["units"]:
            for c in cells:
                if c in unit_block[u]:
                    bad("GROUP_BLOCKED", f"{label}: student group {u} has a fixed event at {DAY[c[0]]} P{c[1]}")
                unit_occ[(u, c)].append(label)
        # H7 staffing
        fac = list(s["faculty"])
        if len(fac) != len(set(fac)):
            bad("STAFF_DUP", f"{label}: duplicate instructor")
        if len(set(fac)) != r["staff_count"]:
            bad("STAFF_COUNT", f"{label}: {len(set(fac))} instructor(s), requires {r['staff_count']}")
        if sem["mode"] == "FIXED":
            if sorted(set(fac)) != sorted(r["staff"]):
                bad("STAFF_NOT_ASSIGNED", f"{label}: instructors differ from the approved fixed assignment")
        else:
            for f in fac:
                if f not in r["staff"]:
                    bad("STAFF_NOT_ELIGIBLE", f"{label}: faculty #{f} is not in the approved eligibility pool")
        req_staff_sets[r["id"]].add(tuple(sorted(fac)))
        for f in set(fac):
            frec = fac_by_id.get(f)
            fname = frec["faculty_id"] if frec else f"#{f}"
            if frec is None or not frec["active"]:
                bad("STAFF_INACTIVE", f"{label}: faculty {fname} inactive or unknown")
            for c in cells:
                if c in fac_block[f]:
                    bad("FACULTY_UNAVAILABLE", f"{label}: {fname} unavailable/fixed at {DAY[c[0]]} P{c[1]}")
                fac_occ[(f, c)].append(label)
            fac_day_minutes[(f, s["day"])] += dur
            pct = 100 if sem["credit_policy"] == "ACTUAL" else sem["credit_pct"][r["kind"]]
            fac_credit[f] += dur * pct
            fac_kind_credit[f][r["kind"]] += dur * pct

    for r in inputs["requirements"]:
        if sem["mode"] == "AUTO" and r["continuity"] and len(req_staff_sets[r["id"]]) > 1:
            bad("CONTINUITY", f"{r['course_code']} {r['kind']} · {r['target']['label']}: different instructors across sessions")
        for pin in r["pins"]:
            match = [s for s in sessions if s["requirement"] == r["id"] and s["index"] == pin["index"]]
            if not match or (match[0]["day"], match[0]["start_period"]) != (pin["day"], pin["start_period"]) or (
                pin["room"] is not None and match[0]["room"] != pin["room"]
            ):
                bad("PIN", f"{r['course_code']} {r['kind']} · {r['target']['label']}: pinned instance {pin['index']} not at pinned slot")

    for (u, c), labels in unit_occ.items():
        if len(labels) > 1:
            bad("GROUP_CLASH", f"Student group {u} double-booked at {DAY[c[0]]} P{c[1]}: {'; '.join(labels)}")
    for (rid, c), labels in room_occ.items():
        if len(labels) > 1:
            bad("ROOM_CLASH", f"Room {room_by_id[rid]['code']} double-booked at {DAY[c[0]]} P{c[1]}: {'; '.join(labels)}")
    for (f, c), labels in fac_occ.items():
        if len(labels) > 1:
            name = fac_by_id[f]["faculty_id"] if f in fac_by_id else f
            bad("FACULTY_CLASH", f"Faculty {name} double-booked at {DAY[c[0]]} P{c[1]}: {'; '.join(labels)}")

    # ---- H8 workload ----
    workload = []
    for f in inputs["faculty"]:
        pol = f["policy"]
        teach = fac_credit.get(f["id"], 0)
        other = 0 if pol is None else pol["other"]
        total = teach + (other + f["fixed_commitment_minutes"]) * 100
        row = {
            "faculty": f["id"],
            "faculty_id": f["faculty_id"],
            "name": f["name"],
            "teaching_credit_x100": teach,
            "other_minutes": other,
            "fixed_commitment_minutes": f["fixed_commitment_minutes"],
            "total_x100": total,
            "by_kind_x100": dict(fac_kind_credit.get(f["id"], {})),
            "policy": pol,
            "violations": [],
        }
        name = f"{f['faculty_id']} ({f['name']})"

        def fbad(code, msg):
            bad(code, msg)
            row["violations"].append(msg)

        if pol is None:
            if teach:
                fbad("POLICY_MISSING", f"{name}: teaches but has no approved workload policy")
        else:
            if total > pol["max"] * 100:
                fbad("WORKLOAD_MAX", f"{name}: {total / 100:g} min > maximum {pol['max']} min (over by {(total - pol['max'] * 100) / 100:g} min)")
            if total < pol["min"] * 100:
                fbad("WORKLOAD_MIN", f"{name}: {total / 100:g} min < minimum {pol['min']} min (short by {(pol['min'] * 100 - total) / 100:g} min)")
            if pol["exact"] is not None and total != pol["exact"] * 100:
                fbad("WORKLOAD_EXACT", f"{name}: {total / 100:g} min ≠ exact target {pol['exact']} min")
            for kind, key in (("THEORY", "theory_max"), ("LAB", "lab_max"), ("TUTORIAL", "tutorial_max")):
                got = fac_kind_credit.get(f["id"], {}).get(kind, 0)
                if pol[key] is not None and got > pol[key] * 100:
                    fbad("WORKLOAD_KIND", f"{name}: {kind.lower()} {got / 100:g} min > cap {pol[key]} min")
            for d in sem["days"]:
                dm = fac_day_minutes.get((f["id"], d), 0)
                if pol["daily_max"] is not None and dm > pol["daily_max"]:
                    fbad("DAILY_MAX", f"{name}: {dm} min on {DAY[d]} > daily max {pol['daily_max']} min")
                if pol["consecutive_max"] is not None:
                    run = 0
                    prev = None
                    for p in plist:
                        busy = bool(fac_occ.get((f["id"], (d, p["n"]))))
                        if busy and prev is not None and prev["end"] == p["start"] and run > 0:
                            run += p["end"] - p["start"]
                        elif busy:
                            run = p["end"] - p["start"]
                        else:
                            run = 0
                        if run > pol["consecutive_max"]:
                            fbad("CONSECUTIVE_MAX", f"{name}: {run} consecutive min on {DAY[d]} > limit {pol['consecutive_max']} min")
                            run = 0
                        prev = p
        workload.append(row)

    return {"passed": not v, "violations": v, "violation_count": len(v), "workload": workload}
