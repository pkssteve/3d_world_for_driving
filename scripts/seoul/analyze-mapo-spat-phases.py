"""Measure observed Seoul SPaT phase intervals for geographically matched approaches."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
from statistics import median

from _output import write_json


KST = timezone(timedelta(hours=9))
STATE = {"stop-and-remain": "Red", "protected-clearance": "Yellow",
         "protected-movement-allowed": "Green"}


def expected_windows(report):
    return [(int(start), int(end)) for start, end in report["selected_windows_utc_ms"]]


def qualified_intervals(samples, max_gap_ms):
    runs = []
    for state, bunch in groupby(samples, key=lambda row: row[1]):
        active = []
        for time, _ in bunch:
            if active and time - active[-1] > max_gap_ms:
                runs.append((state, active))
                active = []
            active.append(time)
        runs.append((state, active))
    intervals = []
    for index in range(1, len(runs) - 1):
        state, observations = runs[index]
        if state is None or runs[index - 1][0] is None or runs[index + 1][0] is None:
            continue
        first, last = observations[0], observations[-1]
        previous_state, later_state = runs[index - 1][0], runs[index + 1][0]
        older, newer = runs[index - 1][1][-1], runs[index + 1][1][0]
        if state in (previous_state, later_state) or first - older > max_gap_ms or newer - last > max_gap_ms:
            continue
        intervals.append({"state": state, "observations": len(observations),
                          "start_bounds_utc_ms": [older, first], "end_bounds_utc_ms": [last, newer],
                          "duration_lower_s": (last - first) / 1000., "duration_upper_s": (newer - older) / 1000.,
                          "previous_state": previous_state, "next_state": later_state})
    return intervals


def analyze(sample_path, source, joins, max_gap_ms):
    fields = {row["public_id"]: row for report in joins for row in report["approaches"]
              if row["spat_straight_status_field"] is not None}
    windows = expected_windows(source)
    readings, identity_counts, states, time_mismatches = defaultdict(list), defaultdict(Counter), defaultdict(Counter), Counter()
    with sample_path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            identity, equipment = row["ITST_ID"], row["EQMN_ID"]
            if identity not in fields:
                continue
            when = int(row["TRSM_UTC_TIME"])
            matches = [index for index, (start, end) in enumerate(windows) if start <= when < end]
            if len(matches) != 1:
                raise ValueError("Each source sample must fall in exactly one selected window.")
            metadata_time = datetime.fromisoformat(row["REG_DT"]).replace(tzinfo=KST).timestamp() * 1000
            time_mismatches[identity] += abs(when - metadata_time) > 1000
            incoming_state = row[fields[identity]["spat_straight_status_field"]]
            states[identity][incoming_state] += 1
            identity_counts[identity][equipment] += 1
            readings[identity, equipment, matches[0]].append((when, STATE.get(incoming_state.lower())))

    approaches = []
    for identity, approach in sorted(fields.items()):
        phases = []
        raw_conflicts = duplicates = 0
        sample_windows = []
        for (key, equipment, index), rows in sorted(readings.items()):
            if key != identity:
                continue
            unique = []
            for when, entries in groupby(sorted(rows, key=lambda item: item[0]), key=lambda item: item[0]):
                duplicates_list = list(entries)
                values = {state for _, state in duplicates_list}
                duplicates += len(duplicates_list) - 1
                raw_conflicts += len(values) > 1
                unique.append((when, next(iter(values)) if len(values) == 1 else None))
            gaps = [b[0] - a[0] for a, b in zip(unique, unique[1:])]
            sample_windows.append({"equipment": equipment, "window_index": index, "observations": len(unique),
                                   "first_utc_ms": unique[0][0], "latest_utc_ms": unique[-1][0],
                                   "gap_count_over_cap": sum(delta > max_gap_ms for delta in gaps)})
            phases.extend({**interval, "equipment": equipment, "window_index": index}
                          for interval in qualified_intervals(unique, max_gap_ms))
        summary = {}
        for state in STATE.values():
            matched = [interval for interval in phases if interval["state"] == state]
            if matched:
                summary[state] = {"bounded_intervals": len(matched),
                    "duration_lower_median_s": median(row["duration_lower_s"] for row in matched),
                    "duration_upper_median_s": median(row["duration_upper_s"] for row in matched),
                    "duration_lower_min_s": min(row["duration_lower_s"] for row in matched),
                    "duration_upper_max_s": max(row["duration_upper_s"] for row in matched)}
        if source["sample_rows_per_junction"].get(identity, 0) != sum(identity_counts[identity].values()):
            raise ValueError("Measured SPaT observations do not match the validated source row count.")
        approaches.append({"public_id": identity, "public_name": approach["public_name"],
            "signal_group_code": approach["qualified_group_code"], "field": approach["spat_straight_status_field"],
            "state_counts": dict(states[identity]), "equipment_counts": dict(identity_counts[identity]),
            "registration_and_transmission_mismatch_count_over_1s": time_mismatches[identity],
            "duplicate_timestamp_samples": duplicates, "conflicting_timestamp_samples": raw_conflicts,
            "sample_windows": sample_windows, "duration_statistics": summary, "intervals": phases})
    return {"scope": "Prior-day observed SPaT straight-through phases for the matched approaches; censored gaps excluded.",
            "source_archive_sha256": source["archive_sha256"], "sample_sha256": sha256(sample_path.read_bytes()).hexdigest(),
            "window_labels_kst": source["selected_window_labels_kst"], "max_transition_gap_ms": max_gap_ms,
            "attribution": source["licence"], "approaches": approaches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--source-report", type=Path, required=True)
    parser.add_argument("--approach-report", type=Path, action="append", required=True)
    parser.add_argument("--max-gap-ms", type=int, default=2200)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.max_gap_ms <= 0:
        parser.error("Choose a positive transition gap limit.")
    source = json.loads(args.source_report.read_text())
    joins = [json.loads(path.read_text()) for path in args.approach_report]
    report = analyze(args.sample, source, joins, args.max_gap_ms)
    write_json(args.report, report)
    print(f"Measured {sum(len(row['intervals']) for row in report['approaches'])} bounded phase intervals.")


if __name__ == "__main__":
    main()
