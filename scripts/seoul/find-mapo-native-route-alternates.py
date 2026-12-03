"""Find and verify unbroken alternatives for source routes with discontinuous lane joins."""

import argparse
from collections import defaultdict
import gzip
from hashlib import sha256
from heapq import heappop, heappush
import importlib.util
from itertools import count
import json
from math import isfinite
from pathlib import Path
import sys

from _output import write_json


def sibling(module, filename):
    spec = importlib.util.spec_from_file_location(module, Path(__file__).with_name(filename))
    imported = importlib.util.module_from_spec(spec)
    sys.modules[module] = imported
    spec.loader.exec_module(imported)
    return imported


city = sibling("city_network", "audit-mapo-seoul-cits.py")
native = sibling("native_continuity", "audit-mapo-native-lane-routes.py")
envelope = sibling("route_envelope", "extract-mapo-route-envelope.py")


def read_json(path):
    return json.loads(path.read_text())


def allowed_public_movements(inventory, audited, catalog):
    if (inventory["fixture_sha256"] != catalog["overlay_fixture_sha256"]
            or audited["fixture_sha256"] != inventory["source_sha256"]):
        raise ValueError("Use the source approach audit and signal inventory for the route catalog.")
    lamps = {row["id"]: row for row in inventory["source_signals"]}
    lanes = defaultdict(set)
    for row in inventory["junctions"]:
        for identity in row["signal_ids"]:
            lamp = lamps[identity]
            lanes[row["junction_id"]].update((lamp["road_id"], lane, lamp["published_signal_group"])
                for first, last in lamp["lane_validity"] for lane in range(min(first,last),max(first,last)+1) if lane)
    allowed = {}
    for movement in audited["approaches"]:
        junction = movement["junction_id"]
        group = movement["qualified_group_code"]
        path = tuple(map(tuple,movement["path"]))
        if (*path[0],group) in lanes[junction]:
            allowed[junction,path] = (movement["public_id"],group)
    return allowed


def graph(source, allowed):
    open_source = gzip.open if source.suffix == ".gz" else open
    with open_source(source,"rb") as stream:
        roads, junctions, _, _ = city.read_network(stream)
    outgoing = defaultdict(list)
    starts = defaultdict(list)
    for junction, (_, links) in junctions.items():
        for incoming, connector, entry, lane_links in links:
            for first, last in lane_links:
                _, movement = city.lane_link(roads,junction,incoming,connector,entry,first,last)
                if movement is None:
                    continue
                pieces = tuple((int(movement[index]),movement[index+1]) for index in (0,2,4))
                distance = roads[movement[2]].length + roads[movement[4]].length
                group = allowed.get((junction,pieces))
                step = junction,pieces,distance,group
                outgoing[pieces[0]].append(step)
                if group:
                    starts[group].append(step)
    return outgoing, starts


def find_route(outgoing, starts, required, limit, bad_joins):
    queue, shortest = [], {}
    order = count()

    def enqueue(distance, index, chain, step):
        _, pieces, weight, group = step
        if group is not None and group != required[index]:
            return
        after = distance + weight
        key = pieces[-1], index + (group is not None)
        if (after <= limit and after < shortest.get(key,float("inf"))
                and all(edge not in bad_joins for edge in zip(pieces,pieces[1:]))):
            shortest[key] = after
            heappush(queue,(after,next(order),key,chain+(step,)))

    for step in starts[required[0]]:
        enqueue(0.,0,(),step)
    while queue:
        distance, _, key, chain = heappop(queue)
        node, index = key
        if distance != shortest[key]:
            continue
        if index == len(required):
            return distance,chain
        for step in outgoing[node]:
            enqueue(distance,index,chain,step)
    return None


def source_groups(row, moves):
    path = [tuple(piece) for piece in row["road_lane_path"]]
    matched = [moves[key] for index, junction in enumerate(row["connected_junction_ids"])
               if (key := (junction,tuple(path[2*index:2*index+3]))) in moves]
    if [site for site, _ in matched] != row["candidate_cits_ids"]:
        raise ValueError("The original route must map to its published source signal movements.")
    return matched


