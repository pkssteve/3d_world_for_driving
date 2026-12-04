"""Published width/lanes and class defaults used for the Seoul road network."""

import re


def road_width(tags):
    raw = tags.get("width", "")
    if re.fullmatch(r"\d+(\.\d+)?( m)?", raw):
        value = float(raw.split()[0])
        if 1 <= value <= 50:
            return value
    lanes = tags.get("lanes", "")
    if lanes.isdigit() and 1 <= int(lanes) <= 14:
        return max(3.1, 3.15 * int(lanes))
    return {"primary": 8., "secondary": 7., "tertiary": 6., "residential": 4.8,
            "living_street": 4.}.get(tags["highway"], 4.5)
