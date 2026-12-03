"""Stage a continuous vertical curve across one isolated Mapo connector entrance."""

import argparse
from hashlib import sha256
import importlib.util
from math import ceil, isfinite
from pathlib import Path
import xml.etree.ElementTree as ET

from _output import write_json


spec = importlib.util.spec_from_file_location(
    "connector_grades", Path(__file__).with_name("smooth-mapo-route-connector-grades.py"))
profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profiles)


def set_profile(road, sections):
    profile = road.find("elevationProfile")
    for segment in list(profile):
        profile.remove(segment)
    for start, values in sections:
        shape = {key:f"{value:.12g}" for key,value in zip("abcd",values)}
        ET.SubElement(profile,"elevation",{"s":f"{start:.12g}",**shape})


def stage(payload, approach_id, connector_id, distance, tolerance):
    document = ET.fromstring(payload)
    roads = {road.get("id"):road for road in document.findall("road")}
    approach = roads[approach_id]
    connector = roads[connector_id]
    predecessor = connector.find("link/predecessor")
    outgoing = [row for node in document.findall("junction") for row in node.findall("connection")
                if row.get("incomingRoad") == approach_id]
    if (predecessor is None or predecessor.get("elementType") != "road"
            or predecessor.get("elementId") != approach_id or predecessor.get("contactPoint") != "end"
            or not outgoing or {row.get("connectingRoad") for row in outgoing} != {connector_id}
            or any(row.get("contactPoint") != "start" for row in outgoing)):
        raise ValueError("A shared grade curve requires one source connector on an isolated approach.")
    length = float(approach.get("length"))
    connector_length = float(connector.get("length"))
    before, after = profiles.polynomial(approach), profiles.polynomial(connector)
    if before is None or after is None or not distance < min(length,connector_length):
        raise ValueError("Both source grades must have room for the selected curve and one known polynomial.")
    height_change = abs(profiles.evaluate(before,length)[0] - profiles.evaluate(after,0.)[0])
    if height_change > .01:
        raise ValueError("The source road must already meet the connector in elevation.")

    x0 = length-distance
    left, before_grade = profiles.evaluate(before,x0)
    right, after_grade = profiles.evaluate(after,distance)
    transition = profiles.hermite(left,right,before_grade,after_grade,2*distance)
    checkpoints = ceil(2*distance/.025)
    displacement = 0.
    curvature = 0.
    for i in range(checkpoints+1):
        station = 2*distance*i/checkpoints
        new_height, grade, bend = profiles.values(transition,station)
        source_height, _ = (profiles.evaluate(before,x0+station) if station <= distance
                            else profiles.evaluate(after,station-distance))
        if abs(grade) > .20:
            raise ValueError("This local comparison curve exceeds its grade envelope.")
        displacement = max(displacement,abs(new_height-source_height))
        curvature = max(curvature,bend)
    if displacement > tolerance:
        raise ValueError("The shared curve exceeds the chosen pointwise height allowance.")

    set_profile(approach,[(0.,before),(x0,transition)])
    set_profile(connector,[(0.,profiles.shifted(transition,distance)),(distance,profiles.shifted(after,distance))])
    derivative = ET.tostring(document,encoding="utf-8",xml_declaration=True)
    seam_height,seam_grade = profiles.evaluate(transition,distance)
    return derivative,{"scope":"Single isolated Mapo vertical curve with the horizontal path and external elevation endpoints preserved.",
         "source_fixture_sha256":sha256(payload).hexdigest(),"candidate_fixture_sha256":sha256(derivative).hexdigest(),
         "approach_road":int(approach_id),"connector_road":int(connector_id),"affected_distance_each_side_m":distance,
         "maximum_pointwise_height_difference_m":displacement,"maximum_curve_vertical_curvature_inverse_m":curvature,
         "source_approach_end_height_m":profiles.evaluate(before,length)[0],"candidate_seam_height_m":seam_height,
         "grade_at_blend_entry":before_grade,"grade_at_candidate_seam":seam_grade,"grade_at_blend_exit":after_grade}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--approach-road",required=True)
    parser.add_argument("--connector-road",required=True)
    parser.add_argument("--length-each-side-m",type=float,default=4.)
    parser.add_argument("--height-tolerance-m",type=float,default=.10)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args = parser.parse_args()
    if any(not isfinite(v) or v <= 0. for v in (args.length_each_side_m,args.height_tolerance_m)):
        parser.error("Choose positive curve length and height allowances.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use unused names for the isolated candidate and evidence.")
    model, report = stage(args.source.read_bytes(),args.approach_road,args.connector_road,
                          args.length_each_side_m,args.height_tolerance_m)
    args.output.write_bytes(model)
    write_json(args.report,report)


if __name__ == "__main__":
    main()
