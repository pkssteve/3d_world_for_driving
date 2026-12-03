"""Shared Seoul SPaT sample format and traffic-light state mappings."""

from datetime import timedelta, timezone
import gzip
from hashlib import sha256


KST = timezone(timedelta(hours=9))
MAX_CLOCK_DIFFERENCE_MS = 1000
STATES = {"stop-and-remain": "Red", "protected-clearance": "Yellow",
          "protected-movement-allowed": "Green"}


def open_sample(path):
    if path.suffix == ".gz":
        return gzip.open(path, mode="rt", encoding="utf-8-sig", newline="")
    return path.open(encoding="utf-8-sig", newline="")


def sample_digest(path):
    checksum = sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            checksum.update(chunk)
    return checksum.hexdigest()


def route_fields(audit, stops):
    if "selected_fields" in audit:
        return {stop["public_id"]: audit["selected_fields"][stop["public_id"]] for stop in stops}
    by_signal = {row["model_signal_id"]: row for row in audit["signals"]}
    fields = {}
    for stop in stops:
        match = by_signal[stop["source_signal_id"]]
        if match["public_id"] != stop["public_id"] or match["model_road_id"] != stop["road_id"]:
            raise ValueError("The official direction and route stop must identify the same public approach.")
        fields[match["public_id"]] = match["straight_status_field"]
    return fields
