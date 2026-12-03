"""Compare continuous official SPaT coverage for opposing straight routes."""

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path

from _mapo_spat import MAX_CLOCK_DIFFERENCE_MS, route_fields, sample_digest
from _output import write_json


module = importlib.util.spec_from_file_location(
    "shared_windows", Path(__file__).with_name("audit-mapo-spat-shared-windows.py"))
shared = importlib.util.module_from_spec(module)
module.loader.exec_module(shared)


def coverage(sample, source, direction_audit, first_route, second_route, gap_ms):
    checksum = sample_digest(sample)
    if source["sample_sha256"] != checksum:
        raise ValueError("Use the verified sample for these signal observations.")
    if first_route["fixture_sha256"] != second_route["fixture_sha256"]:
        raise ValueError("Both directions must use the same native map.")
    fields = [route_fields(direction_audit, route["stops"]) for route in (first_route, second_route)]
    if list(fields[0]) != list(reversed(fields[1])) or any(fields[0][site] == fields[1][site] for site in fields[0]):
        raise ValueError("Both routes must cross the same intersections in opposite order and directions.")
    directions = []
    by_direction = []
    states_by_direction = []
    for lane_fields in fields:
        records, devices, source_counts, clock_exclusions = shared.read_states(sample, lane_fields, source)
        runs = {site: shared.observed_runs(values, gap_ms) for site, values in records.items()}
        by_direction.append(runs)
        states_by_direction.append(records)
        common = shared.shared_runs(list(runs.values()))
        directions.append({"ordered_public_ids": list(lane_fields),
                           "longest_observed_s": shared.longest_s(common),
                           "common_observed_windows": describe_windows(common),
                           "approaches": [{"site": site, "field": field, "device": next(iter(devices[site])),
                                           "source_samples": source_counts[site],
                                           "clock_excluded_samples": clock_exclusions[site],
                                           "usable_state_samples": sum(state is not None for state in records[site].values()),
                                           "distinct_time_samples": len(records[site]),
                                           "longest_observed_s": shared.longest_s(runs[site])}
                                          for site, field in lane_fields.items()]})
    common = shared.shared_runs([runs[site] for runs in by_direction for site in runs])
    paired_states = []
    for site in fields[0]:
        first, second = (records[site] for records in states_by_direction)
        counts = Counter((first[time], second[time]) for time in first.keys() & second.keys()
                         if first[time] is not None and second[time] is not None)
        paired_states.append({"site": site, "first_route_field": fields[0][site], "second_route_field": fields[1][site],
                              "paired_observations": sum(counts.values()),
                              "different_color_observations": sum(count for (a, b), count in counts.items() if a != b),
                              "state_pair_counts": [{"first_route_state": a, "second_route_state": b, "records": count}
                                                    for (a, b), count in sorted(counts.items())]})
    return {"scope": "Observed straight-movement states and uninterrupted support across both approaches.",
            "fixture_sha256": first_route["fixture_sha256"], "archive_source": source,
            "sample_sha256": checksum, "maximum_sample_gap_ms": gap_ms,
            "maximum_clock_difference_ms": MAX_CLOCK_DIFFERENCE_MS,
            "paired_approaches": sum(len(direction) for direction in fields),
            "directions": directions, "opposing_colors_at_exact_shared_timestamps": paired_states,
            "longest_observed_both_directions_s": shared.longest_s(common),
            "common_observed_both_directions_windows": describe_windows(common)}


def describe_windows(windows):
    return [{"start_kst": shared.local_time(first), "end_kst": shared.local_time(last),
             "duration_s": (last-first) / 1000.}
            for first, last in sorted(windows, key=lambda pair: pair[1]-pair[0], reverse=True)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "source-report", "direction-audit", "first-route", "second-route", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--max-gap-ms", default=2200, type=int)
    args = parser.parse_args()
    if args.max_gap_ms <= 0:
        parser.error("Choose a positive observation gap.")
    inputs = [json.loads(path.read_text()) for path in
              (args.source_report, args.direction_audit, args.first_route, args.second_route)]
    result = coverage(args.sample, *inputs, args.max_gap_ms)
    write_json(args.output, result)
    print(f"{result['paired_approaches']} approaches, {result['longest_observed_both_directions_s']:.3f}s "
          "longest continuous common window.")


if __name__ == "__main__":
    main()