def run(args):
    catalog, prior, inventory, approaches = (read_json(path) for path in
        (args.catalog, args.failed_audit, args.inventory, args.approach_audit))
    if sha256(args.catalog.read_bytes()).hexdigest() != prior["route_catalog_sha256"]:
        raise ValueError("Use the exact original route catalog from the native audit.")
    allowed = allowed_public_movements(inventory, approaches, catalog)
    outgoing, starts = graph(args.opendrive, allowed)
    suspect = {(row["origin"],row["destination"]) for row in prior["rejected_routes"]}
    originals = {(row["origin_junction_id"],row["destination_junction_id"]):row
                 for row in catalog["lane_connected_routes"]}
    required = {key:source_groups(originals[key],allowed) for key in suspect}
    blocked = {(tuple(row["source"]),tuple(row["target"])) for row in prior["rejected_transitions"]}
    limit = catalog["route_limit_m"] if args.maximum_route_length_m is None else args.maximum_route_length_m
    checked_groups, recovered, rounds = {}, [], []
    for _ in range(args.maximum_rounds):
        candidates = []
        for key, groups in sorted(required.items()):
            found = find_route(outgoing, starts, groups, limit, blocked)
            if not found:
                checked_groups[key] = "source_graph_has_no_alternative"
                continue
            distance, chain = found
            pieces = [chain[0][1][0], *(piece for step in chain for piece in step[1][1:])]
            candidates.append({**originals[key], "original_catalog_m":
                originals[key]["distance_m_after_origin_approach_through_full_terminal_road"],
                "distance_m_after_origin_approach_through_full_terminal_road":distance,
                "connected_junction_ids":[step[0] for step in chain], "road_lane_path":pieces,
                "source_cits_site_and_group":groups})
        if not candidates:
            break
        probe = {**catalog, "route_limit_m":limit, "lane_connected_routes":candidates}
        data, fixture = envelope.route_envelope(args.opendrive, probe)
        report = native.audit(data,probe,prior["max_allowed_join_gap_m"])
        failures = {(row["origin"],row["destination"]) for row in report["rejected_routes"]}
        for row in candidates:
            key = row["origin_junction_id"],row["destination_junction_id"]
            if key not in failures:
                recovered.append({**row,"verification_fixture_sha256":fixture["fixture_sha256"]})
                del required[key]
            else:
                checked_groups[key] = "native_join_failed"
        newly_blocked = {(tuple(row["source"]),tuple(row["target"])) for row in report["rejected_transitions"]} - blocked
        rounds.append({"verified_candidate_routes":len(candidates),"passed_routes":report["native_routes_passed"],
                       "new_unusable_joins":report["rejected_transitions"],"fixture":fixture})
        blocked.update(newly_blocked)
        if not newly_blocked:
            break
    return {"scope":"Native-verified alternative source routes with original municipal signal groups in the same order.",
            "source_district_sha256":sha256(args.opendrive.read_bytes()).hexdigest(),
            "route_catalog_sha256":prior["route_catalog_sha256"],"initial_native_route_count":prior["native_routes_passed"],
            "search_distance_limit_m":limit,
            "source_road_lane_entries":len(outgoing),"checked_origin_destination_pairs":len(suspect),"rounds":rounds,
            "recovered_alternatives":recovered,"available_pairs":prior["native_routes_passed"]+len(recovered),
            "remaining":[{"origin_junction_id":key[0],"destination_junction_id":key[1],"source_cits_site_and_group":groups,
                          "result":checked_groups.get(key,"round_budget")} for key,groups in sorted(required.items())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opendrive","catalog","failed-audit","inventory","approach-audit","output"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    parser.add_argument("--maximum-rounds",type=int,default=3)
    parser.add_argument("--maximum-route-length-m",type=float,
                        help="Test a separate route-length ceiling. The original catalog limit is the default.")
    args = parser.parse_args()
    if args.maximum_rounds <= 0:
        parser.error("Choose at least one native route verification round.")
    if args.maximum_route_length_m is not None and (not isfinite(args.maximum_route_length_m)
            or args.maximum_route_length_m <= 0.):
        parser.error("Choose a positive maximum route length.")
    report = run(args)
    write_json(args.output,report)
    print(f"{len(report['recovered_alternatives'])}/{report['checked_origin_destination_pairs']} alternatives passed, "
          f"{report['available_pairs']} route pairs usable.")


if __name__ == "__main__":
    main()
