"""Trim an existing single-lane connector that overshoots its mapped departure lane."""

import argparse
from hashlib import sha256
import importlib.util
from math import atan2, cos, degrees, hypot, isfinite, radians, sin
from pathlib import Path
import xml.etree.ElementTree as ET

import carla

from _output import write_json


spec = importlib.util.spec_from_file_location(
    "connector_grades", Path(__file__).with_name("smooth-mapo-route-connector-grades.py"))
grades = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grades)


def sample(network, road, lane, station):
    waypoint = network.get_waypoint_xodr(road, lane, station)
    if waypoint is None:
        raise ValueError(f"Source driving lane {road}/{lane} is missing at {station:.3f} m.")
    transform = waypoint.transform
    return transform.location.x, -transform.location.y, -radians(transform.rotation.yaw), transform.location.z


def dimensions(start, end):
    delta_x, delta_y = end[0] - start[0], end[1] - start[1]
    yaw = start[2]
    return {"gap_m": hypot(delta_x, delta_y), "along_m": delta_x*cos(yaw) + delta_y*sin(yaw),
            "lateral_m": -delta_x*sin(yaw) + delta_y*cos(yaw), "height_m":abs(end[3]-start[3]),
            "heading_difference_deg": abs((degrees(end[2]-yaw) + 180.) % 360. - 180.)}


def curve(reference, u, v, p):
    local_x, dx = grades.evaluate(u,p)
    local_y, dy = grades.evaluate(v,p)
    x,y,yaw = reference
    return (x+local_x*cos(yaw)-local_y*sin(yaw), y+local_x*sin(yaw)+local_y*cos(yaw), yaw+atan2(dy,dx))


def position(reference, u, v, half_width, p):
    x,y,yaw = curve(reference,u,v,p)
    return x+half_width*sin(yaw), y-half_width*cos(yaw)


def trim_parameter(reference, u, v, half_width, target):
    def distance(p):
        x,y = position(reference,u,v,half_width,p)
        return hypot(target[0]-x,target[1]-y)

    # Inspect the terminal span only. A looping connector must not be cut at an earlier encounter.
    low, high = .8, 1.
    for _ in range(36):
        left, right = (2*low+high)/3, (low+2*high)/3
        if distance(left) <= distance(right):
            high = right
        else:
            low = left
    return (low+high)/2


def set_grade(profile, original, target, length, span):
    first = length-span
    z, slope = grades.evaluate(original,first)
    replacement = grades.hermite(z,target[0],slope,target[1],span)
    displacement, peak_grade, peak_vertical_curvature = 0., 0., 0.
    for index in range(201):
        x = span*index/200.
        new_z, new_grade, bend = grades.values(replacement,x)
        displacement = max(displacement,abs(new_z-grades.evaluate(original,first+x)[0]))
        peak_grade = max(peak_grade,abs(new_grade))
        peak_vertical_curvature = max(peak_vertical_curvature,bend)
    if displacement > .16 or peak_grade > .20 or peak_vertical_curvature > .10:
        raise ValueError("The exit profile exceeds the displacement, grade or vertical curvature limits.")
    attributes = {k:f"{x:.12g}" for k,x in zip("abcd",replacement)}
    ET.SubElement(profile,"elevation",s=f"{first:.12g}",**attributes)
    return {"blend_length_m":span,"maximum_height_change_m":displacement,
            "maximum_grade_m_per_m":peak_grade,"maximum_vertical_curvature_inverse_m":peak_vertical_curvature}


