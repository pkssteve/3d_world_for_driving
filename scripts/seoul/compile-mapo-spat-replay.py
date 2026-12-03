"""Compile contiguous historic Seoul SPaT observations into an isolated CARLA schedule."""

import argparse
from collections import defaultdict
import csv
from datetime import datetime
import json
from pathlib import Path

from _mapo_spat import KST, STATES, open_sample, sample_digest
from _output import write_json


STEP_MS = 50


def timeline(rows, start, finish, gap_limit):
    before = [when for when in rows if when <= start]
    after = [when for when in rows if when >= finish]
    if not before or not after:
        raise ValueError("The selected subject needs observations on both sides of the replay interval.")
    earliest, latest = max(before), min(after)
    window = sorted((when, color) for when, color in rows.items() if earliest <= when <= latest)
    if any(next_time - time > gap_limit for (time, _), (next_time, _) in zip(window, window[1:])):
        raise ValueError("The requested replay includes a data gap. Choose a shorter fully observed period.")
    if any(color not in STATES for _, color in window):
        raise ValueError("This replay needs an observed protected green, clearance, or full red at every sample.")
    first_time, first = window[0]
    changes = [{"at_tick": 0, "state": STATES[first], "first_observed_utc_ms": first_time,
                "last_previous_sample_utc_ms": None}]
    previous_time, previous = first_time, first
    for when, color in window[1:]:
        if when > finish:
            break
        if color != previous:
            changes.append({"at_tick": (when - start + STEP_MS - 1) // STEP_MS, "state": STATES[color],
                            "first_observed_utc_ms": when, "last_previous_sample_utc_ms": previous_time})
        previous_time, previous = when, color
    return changes, len(window)


def compile_schedule(sample_path, timing, route, start, duration):
    if "source_archive_sha256s" in timing:
        archives = timing["source_archive_sha256s"]
        attribution = {"source_archive_sha256s": archives}
    else:
        archives = [timing["source_archive_sha256"]]
        attribution = {"source_archive_sha256": archives[0]}
    if (not archives or any(not archive or len(archive) != 64 for archive in archives)
            or timing["sample_sha256"] != sample_digest(sample_path)):
        raise ValueError("Use the verified Seoul archive sample referenced by the timing report.")
    by_id = defaultdict(dict)
    for row in timing["approaches"]:
        by_id[row["public_id"]][row["field"]] = row
    controls = []
    for stop in route["stops"]:
        definitions = by_id[stop["public_id"]]
        field = stop.get("spat_straight_status_field")
        if field is None and len(definitions) == 1:
            field = next(iter(definitions))
        if field not in definitions:
            raise ValueError("Choose the independently audited field for each source intersection approach.")
        controls.append((stop, definitions[field]))
    headers = defaultdict(set)
    for stop, definition in controls:
        headers[stop["public_id"]].add(definition["field"])
    observations = defaultdict(dict)
    equipment = defaultdict(set)
    with open_sample(sample_path) as stream:
        for row in csv.DictReader(stream):
            identity = row["ITST_ID"]
            if identity not in headers:
                continue
            when = int(row["TRSM_UTC_TIME"])
            for field in headers[identity]:
                color = row[field].lower()
                key = (identity, field)
                records = observations[key]
                if when in records and records[when] != color:
                    raise ValueError("Conflicting public SPaT colors share the same time and approach.")
                records[when] = color
                equipment[key].add(row["EQMN_ID"])
    finish = start + duration * 1000
    approaches = []
    for stop, reference in controls:
        identity = stop["public_id"]
        key = (identity, reference["field"])
        if len(equipment[key]) != 1:
            raise ValueError("This replay requires one unambiguous reporting device per approach.")
        changes, count = timeline(observations[key], start, finish, timing["max_transition_gap_ms"])
        approaches.append({**stop, "source_field": reference["field"], "device": next(iter(equipment[key])),
                           "source_signal_group": reference["signal_group_code"], "observations_with_bounds": count,
                           "changes": changes})
    scope = ("Historical replay of two matched straight approaches. Other signal movements are out of scope."
             if len(approaches) == 2 else "Historical replay of matched straight approaches.")
    return {"scope": scope,
            "fixture_sha256": route["fixture_sha256"], **attribution,
            "source_sample_sha256": timing["sample_sha256"], "fixed_tick_ms": STEP_MS,
            "start_utc_ms": start, "start_kst": datetime.fromtimestamp(start / 1000, tz=KST).isoformat(),
            "end_tick": duration * 1000 // STEP_MS, "maximum_source_gap_ms": timing["max_transition_gap_ms"],
            "approaches": approaches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--timing", type=Path, required=True)
    parser.add_argument("--route", type=Path, required=True)
    parser.add_argument("--start-kst", required=True)
    parser.add_argument("--duration-s", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    local = datetime.fromisoformat(args.start_kst)
    if local.tzinfo is not None or args.duration_s < 1:
        parser.error("Use a local KST timestamp without a UTC offset and a positive duration.")
    start = int(local.replace(tzinfo=KST).timestamp() * 1000)
    timing = json.loads(args.timing.read_text())
    route = json.loads(args.route.read_text())
    result = compile_schedule(args.sample, timing, route, start, args.duration_s)
    write_json(args.output, result)
    for row in result["approaches"]:
        print(row["public_id"], [(phase["at_tick"], phase["state"]) for phase in row["changes"]])


if __name__ == "__main__":
    main()
