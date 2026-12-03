"""Decode the official MAP dataset's intersection-level vehicle speed fields."""

import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from _output import write_json


SEOUL_MAP = "https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10144"
SEOUL_FIELD = "https://t-data.seoul.go.kr/category/dataviewopenapi.do?data_id=10121"
J2735 = "https://webstore.ansi.org/preview-pages/SAE/preview_J2735_202409.pdf#page=87"
KPH_PER_CODE = Decimal(".072")


def supported_codes(row):
    types = [value.strip() for value in row["LIMIT_SPED_TYPE_NM"].split(",")]
    values = [value.strip() for value in row["LIMIT_SPED"].split(",")]
    if len(types) != len(values):
        raise ValueError(f"Speed fields do not pair at intersection {row['ITST_ID']}.")
    return sorted({int(value) for kind, value in zip(types,values)
                   if kind == "vehicleMaxSpeed" and value.isascii() and value.isdecimal() and 0 < int(value) <= 8191})


def audit(crossroads, catalog):
    paths = catalog["lane_connected_routes"]
    ids = {site for row in paths for site in row["candidate_cits_ids"]}
    selected = {}
    with crossroads.open(encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream):
            site = row["ITST_ID"]
            if site not in ids:
                continue
            if site in selected:
                raise ValueError(f"Duplicate intersection {site} in the published snapshot.")
            codes = supported_codes(row)
            selected[site] = {"intersection_id":site,"name":row["ITST_NM"],"registered":row["REG_DT"],
                              "source_type_field":row["LIMIT_SPED_TYPE_NM"],"source_speed_field":row["LIMIT_SPED"],
                              "vehicle_maximum_speed_codes":codes,
                              "vehicle_maximum_speed_field_kph":[float(KPH_PER_CODE*code) for code in codes]}
    missing = ids-selected.keys()
    if missing:
        raise ValueError(f"The catalog has unknown public intersections {sorted(missing)}.")
    counts = Counter()
    for row in paths:
        observed = [selected[site]["vehicle_maximum_speed_codes"] for site in row["candidate_cits_ids"]]
        counts["all_sites_have_speed_codes"] += bool(all(observed))
        counts["any_site_has_more_than_one_distinct_speed"] += any(len(codes)>1 for codes in observed)
    values = [code for row in selected.values() for code in row["vehicle_maximum_speed_codes"]]
    return {"scope":"C-ITS MAP intersection metadata and standard code conversion, spatially scoped to the verified route catalog.",
            "source_page":SEOUL_MAP,"source_field_definition":SEOUL_FIELD,"standard_speed_unit_reference":J2735,
            "conversion_kph_per_code":float(KPH_PER_CODE),"routes":len(paths),
            "intersections":len(selected),"intersections_with_speed_codes":sum(bool(row["vehicle_maximum_speed_codes"])
                for row in selected.values()),"route_metadata_counts":dict(counts),
            "all_reported_speed_codes":sorted(set(values)),"intersections_data":list(selected.values())}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("crossroads","catalog","output"):
        parser.add_argument(f"--{key}",type=Path,required=True)
    args=parser.parse_args()
    report=audit(args.crossroads,json.loads(args.catalog.read_text()))
    report["crossroads_sha256"]=sha256(args.crossroads.read_bytes()).hexdigest()
    report["route_catalog_sha256"]=sha256(args.catalog.read_bytes()).hexdigest()
    write_json(args.output,report)


if __name__ == "__main__":
    main()
