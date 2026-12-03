"""Verify both native replay directions against the original timestamped signal observations."""

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime
import csv
from itertools import combinations
import json
from pathlib import Path

from _mapo_spat import KST, MAX_CLOCK_DIFFERENCE_MS, STATES, open_sample, sample_digest
from _output import write_json


SECTORS = {label: index for index, label in enumerate(("NT", "NE", "ET", "SE", "ST", "SW", "WT", "NW"))}


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, KST).isoformat(timespec="milliseconds")


def audited_observations(sample, movements, start, end, max_gap):
    fields = defaultdict(set)
    for movement in movements:
        fields[movement["public_id"]].add(movement["source_field"])
    records = defaultdict(dict)
    with open_sample(sample) as stream:
        for row in csv.DictReader(stream):
            site, when = row["ITST_ID"], int(row["TRSM_UTC_TIME"])
            if site not in fields or not start-max_gap <= when <= end+max_gap:
                continue
            registered = round(datetime.fromisoformat(row["REG_DT"]).replace(tzinfo=KST).timestamp() * 1000)
            for field in fields[site]:
                state = STATES.get(row[field].casefold()) if abs(registered-when) <= MAX_CLOCK_DIFFERENCE_MS else None
                movement = records[(site, field)]
                if when in movement and movement[when] != state:
                    raise ValueError(f"Conflicting observations share one source timestamp at {site} and {field}.")
                movement[when] = state
    support = {}
    for identity, movement in records.items():
        times = sorted(movement)
        first, last = bisect_right(times, start)-1, bisect_left(times, end)
        if first < 0 or last >= len(times):
            raise ValueError(f"The replay is not bracketed by observations at {identity}.")
        supported = times[first:last+1]
        if (any(movement[time] is None for time in supported)
                or any(right-left > max_gap for left, right in zip(supported, supported[1:]))):
            raise ValueError(f"Invalid or missing observations interrupt the replay at {identity}.")
        support[identity] = supported, movement
    return support


def crossing_report(crossing, approach, opposing, support, start, step):
    when = start + crossing["replay_tick"]*step
    identity = (approach["public_id"], approach["source_field"])
    times, states = support[identity]
    before, after = bisect_right(times, when)-1, bisect_left(times, when)
    lo, hi = before, after
    green = states[times[before]] == states[times[after]] == "Green"
    if green:
        while lo > 0 and states[times[lo-1]] == "Green":
            lo -= 1
        while hi+1 < len(times) and states[times[hi+1]] == "Green":
            hi += 1
    opposing_state = next(event["state"] for event in reversed(opposing["changes"])
                          if event["at_tick"] <= crossing["replay_tick"])
    hold = approach.get("observed_red_hold")
    return {"public_id":identity[0], "driven_field":identity[1],
            "crossing_kst":stamp(when), "crossing_simulation_s":crossing["replay_time_s"],
            "native_crossing_state":crossing["phase_at_crossing"], "observed_green_on_both_sides":green,
            "last_observed_green_margin_s":(times[hi]-when)/1000. if green else None,
            "first_observed_green_margin_s":(when-times[lo])/1000. if green else None,
            "adjacent_support_gap_s":(times[after]-times[before])/1000.,
            "opposing_replay_state_at_crossing":opposing_state,
            "red_hold_bumper_clearance_m":hold["bumper_distance_m"] if hold else None}


def sector(movement):
    return SECTORS[movement["source_field"].split("_", 1)[0]]


def perpendicular_phase_checks(junctions, end_tick):
    checks = []
    for movements in junctions.values():
        for first, second in combinations(movements, 2):
            if abs(sector(first)-sector(second)) not in (2, 6):
                continue
            start = 0
            colors = [None, None]
            overlap = 0
            events = defaultdict(dict)
            for index, movement in enumerate((first, second)):
                for event in movement["changes"]:
                    events[event["at_tick"]][index] = event["state"]
            for tick, changes in sorted(events.items()):
                if colors == ["Green", "Green"]:
                    overlap += tick-start
                for index, color in changes.items():
                    colors[index] = color
                start = tick
            if colors == ["Green", "Green"]:
                overlap += end_tick+1-start
            checks.append({"public_id":first["public_id"],
                           "fields":[first["source_field"], second["source_field"]],
                           "simultaneous_protected_green_ticks":overlap})
    return checks


