"""Find shared observed SPaT windows for a route with audited signal directions."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import json
from math import ceil
from pathlib import Path

from _mapo_spat import KST, MAX_CLOCK_DIFFERENCE_MS, STATES, open_sample, sample_digest
from _output import write_json


GREEN_MARGIN_MS = 3000
FINISH_MARGIN_MS = 15000


def local_time(timestamp):
    return datetime.fromtimestamp(timestamp / 1000., tz=KST).isoformat()


def read_states(sample, fields, source):
    records = {site: {} for site in fields}
    row_counts, registration_differences = Counter(), Counter()
    devices = {site: set() for site in fields}
    with open_sample(sample) as stream:
        for row in csv.DictReader(stream):
            site = row["ITST_ID"]
            if site not in fields:
                continue
            when = int(row["TRSM_UTC_TIME"])
            registered = datetime.fromisoformat(row["REG_DT"]).replace(tzinfo=KST).timestamp() * 1000
            state = STATES.get(row[fields[site]].casefold())
            if abs(registered - when) > MAX_CLOCK_DIFFERENCE_MS:
                state = None
                registration_differences[site] += 1
            if when in records[site] and records[site][when] != state:
                raise ValueError(f"Conflicting SPaT colors for junction {site} at {when}.")
            records[site][when] = state
            row_counts[site] += 1
            devices[site].add(row["EQMN_ID"])
    for site in fields:
        if not records[site] or len(devices[site]) != 1 or row_counts[site] != source["sample_rows_per_junction"][site]:
            raise ValueError(f"Source counts or device identity did not qualify for {site}.")
    return records, devices, row_counts, registration_differences


def observed_runs(records, gap_ms):
    groups = []
    last = None
    for when, state in sorted(records.items()):
        if state is None:
            last = None
            continue
        if last is None or when - last > gap_ms:
            groups.append([when, when])
        else:
            groups[-1][1] = when
        last = when
    return groups


def intersect(left, right):
    common = []
    first = second = 0
    while first < len(left) and second < len(right):
        start = max(left[first][0], right[second][0])
        end = min(left[first][1], right[second][1])
        if start < end:
            common.append([start, end])
        if left[first][1] <= right[second][1]:
            first += 1
        else:
            second += 1
    return common


def shared_runs(groups):
    candidates, *remaining = groups
    for group in remaining:
        candidates = intersect(candidates, group)
    return candidates


def longest_s(runs):
    return max(((end - start) / 1000. for start, end in runs), default=0.)


def green_runs(observed, start, end):
    intervals = []
    last = None
    for when, state in observed:
        if when < start:
            continue
        if when > end:
            break
        if state == "Green":
            if last is None:
                intervals.append([when, when])
            else:
                intervals[-1][1] = when
            last = when
        else:
            last = None
    return intervals


def find_starts(records, common, travel_ms, duration_s):
    rows = [sorted(values.items()) for values in records.values()]
    windows = []
    for start, end in common:
        if end - start < round(duration_s * 1000.):
            continue
        green = [green_runs(observed, start, end) for observed in rows]
        count = 0
        earliest = None
        for departure in range((start + 999) // 1000 * 1000, end, 1000):
            time = departure
            stops = []
            for lag, available in zip(travel_ms[:-1], green, strict=True):
                arrival = time + lag
                next_green = next((max(arrival, begin) for begin, finish in available
                                   if max(arrival, begin) + GREEN_MARGIN_MS <= finish), None)
                if next_green is None:
                    break
                stops.append({"estimated_arrival_kst": local_time(arrival), "observed_green_kst": local_time(next_green)})
                time = next_green
            finish = time + travel_ms[-1]
            replay_s = ceil((finish - departure + FINISH_MARGIN_MS) / 1000.)
            if len(stops) != len(green) or departure + replay_s * 1000 > end:
                continue
            count += 1
            if earliest is None:
                earliest = {"start_utc_ms": departure, "start_kst": local_time(departure),
                            "estimated_finish_kst": local_time(finish), "duration_s": replay_s, "stops": stops}
        if count:
            windows.append({"start_kst": local_time(start), "end_kst": local_time(end),
                            "candidate_departures_at_one_second_steps": count, "first_departure": earliest})
    return windows


def audit(sample, source, direction_audit, route, controlled, gap_ms):
    digest = sample_digest(sample)
    if source.get("sample_sha256", digest) != digest:
        raise ValueError("The audited sample must match its source manifest digest.")
    stops = [row["public_id"] for row in route["stops"]]
    fields = {site: direction_audit["selected_fields"][site] for site in stops}
    if (not stops or len(fields) != len(stops) or route["fixture_sha256"] != controlled["fixture_sha256"]
            or stops != [row["geographic_site"] for row in controlled["red_holds"]]):
        raise ValueError("The direction audit, route, and controlled traversal must describe the same ordered stops.")
    records, devices, row_counts, registration_differences = read_states(sample, fields, source)
    observed = {site: observed_runs(values, gap_ms) for site, values in records.items()}
    common = shared_runs(list(observed.values()))
    milestones = [0., *(row["simulation_s"] for row in controlled["red_holds"]), controlled["elapsed_s"]]
    travel_ms = [round((after - before) * 1000.) for before, after in zip(milestones, milestones[1:])]
    if any(gap <= 0 for gap in travel_ms):
        raise ValueError("Controlled route milestones must advance through all signal stops.")
    selected = find_starts(records, common, travel_ms, controlled["elapsed_s"])
    return {"scope": "Offline shared observations and conservative timing screen; native driving is a separate test.",
            "fixture_sha256": route["fixture_sha256"], "archive_source": source, "sample_sha256": digest,
            "maximum_sample_gap_ms": gap_ms, "controlled_travel_time_s": controlled["elapsed_s"],
            "maximum_registration_and_transmission_difference_ms": MAX_CLOCK_DIFFERENCE_MS,
            "green_margin_ms": GREEN_MARGIN_MS, "finish_margin_ms": FINISH_MARGIN_MS,
            "approaches": [{"site": site, "field": fields[site], "device": next(iter(devices[site])),
                            "samples": row_counts[site], "distinct_time_samples": len(records[site]),
                            "samples_excluded_for_clock_difference": registration_differences[site],
                            "states": dict(Counter(state or "Unreported" for state in records[site].values())),
                            "continuous_runs": len(observed[site]), "longest_observed_run_s": longest_s(observed[site])}
                           for site in stops],
            "longest_shared_window_with_site_omitted_s": {
                site: longest_s(shared_runs([values for other, values in observed.items() if other != site]))
                for site in stops if len(stops) > 1},
            "common_observed_windows": [{"start_kst": local_time(a), "end_kst": local_time(b), "duration_s": (b-a) / 1000.}
                                        for a, b in sorted(common, key=lambda pair: pair[1]-pair[0], reverse=True)],
            "windows_with_screened_departures": selected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    for flag in ("source-report", "direction-audit", "route", "controlled-runtime", "report"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--max-gap-ms", type=int, default=2200)
    args = parser.parse_args()
    if args.max_gap_ms <= 0:
        parser.error("Choose a positive observation gap limit.")
    inputs = (args.source_report, args.direction_audit, args.route, args.controlled_runtime)
    result = audit(args.sample, *(json.loads(path.read_text()) for path in inputs), args.max_gap_ms)
    write_json(args.report, result)
    longest = max((entry["duration_s"] for entry in result["common_observed_windows"]), default=0.)
    print(f"Longest shared window {longest:.3f}s; {len(result['windows_with_screened_departures'])} windows with screened departures.")


if __name__ == "__main__":
    main()
