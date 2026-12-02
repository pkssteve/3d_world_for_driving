"""Repair extreme cubic height excursions on SUMO junction links, preserving their endpoint heights."""

import argparse
import math
from pathlib import Path

from _opendrive_io import rewrite_opendrive
from _output import write_json


def quadratic_roots(a, b, c):
    if abs(a) < 1e-14:
        return (-c/b,) if abs(b) > 1e-14 else ()
    discriminant = b*b - 4*a*c
    if discriminant < 0:
        return ()
    numerator = math.sqrt(discriminant)
    return ((-b+numerator)/(2*a), (-b-numerator)/(2*a))


def profile_metrics(coefficients, span):
    a, b, c, d = coefficients

    def z(s):
        return ((d*s+c)*s+b)*s+a

    def grade(s):
        return (3*d*s+2*c)*s+b

    interior = [s for s in quadratic_roots(3*d, 2*c, b) if 0 < s < span]
    t = -c/(3*d) if abs(d) > 1e-14 else -1
    grade_candidates = [0, span] + ([t] if 0 < t < span else [])
    start, finish = a, z(span)
    heights = [start, finish, *(z(s) for s in interior)]
    excursions = max(max(heights)-max(start, finish), min(start, finish)-min(heights))
    return start, finish, max(abs(grade(s)) for s in grade_candidates), excursions


def repair_link(road, min_grade, min_excursion, changes):
    if road.get("junction") == "-1":
        return
    profiles = road.findall("elevationProfile/elevation")
    ends = [float(row.get("s")) for row in profiles[1:]] + [float(road.get("length"))]
    for row, end in zip(profiles, ends):
        offset = float(row.get("s"))
        span = end - offset
        if span <= 0:
            continue
        start_z, end_z, max_grade, excursion = profile_metrics(tuple(float(row.get(key)) for key in "abcd"), span)
        if max_grade <= min_grade or excursion <= min_excursion:
            continue
        gradient = (end_z - start_z) / span
        row.attrib.update(b=f"{gradient:.12g}", c="0", d="0")
        changes.append({"road_id": road.get("id"), "s_m": offset, "span_m": span,
                        "start_height_m": start_z, "end_height_m": end_z, "grade_before": max_grade,
                        "grade_after": abs(gradient), "excursion_before_m": excursion})


def repair(source, destination, min_grade, min_excursion):
    changes = []

    def edit(element):
        if element.tag == "road":
            repair_link(element, min_grade, min_excursion, changes)

    digest = rewrite_opendrive(source, destination, edit, "Elevation links repaired.")
    return {"source_sha256": digest, "minimum_grade": min_grade,
            "minimum_excursion_m": min_excursion, "repaired_profiles": len(changes), "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--min-grade", type=float, default=.65)
    parser.add_argument("--min-excursion-m", type=float, default=1.)
    args = parser.parse_args()
    if args.output.exists() or not all(math.isfinite(value) and value > 0
                                       for value in (args.min_grade, args.min_excursion_m)):
        parser.error("Choose a new output and positive repair thresholds.")
    result = repair(args.opendrive, args.output, args.min_grade, args.min_excursion_m)
    write_json(args.report, result)
    print(f"Repaired {result['repaired_profiles']} junction elevation profiles.")


if __name__ == "__main__":
    main()
