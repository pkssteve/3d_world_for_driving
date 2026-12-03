"""Stage the two Seoul MAP straight-lane pairs at World Cup Park 9 in isolation."""

import argparse
from hashlib import sha256
import importlib.util
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
from pyproj import Transformer
from shapely.geometry import Point

from _district_geo import PROJECTION
from _mapo_cits import approach_centerline, read_rows
from _output import write_json


spec = importlib.util.spec_from_file_location("two_cits_lanes",Path(__file__).with_name("stage-mapo-cits-two-lane-link.py"))
lanes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lanes)


PUBLIC_SITE = "3083"
PUBLIC_GROUP = "60"
APPROACH,CONNECTOR,DEPARTURE = 76778,108618,73494
PAIRS = ((62,25,-1,-2),(61,26,-2,-3))


def read_anchors(args):
    wanted = {PUBLIC_SITE}
    public, = read_rows(args.crossroads,wanted)
    transform = Transformer.from_crs(4326,PROJECTION,always_xy=True)
    x,y = transform.transform(float(public["MAP_CTPT_INT_LOT"]),float(public["MAP_CTPT_INT_LAT"]))
    links = {(int(float(row["LANE_ID"])),int(float(row["LANE_CNNC_ID"])))
             for row in read_rows(args.signal_connections,wanted) if row["SIGNLGROUP_CD"] == PUBLIC_GROUP
             and row["SIGNL_PERM_MUVR_NM"] == "maneuverStraightAllowed"}
    if links != {(a,b) for a,b,_,_ in PAIRS}:
        raise ValueError("The provided MAP snapshot must explicitly document the two expected straight connections.")
    status = {int(float(row["LANE_ID"])):row for row in read_rows(args.lane_map,wanted)}
    if any(status[a]["PERM_DRC_CD"] != "0" or status[b]["PERM_DRC_CD"] != "1" for a,b in links):
        raise ValueError("The two official paths must run from ingress to egress.")
    first = {}
    for row in read_rows(args.nodes,wanted):
        key = int(float(row["LANE_ID"]))
        node = float(row["NODE_ORDR"])
        if key in {25,26,61,62} and (key not in first or node < first[key][0]):
            first[key] = (node,Point(x+float(row["OFST_XAXS_CRDNT"])/100.,y+float(row["OFST_YAXS_CRDNT"])/100.))
    if first.keys() != {25,26,61,62}:
        raise ValueError("The public dataset must provide the four lane anchors.")
    return {key:point for key,(_,point) in first.items()}


def stage(payload, anchors):
    root = ET.fromstring(payload)
    original = carla.Map("MapoWorldCup9SourceLanes",payload.decode())
    roads = [root.find(f"road[@id='{key}']") for key in (APPROACH,CONNECTOR,DEPARTURE)]
    incoming,connector,departure = roads
    approach_length,crossing_length,_ = [float(road.get("length")) for road in roads]
    begin = approach_length-48.
    old_paths = {key:approach_centerline(original,key,-1,length) for key,length in
                 ((APPROACH,approach_length),(CONNECTOR,crossing_length))}
    signed = {key:lanes.signed_position(old_paths[APPROACH if key > 50 else CONNECTOR],point) for key,point in anchors.items()}
    spacing = signed[61][1]-signed[62][1]
    crossing_spacing = signed[26][1]-signed[25][1]
    additional_width = 2.*spacing-3.2
    if (not 2.8 <= additional_width <= 3.7 or not 2.4 <= crossing_spacing <= 3.5
            or any(not begin < signed[key][0] < approach_length for key in (61,62))
            or any(not 0. < signed[key][0] < crossing_length for key in (25,26))):
        raise ValueError("Source anchors must support two separated lane centers in the retained approach and connector.")

    junction = root.find("junction[@id='2597']")
    through, = junction.findall(f"connection[@connectingRoad='{CONNECTOR}']")
    lamp, = incoming.findall("signals/signal")
    if (lamp.get("id") != "cits_3083_60_76778" or through.get("incomingRoad") != str(APPROACH)
            or [row.attrib for row in through.findall("laneLink")] != [{"from":"-1","to":"-1"}]
            or connector.find("lanes/laneSection/right/lane[@id='-1']/link/successor").get("id") != "-2"
            or departure.find("lanes/laneSection/right/lane[@id='-3'][@type='driving']") is None):
        raise ValueError("Use the same original signal approach and departure lanes as the verified local through fixture.")
    lanes.crop_line(incoming,begin,approach_length)
    lanes.widen(incoming,(0.,0.),(additional_width,additional_width))
    new_lanes = lanes.widen(connector,(0.,0.),(additional_width,3.2))
    new_lanes.find("lane[@id='-2']/link/successor").set("id","-3")
    ET.SubElement(through,"laneLink",{"from":"-2","to":"-2"})
    for connection in junction.findall("connection"):
        if connection is not through:
            junction.remove(connection)
    controller = root.find("controller[@id='seoul_cits_3083']")
    for control in controller.findall("control"):
        if control.get("signalId") != lamp.get("id"):
            controller.remove(control)
    lamp.set("s","47.999")
    lamp.find("validity").attrib.update(fromLane="-2",toLane="-1")
    fixture = ET.Element("OpenDRIVE")
    fixture.extend([root.find("header"),*roads,controller,junction])
    candidate = ET.tostring(fixture,encoding="utf-8",xml_declaration=True)
    after = carla.Map("MapoWorldCup9TwoStraightLanes",candidate.decode())
    checks = []
    for first,last,in_lane,out_lane in PAIRS:
        path = [[APPROACH,in_lane],[CONNECTOR,in_lane],[DEPARTURE,out_lane]]
        route = {"start":{"road_id":APPROACH,"lane_id":in_lane,"s_m":13.},
                 "goal":{"road_id":DEPARTURE,"lane_id":out_lane,"s_m":22.},"planner_road_lanes":path}
        _,_,native_links = lanes.linked_lane_plan(after,route)
        ax1,ax2 = (approach_centerline(after,key,in_lane,length) for key,length in ((APPROACH,48.),(CONNECTOR,crossing_length)))
        errors = [ax1.distance(anchors[first]),ax2.distance(anchors[last])]
        if max(errors) > .90:
            raise ValueError("The local geometry exceeds the chosen distance to the documented anchor pair.")
        checks.append({"public_ingress_and_egress_lane":[first,last],"route":route,"native_links":native_links,
                       "anchor_errors_before_m":[old_paths[APPROACH].distance(anchors[first]),old_paths[CONNECTOR].distance(anchors[last])],
                       "anchor_errors_after_m":errors})
    return candidate,{"scope":"An isolated two-lane geometry derivative from two published MAP links. A marking survey remains necessary.",
                      "source_fixture_sha256":sha256(payload).hexdigest(),"fixture_sha256":sha256(candidate).hexdigest(),
                      "public_site_and_group":[PUBLIC_SITE,PUBLIC_GROUP],"public_approach_lateral_spacing_m":spacing,
                      "public_egress_lateral_spacing_on_connector_m":crossing_spacing,
                      "modeled_outer_ingress_width_m":additional_width,"checks":checks,
                      "junction_id":"2597","source_signals":[{"id":lamp.get("id"),"road_id":APPROACH,
                      "s_m":47.999,"lane_validity":[[-2,-1]]}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture","crossroads","lane-map","signal-connections","nodes","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use new paths for this isolated derivative and its report.")
    candidate,report = stage(args.fixture.read_bytes(),read_anchors(args))
    args.output.write_bytes(candidate)
    write_json(args.report,report)


if __name__ == "__main__":
    main()
