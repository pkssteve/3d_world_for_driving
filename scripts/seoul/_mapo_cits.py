"""Read Seoul MAP observations and compare them in the district's metric frame."""

import csv

from shapely.geometry import LineString


def read_rows(path, wanted):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["ITST_ID"] in wanted:
                yield row


def approach_centerline(network, road, lane, length):
    points = []
    for index in range(101):
        waypoint = network.get_waypoint_xodr(road, lane, length * index / 100. * .9999)
        if waypoint is None:
            raise ValueError(f"The source centerline lacks road {road} lane {lane} at sample {index}.")
        location = waypoint.transform.location
        points.append((location.x, -location.y))
    return LineString(points)