def verify(sample, coverage, runtime):
    schedule = runtime["source_schedule"]
    start, step = schedule["start_utc_ms"], schedule["fixed_tick_ms"]
    end = start + schedule["end_tick"]*step
    if coverage["sample_sha256"] != schedule["source_sample_sha256"] or sample_digest(sample) != coverage["sample_sha256"]:
        raise ValueError("The coverage report and schedule must reference the same official sample.")
    movements = schedule["approaches"]
    support = audited_observations(sample, movements, start, end, schedule["maximum_source_gap_ms"])
    observed = {(identity, row["at_tick"]):state for row in runtime["native_phase_changes"]
                for identity, state in row["observed_by_id"].items()}
    official_events = sum(len(movement["changes"]) for movement in movements)
    confirmed_events = 0
    for movement in movements:
        _, states = support[(movement["public_id"], movement["source_field"])]
        for event in movement["changes"]:
            key = movement["source_signal_id"], event["at_tick"]
            if states.get(event["first_observed_utc_ms"]) == observed.get(key) == event["state"]:
                confirmed_events += 1
    by_signal = {row["source_signal_id"]:row for row in runtime["approaches"]}
    by_junction = defaultdict(list)
    for movement in runtime["approaches"]:
        by_junction[movement["junction_id"]].append(movement)
    driven = [by_signal[identity[0]] for identity in runtime["driven_approach_signal_ids"]]
    summaries = []
    for crossing, approach in zip(runtime["line_crossings"], driven):
        if crossing["junction_id"] != approach["junction_id"]:
            raise ValueError("The native crossings must match the order of the driven approaches.")
        opposing, = [row for row in by_junction[approach["junction_id"]] if abs(sector(approach)-sector(row)) == 4]
        summaries.append(crossing_report(crossing, approach, opposing, support, start, step))
    finish = start + runtime["route_exit"]["replay_tick"]*step if runtime["route_exit"] else None
    checked = (runtime["passed"] and len(driven) == len(summaries) and official_events == confirmed_events
               and all(row["observed_green_on_both_sides"] and row["native_crossing_state"] == "Green" for row in summaries))
    return {"scope":"Historical reference drive while the selected straight approaches replay official phases.",
            "passed":checked, "native_runtime_passed":runtime["passed"],
            "fixture_sha256":schedule["fixture_sha256"], "source_archive":coverage["archive_source"],
            "start_kst":stamp(start), "replay_end_kst":stamp(end), "finish_kst":stamp(finish) if finish else None,
            "distance_m":runtime["route_distance_m"], "duration_s":(finish-start)/1000. if finish else None,
            "maximum_speed_kph":runtime["maximum_speed_kph"], "target_speed_kph":runtime["target_speed_kph"],
            "maximum_allowed_speed_kph":runtime["maximum_allowed_speed_kph"],
            "observed_approaches":len(movements), "official_initial_and_transition_events":official_events,
            "driven_approach_fields": sorted({row["source_field"] for row in driven}),
            "observed_perpendicular_phase_checks":perpendicular_phase_checks(by_junction,schedule["end_tick"]),
            "confirmed_against_native_and_official_events":confirmed_events,
            "native_state_readbacks":runtime["native_actor_state_readback_checks"],
            "red_holds":runtime["observed_red_holds"], "red_crossings":len(runtime["red_crossings"]),
            "yellow_crossings":len(runtime["yellow_crossings"]), "contacts":len(runtime["contact_events"]),
            "body_occupancy":runtime["planned_lane_occupancy"], "crossings":summaries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "coverage", "runtime", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.sample, json.loads(args.coverage.read_text()), json.loads(args.runtime.read_text()))
    write_json(args.output, result)
    if not result["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
