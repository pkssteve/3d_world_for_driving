"""Stage the surveyed World Cup-ro through lane in a restricted Mangwon test map."""

import argparse
from hashlib import sha256
from math import cos, hypot, radians, sin
from pathlib import Path
import xml.etree.ElementTree as ET

import carla

from _output import write_json


APPROACH = 80177
FEEDER = 87529
CONNECTOR = 83344
DEPARTURE = 66308
INGRESS_SHIFT_M = .95
DEPARTURE_SHIFT_M = .75
DEPARTURE_HOLD_M = 36.
BEZIER_HANDLE_FRACTIONS = (.45, .55)


def lane_offset(road, pieces):
    lanes = road.find("lanes")
    if lanes.find("laneOffset") is not None or len(lanes.findall("laneSection")) != 1:
        raise ValueError("Each experimental road needs one original lane section and no lane offset.")
    for index,(s,a,c,d) in enumerate(pieces):
        lanes.insert(index,ET.Element("laneOffset",s=f"{s:.12g}",a=f"{a:.12g}",b="0",
                                      c=f"{c:.12g}",d=f"{d:.12g}"))


def smooth_step(station, start, finish, length):
    change = finish-start
    return station,start,3*change/length**2,-2*change/length**3


def flat(road):
    elevation = road.findall("elevationProfile/elevation")
    return bool(elevation) and all(float(row.get(key)) == 0. for row in elevation for key in "abcd")


def native_linked_lane(network, road, lane, station):
    waypoint = network.get_waypoint_xodr(road, lane, station)
    if waypoint is None:
        raise ValueError(f"The source lacks driving lane {road}/{lane} at {station:.3f} m.")
    transformation = waypoint.transform
    return (transformation.location.x,-transformation.location.y,-radians(transformation.rotation.yaw))


def fitted_connector(entrance, outlet):
    dx,dy = outlet[0]-entrance[0],outlet[1]-entrance[1]
    chord = hypot(dx,dy)
    heading = entrance[2]
    finish_delta = outlet[2]-heading
    finish = dx*cos(heading)+dy*sin(heading), -dx*sin(heading)+dy*cos(heading)
    first,last = [scale*chord for scale in BEZIER_HANDLE_FRACTIONS]
    control_1 = first,0.
    control_2 = finish[0]-last*cos(finish_delta),finish[1]-last*sin(finish_delta)
    uv = [(0., 3*p1, 3*(p2-2*p1), end-3*p2+3*p1) for end,p1,p2 in zip(finish,control_1,control_2)]
    attributes = {k+axis:f"{amount:.12g}" for axis,values in zip("UV",uv) for k,amount in zip("abcd",values)}
    points = [tuple(((d*t+c)*t+b)*t+a for a,b,c,d in uv) for t in (i/300 for i in range(301))]
    distance = sum(hypot(b[0]-a[0],b[1]-a[1]) for a,b in zip(points,points[1:]))
    return distance,attributes


