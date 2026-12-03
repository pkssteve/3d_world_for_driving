"""Join exact-time observations from two Seoul SPaT archive products of one day."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import gzip
import io
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from _mapo_spat import KST, MAX_CLOCK_DIFFERENCE_MS, STATES, open_sample, route_fields, sample_digest
from _output import write_json


ENTRIES = {"signalPhaseTimeFusion.csv", "signalPhase.csv"}


def read_approach(path, site, field, expected_count):
    observations, devices = {}, set()
    clock_gaps = row_count = 0
    with open_sample(path) as stream:
        for row in csv.DictReader(stream):
            if row["ITST_ID"] != site:
                continue
            row_count += 1
            timestamp = int(row["TRSM_UTC_TIME"])
            registration = row["REG_DT"]
            local_ms = datetime.fromisoformat(registration).replace(tzinfo=KST).timestamp() * 1000
            valid_clock = abs(timestamp - local_ms) <= MAX_CLOCK_DIFFERENCE_MS
            phase = row[field].casefold()
            state = phase if valid_clock and phase in STATES else ""
            clock_gaps += not valid_clock
            if timestamp in observations and observations[timestamp][0] != state:
                raise ValueError(f"Inconsistent duplicate {site}/{timestamp} within {path.name}.")
            observations[timestamp] = (state, registration)
            devices.add(row["EQMN_ID"])
    if row_count != expected_count or len(devices) != 1:
        raise ValueError(f"Row counts or reporting device for {site} differ from the verified archive.")
    return observations, next(iter(devices)), clock_gaps


def combine(left, right, stats):
    for timestamp in sorted(left.keys() | right.keys()):
        prior = left.get(timestamp)
        alternate = right.get(timestamp)
        if prior is None:
            state, registration = alternate
            stats["right_only_times"] += 1
        elif alternate is None:
            state, registration = prior
            stats["left_only_times"] += 1
        else:
            stats["shared_times"] += 1
            state, registration = prior if prior[0] else alternate
            if prior[0] and alternate[0]:
                stats["two_supported_states"] += 1
                if prior[0] != alternate[0]:
                    state = ""
                    stats["conflicting_states"] += 1
            elif prior[0]:
                stats["supported_only_by_left"] += 1
            elif alternate[0]:
                stats["supported_only_by_right"] += 1
        yield timestamp, state, registration


def merge(paths, sources, fields, target):
    sizes = [source["selected_windows_utc_ms"] for source in sources]
    if len(sources) != 2 or {row["csv_entry"] for row in sources} != ENTRIES or sizes[0] != sizes[1]:
        raise ValueError("Combine the verified signal-only and combined products for the same window.")
    digests = [sample_digest(path) for path in paths]
    if any(source.get("sample_sha256", digest) != digest for source, digest in zip(sources, digests, strict=True)):
        raise ValueError("Both samples must match their source manifest digests.")
    output_counts, approach_details = {}, {}
    with NamedTemporaryFile("wb", dir=target.parent) as sample:
        with gzip.GzipFile(filename="", fileobj=sample, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as output:
                phase_columns = sorted(set(fields.values()))
                writer = csv.DictWriter(output, fieldnames=["TRSM_UTC_TIME", "ITST_ID", "EQMN_ID", *phase_columns, "REG_DT"],
                                        lineterminator="\n")
                writer.writeheader()
                for site, field in fields.items():
                    (left, device, left_gaps), (right, alternate, right_gaps) = (
                        read_approach(path, site, field, source["sample_rows_per_junction"].get(site, 0))
                        for path, source in zip(paths, sources, strict=True))
                    if device != alternate:
                        raise ValueError(f"The archives disagree on the reporting device for {site}.")
                    observed = Counter({key: 0 for key in ("shared_times", "two_supported_states", "conflicting_states",
                                                           "left_only_times", "right_only_times", "supported_only_by_left",
                                                           "supported_only_by_right")})
                    count = 0
                    for timestamp, state, registration in combine(left, right, observed):
                        writer.writerow({"TRSM_UTC_TIME": timestamp, "ITST_ID": site, "EQMN_ID": device,
                                         field: state, "REG_DT": registration})
                        count += 1
                    output_counts[site] = count
                    approach_details[site] = {"device": device, "clock_exclusions_by_input": [left_gaps, right_gaps], **observed}
        sample.flush()
        os.link(sample.name, target)
    return {"scope": "Exact transmission-time union of the two verified official archive products. Invalid or conflicting readings do not supply a phase.",
            "source_archives": [{**source, "sample_sha256": digest} for source, digest in zip(sources, digests, strict=True)],
            "selected_windows_utc_ms": sizes[0], "maximum_registration_and_transmission_difference_ms": MAX_CLOCK_DIFFERENCE_MS,
            "sample_rows_per_junction": output_counts, "sample_sha256": sample_digest(target), "approaches": approach_details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-sample", nargs=2, action="append", required=True, type=Path, metavar=("SAMPLE", "SOURCE_REPORT"))
    parser.add_argument("--direction-audit", type=Path, required=True)
    parser.add_argument("--route", type=Path, help="Choose the desired approaches from an official signal-code audit.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if len(args.archive_sample) != 2 or args.output.suffix != ".gz":
        parser.error("Provide two source pairs and a .csv.gz output.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose new union output paths.")
    paths, reports = zip(*args.archive_sample)
    sources = [json.loads(report.read_text()) for report in reports]
    direction = json.loads(args.direction_audit.read_text())
    if args.route is None:
        fields = direction.get("selected_fields")
        if not fields:
            parser.error("Provide --route for an official signal-code audit.")
    else:
        route = json.loads(args.route.read_text())
        fields = route_fields(direction, route["stops"])
    result = merge(paths, sources, fields, args.output)
    write_json(args.report, result)
    print(f"Merged {sum(result['sample_rows_per_junction'].values()):,} unique junction-time readings.")


if __name__ == "__main__":
    main()