def stage(payload, connector_id, departure_id, departure_lane, maximum_trim, vertical_blend):
    root = ET.fromstring(payload)
    roads = {int(road.get("id")):road for road in root.findall("road")}
    connector, departure = roads[connector_id],roads[departure_id]
    section = connector.findall("lanes/laneSection")
    lanes = section[0].findall("*/lane[@type='driving']") if len(section) == 1 else []
    geometries = connector.findall("planView/geometry")
    geometry = geometries[0] if len(geometries) == 1 else None
    poly = geometry.find("paramPoly3[@pRange='normalized']") if geometry is not None else None
    successor = connector.find("link/successor")
    if (len(lanes) != 1 or lanes[0].get("id") != "-1" or departure_lane >= 0 or poly is None
            or connector.get("junction") in {"-1",None} or connector.find("lanes/laneOffset") is not None
            or successor is None or successor.attrib != {"elementType":"road","elementId":str(departure_id),"contactPoint":"start"}):
        raise ValueError("Use a single normalized parametric connector with its already linked departure road and lane.")
    lane_link = lanes[0].find("link/successor")
    width = lanes[0].findall("width")
    if (lane_link is None or lane_link.get("id") != str(departure_lane) or len(width) != 1
            or any(float(width[0].get(key)) != 0. for key in ("sOffset","b","c","d"))
            or any(len(connector.findall(tag)) for tag in ("objects/*","signals/*","lateralProfile/*"))
            or any(float(row.get("sOffset")) != 0. for row in lanes[0] if "sOffset" in row.attrib)):
        raise ValueError("The connector must keep a constant width and have no station-dependent assets or lane records.")
    original_grade = grades.polynomial(connector)
    exit_profiles = departure.findall("elevationProfile/elevation")
    if original_grade is None or not exit_profiles or float(exit_profiles[0].get("s")) != 0.:
        raise ValueError("The source must have an initial connector profile and a departure grade starting at station zero.")
    length = float(connector.get("length"))
    source = carla.Map("SourceConnectorSeam",payload.decode())
    target = sample(source,departure_id,departure_lane,.001)
    before = dimensions(sample(source,connector_id,-1,length-.001),target)
    if (not -maximum_trim <= before["along_m"] < -.20 or abs(before["lateral_m"]) > .04
            or before["heading_difference_deg"] > .5 or before["height_m"] > .01):
        raise ValueError(f"Source seam lies outside the nearly collinear overlap envelope: {before}")

    reference = tuple(float(geometry.get(key)) for key in ("x","y","hdg"))
    u,v = (tuple(float(poly.get(k+axis)) for k in "abcd") for axis in "UV")
    p = trim_parameter(reference,u,v,float(width[0].get("a"))/2,target)
    coordinates = [curve(reference,u,v,p*i/300.)[:2] for i in range(301)]
    new_length = sum(hypot(x1-x0,y1-y0) for (x0,y0),(x1,y1) in zip(coordinates,coordinates[1:]))
    if not .20 <= length-new_length <= maximum_trim or not 1. <= vertical_blend < new_length:
        raise ValueError("The inferred trim or vertical blend lies outside the specified bounds.")
    connector.set("length",f"{new_length:.12g}")
    geometry.set("length",connector.get("length"))
    for axis,values in zip("UV",(u,v)):
        for exponent,key in enumerate("abcd"):
            poly.set(key+axis,f"{values[exponent]*p**exponent:.12g}")
    target_grade = tuple(float(exit_profiles[0].get(k)) for k in "ab")
    vertical = set_grade(connector.find("elevationProfile"),original_grade,target_grade,new_length,vertical_blend)

    derivative = ET.tostring(root,encoding="utf-8",xml_declaration=True)
    candidate = carla.Map("TrimmedConnectorSeam",derivative.decode())
    after = dimensions(sample(candidate,connector_id,-1,new_length-.001),target)
    if after["gap_m"] > .04 or after["heading_difference_deg"] > 4. or after["height_m"] > .005:
        raise ValueError(f"The native seam missed the isolation bounds: {after}")
    common = [dimensions(sample(source,connector_id,-1,new_length*i/120.),
                         sample(candidate,connector_id,-1,new_length*i/120.))["gap_m"] for i in range(1,120)]
    if max(common) > .015:
        raise ValueError("Truncation moved the common horizontal path by more than 15 mm.")
    return derivative,{"scope":"Trim one overlapping source connector. Road and lane connectivity is preserved.",
                       "source_fixture_sha256":sha256(payload).hexdigest(),
                       "candidate_fixture_sha256":sha256(derivative).hexdigest(),
                       "source_link":[[connector_id,-1],[departure_id,departure_lane]],
                       "old_length_m":length,"new_length_m":new_length,"trim_length_m":length-new_length,
                       "normalized_parameter_at_trim":p,"before":before,"after":after,
                       "maximum_native_common_centerline_difference_m":max(common),"vertical":vertical}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    for name in ("connector","departure","departure-lane"):
        parser.add_argument(f"--{name}",type=int,required=True)
    parser.add_argument("--maximum-trim-m",type=float,required=True)
    parser.add_argument("--vertical-blend-m",type=float,required=True)
    args = parser.parse_args()
    if any(not isfinite(x) or x <= 0 for x in (args.maximum_trim_m,args.vertical_blend_m)):
        parser.error("The maximum trim and blend must be positive finite distances.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use new paths for the derivative fixture and report.")
    derivative,report = stage(args.source.read_bytes(),args.connector,args.departure,args.departure_lane,
                              args.maximum_trim_m,args.vertical_blend_m)
    args.output.write_bytes(derivative)
    write_json(args.report,report)


if __name__ == "__main__":
    main()
