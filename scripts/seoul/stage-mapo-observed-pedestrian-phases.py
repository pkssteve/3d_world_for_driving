"""Stage a bounded set of paired Seoul pedestrian and vehicle phase observations."""

import argparse
import csv
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from _mapo_spat import KST, MAX_CLOCK_DIFFERENCE_MS, open_sample, sample_digest
from _output import write_json


DIRECTIONS = ("NT", "ET", "ST", "WT", "NE", "SE", "SW", "NW")
MAX_SOURCE_GAP_MS = 2200
STEP_MS = 50
PROTECTED = "protected-movement-allowed"
PERMISSIVE = "permissive-movement-allowed"
RED = "stop-and-remain"


def utc_ms(timestamp):
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return round(parsed.timestamp() * 1000)


def local(timestamp):
    return datetime.fromtimestamp(timestamp / 1000, KST).isoformat(timespec="milliseconds")


def sample_window(sample_path, site, direction, start, finish):
    fields = [f"{direction}_{kind}_STAT_NM" for kind in ("PDSG", "LTSG", "STSG")]
    usable = {}
    raw = rejected = 0
    with open_sample(sample_path) as stream:
        for row in csv.DictReader(stream):
            timestamp = int(row["TRSM_UTC_TIME"])
            if row["ITST_ID"] != site or not start <= timestamp <= finish:
                continue
            raw += 1
            if abs(timestamp - utc_ms(row["REG_DT"])) > MAX_CLOCK_DIFFERENCE_MS:
                rejected += 1
                continue
            states = tuple(row[field].strip().lower() for field in fields)
            if any(state in ("", "null", "dark", "unavailable") for state in states):
                raise ValueError(f"A requested direction lacks an observed state at {local(timestamp)}.")
            if timestamp in usable and usable[timestamp] != states:
                raise ValueError(f"Conflicting official states at {local(timestamp)}.")
            usable[timestamp] = states
    observations = sorted(usable.items())
    if len(observations) < 2 or observations[0][0] != start or observations[-1][0] != finish:
        raise ValueError("The selected first and last timestamps must both be observed.")
    maximum_gap = max(b[0] - a[0] for a,b in zip(observations, observations[1:]))
    if maximum_gap > MAX_SOURCE_GAP_MS:
        raise ValueError("The archived observations have a gap inside the selected interval.")
    return fields, observations, raw, rejected, maximum_gap


def phase_changes(observations, origin):
    events = []
    previous = None
    for timestamp, states in observations:
        if previous != states:
            offset = timestamp - origin
            tick = (offset + STEP_MS - 1) // STEP_MS
            events.append({"source_utc_ms":timestamp, "source_kst":local(timestamp), "source_elapsed_ms":offset,
                           "first_simulator_tick_at_or_after_sample":tick,
                           "observed_states":dict(zip(("pedestrian", "vehicle_left", "vehicle_straight"), states))})
            previous = states
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "source-report", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--junction", required=True)
    parser.add_argument("--direction", required=True, choices=DIRECTIONS)
    parser.add_argument("--start-kst", required=True)
    parser.add_argument("--end-kst", required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("Choose a new staged phase plan path.")
    source = json.loads(args.source_report.read_text())
    if not source.get("csv_crc32") or source.get("sample_sha256") != sample_digest(args.sample):
        raise ValueError("Use the exact CRC-audited official sample named by its source report.")
    start, finish = utc_ms(args.start_kst), utc_ms(args.end_kst)
    fields, observations, raw, rejected, gap = sample_window(args.sample, args.junction, args.direction, start, finish)
    transitions = phase_changes(observations, start)
    counts = [Counter(state[i] for _,state in observations) for i in range(3)]
    overlaps = sum(pedestrian in (PROTECTED, PERMISSIVE) and left in (PROTECTED, PERMISSIVE)
                   for _, (pedestrian, left, _) in observations)
    write_json(args.output, {"scope":"Observed paired signal-phase changes. The plan does not move CARLA actors.",
                            "source_report_sha256":sha256(args.source_report.read_bytes()).hexdigest(),
                            "source_archive_sha256":source["archive_sha256"], "archive_csv_crc32":source["csv_crc32"],
                            "sample_sha256":source["sample_sha256"],"junction":args.junction,"fields":fields,
                            "start_kst":local(start),"end_kst":local(finish),"duration_s":(finish-start)/1000,
                            "fixed_step_ms":STEP_MS,"end_tick":(finish-start+STEP_MS-1)//STEP_MS,
                            "max_source_gap_ms":gap,"clock_difference_threshold_ms":MAX_CLOCK_DIFFERENCE_MS,
                            "raw_rows":raw,"valid_observed_timestamps":len(observations),"clock_rejected_rows":rejected,
                            "coincident_observations_with_pedestrian_and_left_movement":overlaps,
                            "state_counts":dict(zip(("pedestrian", "vehicle_left", "vehicle_straight"),counts)),
                            "events":transitions})


if __name__ == "__main__":
    main()
