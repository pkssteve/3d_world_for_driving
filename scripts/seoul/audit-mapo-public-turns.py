"""Join native Mapo turn lanes to explicit Seoul C-ITS ingress, egress and signal groups."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import atan2, ceil, degrees, hypot
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
from pyproj import Transformer
from shapely.geometry import LineString, Point

from _district_geo import PROJECTION
from _mapo_cits import read_rows
from _output import write_json


TURNS = {"maneuverLeftAllowed":"left","maneuverRightAllowed":"right"}
NEAR_M = 3.5
MATCH_M = 2.25
MAX_DEG = 38.
MARGIN_SCORE = .35


def public_rows(args, ordered_sites):
    transform = Transformer.from_crs(4326,PROJECTION,always_xy=True)
    selected = set(ordered_sites.values())
    centers = {row["ITST_ID"]:(row["ITST_NM"],transform.transform(float(row["MAP_CTPT_INT_LOT"]),float(row["MAP_CTPT_INT_LAT"])))
               for row in read_rows(args.crossroads,selected)}
    classes = {(row["ITST_ID"],row["LANE_ID"]):row["PERM_DRC_CD"] for row in read_rows(args.lane_map,selected)
               if row["LANE_TYPE_CD"] == "0"}
    first = {}
    for row in read_rows(args.nodes,selected):
        key = row["ITST_ID"],row["LANE_ID"]
        order = float(row["NODE_ORDR"])
        if key not in first or order < first[key][0]:
            first[key] = (order,float(row["OFST_XAXS_CRDNT"])/100.,float(row["OFST_YAXS_CRDNT"])/100.)
    permitted = defaultdict(list)
    for row in read_rows(args.signal_connections,selected):
        site,ingress,egress = (row[key] for key in ("ITST_ID","LANE_ID","LANE_CNNC_ID"))
        direction = TURNS.get(row["SIGNL_PERM_MUVR_NM"])
        a,b = (site,ingress),(site,egress)
        if (direction is None or classes.get(a) != "0" or classes.get(b) != "1"
                or a not in first or b not in first):
            continue
        _,ax,ay = first[a]
        _,bx,by = first[b]
        title,(cx,cy) = centers[site]
        permitted[site].append({"city_ingress_lane":ingress,"city_egress_lane":egress,"city_signal_group":row["SIGNLGROUP_CD"],
            "turn":direction,"bearing_enter_deg":degrees(atan2(-ay,-ax)),"bearing_exit_deg":degrees(atan2(by,bx)),
            "ingress_point":Point(cx+ax,cy+ay),"egress_point":Point(cx+bx,cy+by),"public_name":title})
    return permitted


def native_point(network, road, lane, station):
    wp = network.get_waypoint_xodr(road,lane,station)
    if wp is None or wp.lane_type != carla.LaneType.Driving:
        return None,None,None
    transform = wp.transform
    return wp,(transform.location.x,-transform.location.y),-transform.rotation.yaw


def sample(network, road, lane, begin, end):
    if begin >= end:
        return None
    steps = max(1,ceil((end-begin)/.65))
    points = [native_point(network,road,lane,begin+(end-begin)*i/steps)[1] for i in range(steps+1)]
    return LineString(points) if all(point is not None for point in points) else None


def heading_error(a,b):
    return abs((a-b+180.)%360.-180.)


def match_turn(turn, origin, connector, departure, yaw_in, yaw_out, observations, groups):
    matched = []
    for row in observations:
        if row["turn"] != turn:
            continue
        point_in,point_out = row["ingress_point"],row["egress_point"]
        origin_dist = origin.distance(point_in)
        target_dist = min(connector.distance(point_out),departure.distance(point_out))
        angle_in = heading_error(row["bearing_enter_deg"],yaw_in)
        angle_out = heading_error(row["bearing_exit_deg"],yaw_out)
        if max(origin_dist,target_dist) > NEAR_M or max(angle_in,angle_out) > MAX_DEG:
            continue
        matched.append({**{k:v for k,v in row.items() if not k.endswith("_point")},
            "endpoint_anchor_distances_m":[origin_dist,target_dist],"heading_errors_deg":[angle_in,angle_out],
            "score":origin_dist+target_dist+.02*(angle_in+angle_out),
            "active_group_authorized_same_lane":row["city_signal_group"] in groups})
    return sorted(matched,key=lambda row:row["score"])


def select_unique(trials):
    by_pair = defaultdict(list)
    for row in trials:
        best,*next_candidates = row["candidates"]
        if (max(best["endpoint_anchor_distances_m"]) <= MATCH_M
                and (not next_candidates or next_candidates[0]["score"]-best["score"] >= MARGIN_SCORE)):
            key = row["public_id"],best["city_ingress_lane"],best["city_egress_lane"]
            by_pair[key].append(row)
    accepted = []
    for choice in by_pair.values():
        ordered = sorted(choice,key=lambda row:row["candidates"][0]["score"])
        if len(ordered) == 1 or ordered[1]["candidates"][0]["score"]-ordered[0]["candidates"][0]["score"] >= MARGIN_SCORE:
            accepted.append(ordered[0])
    return accepted


def discover(payload, inventory, permitted):
    root = ET.fromstring(payload)
    network = carla.Map("MapoPublicTurnAudit",payload.decode())
    roads = {int(road.get("id")):road for road in root.findall("road")}
    lengths = {key:float(road.get("length")) for key,road in roads.items()}
    locations = {row["nearest_eligible_junction_id"]:row["intersection_id"] for row in inventory["public_intersections"]}
    groups = defaultdict(set)
    for lamp in inventory["source_signals"]:
        for first,last in lamp["lane_validity"]:
            for lane in range(min(first,last),max(first,last)+1):
                groups[lamp["road_id"],lane].add(lamp["published_signal_group"])
    trials = []
    model_counts,connected_counts = Counter(),Counter()
    for junction in root.findall("junction"):
        key = junction.get("id")
        site = locations.get(key)
        if site is None:
            continue
        for entry in junction.findall("connection"):
            a,c = (int(entry.get(name)) for name in ("incomingRoad","connectingRoad"))
            successor = roads[c].find("link/successor")
            if entry.get("contactPoint") != "start" or successor is None or successor.get("contactPoint") != "start":
                continue
            b = int(successor.get("elementId"))
            if b not in roads:
                continue
            for link in entry.findall("laneLink"):
                al,cl = (int(link.get(name)) for name in ("from","to"))
                out_lane = roads[c].find(f"lanes/laneSection/right/lane[@id='{cl}']/link/successor")
                if out_lane is None:
                    continue
                bl = int(out_lane.get("id"))
                if max(al,cl,bl) >= 0:
                    continue
                sw,sp,sy = native_point(network,a,al,lengths[a]-.001)
                tw,tp,ty = native_point(network,b,bl,.001)
                if sw is None or tw is None:
                    continue
                angle = (ty-sy+180.)%360.-180.
                if not 35. <= abs(angle) <= 145.:
                    continue
                direction = "left" if angle > 0. else "right"
                model_counts[direction] += 1
                cw,cp,_ = native_point(network,c,cl,.001)
                dw,dp,_ = native_point(network,c,cl,lengths[c]-.001)
                if cw is None or dw is None or (c,cl) not in {(w.road_id,w.lane_id) for w in sw.next(.15)} or (
                        b,bl) not in {(w.road_id,w.lane_id) for w in dw.next(.15)}:
                    continue
                seam = [hypot(sp[0]-cp[0],sp[1]-cp[1]),hypot(tp[0]-dp[0],tp[1]-dp[1])]
                if max(seam) > .20:
                    continue
                connected_counts[direction] += 1
                origin = sample(network,a,al,max(.001,lengths[a]-65.),lengths[a]-.001)
                transition = sample(network,c,cl,.001,lengths[c]-.001)
                departure = sample(network,b,bl,.001,min(lengths[b]-.001,55.))
                if any(segment is None for segment in (origin,transition,departure)):
                    continue
                matched = match_turn(direction,origin,transition,departure,sy,ty,permitted[site],groups[a,al])
                if matched:
                    trials.append({"public_id":site,"public_name":matched[0]["public_name"],"junction_id":key,
                        "turn":direction,"angle_deg":angle,"native_path":[[a,al],[c,cl],[b,bl]],
                        "native_gaps_m":seam,"candidates":matched})
    accepted = select_unique(trials)
    group_counts = Counter(row["turn"] for row in accepted if row["candidates"][0]["active_group_authorized_same_lane"])
    return {"scope":"Published turning movements matched against native model lane endpoints and signal validity.",
            "verified_city_sites":len(locations),"source_fixture_sha256":sha256(payload).hexdigest(),
            "native_turn_counts":dict(model_counts),"native_link_and_seam_pass_counts":dict(connected_counts),
            "city_public_counts":dict(Counter(row["turn"] for rows in permitted.values() for row in rows)),
            "max_source_anchor_distance_m":MATCH_M,"max_source_bearing_error_deg":MAX_DEG,
            "minimum_alternative_score_margin":MARGIN_SCORE,"native_turns_with_near_public_anchors":len(trials),
            "unambiguous_native_turns_by_direction":dict(Counter(row["turn"] for row in accepted)),
            "signal_group_matches_by_direction":dict(group_counts),"geometrically_qualified":accepted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture","inventory","crossroads","lane-map","signal-connections","nodes","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    payload = args.fixture.read_bytes()
    inventory = json.loads(args.inventory.read_text())
    if sha256(payload).hexdigest() != inventory["fixture_sha256"]:
        raise ValueError("Use the exact source fixture described by the signal inventory.")
    sites = {row["nearest_eligible_junction_id"]:row["intersection_id"] for row in inventory["public_intersections"]}
    report = discover(payload,inventory,public_rows(args,sites))
    write_json(args.report,report)


if __name__ == "__main__":
    main()