def stage(payload):
    root = ET.fromstring(payload)
    roads = {int(road.get("id")):road for road in root.findall("road")}
    feeder,approach,connector,departure = (roads[key] for key in (FEEDER,APPROACH,CONNECTOR,DEPARTURE))
    original_links = [(road.get("id"), ET.tostring(road.find("link"))) for road in (feeder,approach,connector,departure)]
    junction = root.find("junction[@id='518']")
    through = junction.findall(f"connection[@incomingRoad='{APPROACH}']")
    outgoing = [road for road in root.findall("road[@junction='518']")
                if (link := road.find("link/successor")) is not None and link.get("elementId") == str(DEPARTURE)]
    if ([item.get("connectingRoad") for item in through] != [str(CONNECTOR)]
            or [item.get("id") for item in outgoing] != [str(CONNECTOR)]
            or [row.attrib for row in through[0].findall("laneLink")] != [{"from":"-3","to":"-1"}]):
        raise ValueError("The isolated junction must retain only the measured through movement for the edited approach and exit.")
    for link_name, other, end in (("predecessor",APPROACH,"end"),("successor",DEPARTURE,"start")):
        link = connector.find(f"link/{link_name}")
        if link is None or link.get("elementId") != str(other) or link.get("contactPoint") != end:
            raise ValueError("The fixture must retain the source through road links and contact sides.")
    lanes = connector.findall("lanes/laneSection/right/lane")
    geometry = connector.findall("planView/geometry")
    successor_lane = lanes[0].find("link/successor") if len(lanes) == 1 else None
    if (not all(flat(road) for road in (feeder,approach,connector,departure)) or len(lanes) != 1
            or lanes[0].get("id") != "-1" or successor_lane is None or successor_lane.get("id") != "-2"
            or [row.attrib for row in lanes[0].findall("width")] != [{"sOffset":"0","a":"3.20","b":"0.00","c":"0.00","d":"0.00"}]
            or len(geometry) != 1 or any(len(connector.findall(tag)) for tag in ("signals/*","objects/*","lateralProfile/*"))):
        raise ValueError("The local source requires one flat 3.2 m connector lane with unchanged links and no objects.")
    feeder_length,approach_length,exit_length = [float(road.get("length")) for road in (feeder,approach,departure)]
    previous_connector_length = float(connector.get("length"))
    if not 8. < feeder_length < 30. or not 10. < exit_length-DEPARTURE_HOLD_M < 30.:
        raise ValueError("The supplied fixture must provide the measured distance for blending both offsets.")

    lane_offset(feeder,[smooth_step(0.,0.,INGRESS_SHIFT_M,feeder_length)])
    lane_offset(approach,[(0.,INGRESS_SHIFT_M,0.,0.)])
    lane_offset(departure,[(0.,DEPARTURE_SHIFT_M,0.,0.),
                           smooth_step(DEPARTURE_HOLD_M,DEPARTURE_SHIFT_M,0.,exit_length-DEPARTURE_HOLD_M)])
    shifted = carla.Map("MangwonSurveyApproaches",ET.tostring(root,encoding="unicode"))
    entrance = native_linked_lane(shifted,APPROACH,-3,approach_length-.001)
    outlet = native_linked_lane(shifted,DEPARTURE,-2,.001)
    connector_length,coefficients = fitted_connector(entrance,outlet)
    connector.set("length",f"{connector_length:.12g}")
    plan = connector.find("planView")
    plan.remove(geometry[0])
    segment = ET.SubElement(plan,"geometry",s="0",x=f"{entrance[0]:.12g}",y=f"{entrance[1]:.12g}",
                            hdg=f"{entrance[2]:.12g}",length=connector.get("length"))
    ET.SubElement(segment,"paramPoly3",pRange="normalized",**coefficients)
    # Set the geometric curve on the lane centerline while keeping its original 3.2 m width.
    lane_offset(connector,[(0.,1.6,0.,0.)])
    if original_links != [(road.get("id"), ET.tostring(road.find("link"))) for road in (feeder,approach,connector,departure)]:
        raise ValueError("Every retained road link must match the original fixture.")
    candidate = ET.tostring(root,encoding="utf-8",xml_declaration=True)
    return candidate,{"scope":"Restricted source through movement. Other branches at original junction 518 require a separate survey.",
                      "source_fixture_sha256":sha256(payload).hexdigest(),
                      "candidate_fixture_sha256":sha256(candidate).hexdigest(),
                      "connector":CONNECTOR,"old_connector_length_m":previous_connector_length,
                      "new_connector_length_m":connector_length,
                      "affected_roads":[FEEDER,APPROACH,CONNECTOR,DEPARTURE],
                      "survey_approach_shift_left_m":INGRESS_SHIFT_M,
                      "survey_departure_shift_left_m":DEPARTURE_SHIFT_M,
                      "constant_departure_offset_length_m":DEPARTURE_HOLD_M,
                      "road_links_preserved":True, "source_through_lane_itinerary":[[APPROACH,-3],[CONNECTOR,-1],[DEPARTURE,-2]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use unused paths for the local fixture and evidence.")
    candidate,report = stage(args.source.read_bytes())
    args.output.write_bytes(candidate)
    write_json(args.report,report)


if __name__ == "__main__":
    main()
