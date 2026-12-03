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
