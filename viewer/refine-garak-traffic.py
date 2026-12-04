"""Correct lane and signal placement inside the divided Garak Market junction."""

import argparse
import json
from math import dist
from pathlib import Path


def find_link(network, way, start, end):
    nodes = network["nodes"]
    matches = [
        (index, edge)
        for index, edge in enumerate(network["edges"])
        if edge[7] == way and dist(start, nodes[edge[0]][:2]) < .5
        and dist(end, nodes[edge[1]][:2]) < .5
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected one Garak link for OSM way {way}, found {len(matches)}")
    return matches[0]


def refine_garak(network):
    # The seven-lane tag includes reverse|left|left|through|through|through|through.
    # The three turn pockets are exhausted at the preceding node.
    through_id, through = find_link(network, 909112476, (19887.02, 9012.58), (19852.87, 9035.39))
    through[9] = 4

    # This short link is inside the junction. Vehicles already admitted on
    # green clear it without a second stop across the through traffic.
    internal_id, internal = find_link(network, 1173077574, (19897.98, 9026.87), (19887.02, 9012.58))
    signal_id = network["nodes"][internal[1]][2]
    phase = internal[2]
    internal[2] = -1
    if phase >= 0 and signal_id >= 0:
        signal = network["signals"][signal_id]
        if not any(edge[1] == internal[1] and edge[2] == phase for edge in network["edges"]):
            signal[3] = [head for head in signal[3] if head[4] != phase]
            if len(signal) > 7:
                signal[7] = [group for group in signal[7] if group != phase]

    return {"through_edge": through_id, "through_lanes": through[9],
            "internal_edge": internal_id, "removed_internal_stop_phase": phase,
            "source": "https://www.openstreetmap.org/way/909112476"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    network = json.loads(args.input.read_text())
    print(json.dumps(refine_garak(network)))
    args.output.write_text(json.dumps(network, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
