"""Pack the verified Seoul mesh tiles for offline or hosted exploration."""

import argparse
from base64 import b64encode
from contextlib import ExitStack
import json
from pathlib import Path
import re
import struct
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile
import gzip

from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform


HERE = Path(__file__).resolve().parent
TILE_NAME = re.compile(r"^tile_(-?\d+)_(-?\d+)\.glb$")
TREE_TILE_NAME = re.compile(r"^tile_(-?\d+)_(-?\d+)\.json$")


def projected_districts(boundaries, projection):
    forward = Transformer.from_crs("EPSG:4326", projection, always_xy=True)
    data = json.loads(boundaries.read_text(encoding="utf-8"))
    districts = []
    for item in data["features"]:
        polygon = transform(forward.transform, shape(item["geometry"]))
        simplified = polygon.simplify(65, preserve_topology=True)
        point = polygon.representative_point()
        parts = simplified.geoms if simplified.geom_type == "MultiPolygon" else (simplified,)
        rings = [[[round(x), -round(y)] for x, y in ring.coords]
                 for part in parts for ring in (part.exterior, *part.interiors)]
        districts.append({"name": item["properties"]["name"], "rings": rings,
                          "position": [round(point.x, 2), 118, -round(point.y, 2)]})
    if len(districts) != 25 or len({item["name"] for item in districts}) != 25:
        raise ValueError("The Seoul viewer requires the 25 verified district boundaries.")
    return forward, districts


def sangam_start(roads, forward):
    target = Point(*forward.transform(126.8938, 37.5773))
    with ZipFile(roads) as archive:
        with archive.open("seoul-motor-ways.ndjson") as records:
            best_distance, best = float("inf"), target
            for raw in records:
                row = json.loads(raw)
                if "마포구" not in row["districts"]:
                    continue
                tags = row["tags"]
                if tags.get("highway") in ("motorway", "motorway_link", "service"):
                    continue
                if tags.get("tunnel") not in (None, "no") or tags.get("bridge") not in (None, "no"):
                    continue
                line = LineString(row["xy_m"])
                distance = line.distance(target)
                if distance < best_distance:
                    best_distance = distance
                    best = line.interpolate(line.project(target))
    return [round(best.x, 2), 94, -round(best.y, 2)]


def gzip_zip_entry(archive, info):
    if info.compress_type == ZIP_STORED:
        return gzip.compress(archive.read(info), mtime=0)
    if info.compress_type != ZIP_DEFLATED or info.flag_bits & 1:
        raise ValueError(f"Unsupported GLB archive entry {info.filename}.")
    archive.fp.seek(info.header_offset)
    header = archive.fp.read(30)
    if not header.startswith(b"PK\x03\x04"):
        raise ValueError(f"Invalid ZIP member header {info.filename}.")
    filename_size, extra_size = struct.unpack_from("<HH", header, 26)
    archive.fp.seek(filename_size + extra_size, 1)
    payload = archive.fp.read(info.compress_size)
    if len(payload) != info.compress_size:
        raise ValueError(f"Truncated GLB archive entry {info.filename}.")
    return b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03" + payload + struct.pack(
        "<II", info.CRC, info.file_size & 0xffffffff,
    )


def collect_assets(scene, manifest, extras, stack, base_overrides=None):
    archives = {name: stack.enter_context(ZipFile(scene / name))
                for name in {row["bundle"] for row in manifest["tiles"]}}
    tiles, payloads = {}, {}
    for row in manifest["tiles"]:
        path = row["path"]
        match = TILE_NAME.fullmatch(Path(path).name)
        if not match:
            raise ValueError(f"Unexpected tile identifier {path}.")
        key = "_".join(match.groups())
        asset = f"base-{key}"
        archive = archives[row["bundle"]]
        if key in tiles:
            raise ValueError(f"Duplicate base tile {key}.")
        tiles[key] = {"base": asset}
        payloads[asset] = (archive, archive.getinfo(path))
    if base_overrides:
        source = stack.enter_context(ZipFile(base_overrides))
        replaced = set()
        for info in source.infolist():
            match = TILE_NAME.fullmatch(Path(info.filename).name)
            if not match:
                continue
            key = "_".join(match.groups())
            if key not in tiles or key in replaced:
                raise ValueError(f"Unexpected base replacement tile {key}.")
            replaced.add(key)
            payloads[tiles[key]["base"]] = (source, info)
    for layer, path in extras.items():
        if path is None:
            continue
        archive = stack.enter_context(ZipFile(path))
        pattern = TREE_TILE_NAME if layer == "trees" else TILE_NAME
        for info in archive.infolist():
            match = pattern.fullmatch(Path(info.filename).name)
            if not match:
                continue
            key = "_".join(match.groups())
            if key not in tiles or layer in tiles[key]:
                raise ValueError(f"Unexpected {layer} overlay tile {key}.")
            asset = f"{layer}-{key}"
            tiles[key][layer] = asset
            payloads[asset] = (archive, info)
    return tiles, payloads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--bundle-js", type=Path, required=True)
    parser.add_argument("--three-license", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hosted", action="store_true", help="Write compressed assets into a sibling tiles directory.")
    for kind in ("centerlines", "white", "pavement", "signals", "crosswalks", "trees", "traffic", "city-traffic", "city-overview"):
        parser.add_argument(f"--{kind}", type=Path)
    parser.add_argument("--city-traffic-worker", type=Path)
    parser.add_argument("--base-overrides", type=Path)
    parser.add_argument("--lotte-tower", type=Path)
    parser.add_argument("--ground-relief", type=Path)
    parser.add_argument("--walking-network", type=Path)
    parser.add_argument("--landmarks", type=Path, action="append")
    parser.add_argument("--transit", type=Path)
    parser.add_argument("--building-infill", action="store_true")
    parser.add_argument("--landscape-views", type=Path)
    args = parser.parse_args()
    if args.lotte_tower and not args.base_overrides:
        parser.error("--lotte-tower requires the cleaned detailed tile from --base-overrides.")
    manifest = json.loads((args.scene / "manifest.json").read_text(encoding="utf-8"))
    forward, districts = projected_districts(args.scene / "seoul-boundaries.geojson", manifest["projection"])
    start = sangam_start(args.scene / "seoul-motor-ways.zip", forward)
    rings = [point for district in districts for ring in district["rings"] for point in ring]
    bounds = [min(x for x, _ in rings), min(z for _, z in rings),
              max(x for x, _ in rings), max(z for _, z in rings)]
    template = (HERE / "index.html").read_text(encoding="utf-8")
    css = (HERE / "style.css").read_text(encoding="utf-8")
    bundle_js = args.bundle_js.read_text(encoding="utf-8")
    license_text = args.three_license.read_text(encoding="utf-8").replace("-->", "-- >")
    if "</script" in bundle_js.lower():
        raise ValueError("Bundle contains a script end tag.")
    with ExitStack() as stack:
        tiles, payloads = collect_assets(
            args.scene, manifest, {"yellow": args.centerlines, "white": args.white, "pavement": args.pavement, "signals": args.signals,
                                   "crosswalks": args.crosswalks, "trees": args.trees}, stack, args.base_overrides,
        )
        index = {"tiles": tiles, "districts": districts, "start": start, "bounds": bounds,
                 "tile_size": manifest["tile_size_m"]}
        if args.traffic:
            index["traffic"] = json.loads(args.traffic.read_text(encoding="utf-8"))
        if args.city_traffic:
            # Keep the large network in a separately compressed asset for startup and static hosting.
            index["cityTraffic"] = "city-traffic"
            if args.hosted and args.city_traffic_worker:
                index["trafficWorker"] = True
        if args.city_overview:
            index["cityOverview"] = "city-overview"
        if args.lotte_tower:
            index["lotteTower"] = json.loads(args.lotte_tower.read_text(encoding="utf-8"))
        if args.ground_relief:
            index["groundRelief"] = "ground-relief"
            if args.landscape_views:
                index["landscapeViews"] = json.loads(args.landscape_views.read_text())["views"]
        if args.walking_network:
            index["walkingNetwork"] = "walking-network"
        if args.landmarks:
            index["landmarks"] = [item for source in args.landmarks
                                  for item in json.loads(source.read_text(encoding="utf-8"))]
        if args.transit:
            index["transit"] = "seoul-transit"
        if args.building_infill:
            index["buildingInfill"] = True
        metadata = json.dumps(index, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        template = template.replace("{{VIEWER_CSS}}", css).replace("{{SCENE_INDEX}}", metadata)
        template = template.replace("{{TILE_SOURCE}}", "hosted" if args.hosted else "inline")
        if args.hosted:
            template = template.replace("<head>", '<head>\n<meta name="robots" content="noindex,nofollow">')
        before, after = template.split("{{VIEWER_PAYLOAD}}")
        output = args.output
        output.parent.mkdir(parents=True, exist_ok=True)
        tile_output = output.parent / "tiles"
        if args.hosted:
            tile_output.mkdir(exist_ok=True)
        pending = output.with_suffix(".html.part")
        with pending.open("wb") as stream:
            stream.write(before.encode())
            for name, (archive, info) in payloads.items():
                payload = gzip_zip_entry(archive, info)
                if args.hosted:
                    (tile_output / f"{name}.bin").write_bytes(payload)
                else:
                    stream.write(f'<script type="application/octet-stream" id="{name}">'.encode())
                    stream.write(b64encode(payload))
                    stream.write(b"</script>\n")
            for name, source in (("city-traffic", args.city_traffic), ("city-overview", args.city_overview),
                                 ("ground-relief", args.ground_relief), ("walking-network", args.walking_network),
                                 ("seoul-transit", args.transit)):
                if not source:
                    continue
                payload = gzip.compress(source.read_bytes(), compresslevel=5, mtime=0)
                if args.hosted:
                    (tile_output / f"{name}.bin").write_bytes(payload)
                else:
                    stream.write(f'<script type="application/octet-stream" id="{name}">'.encode())
                    stream.write(b64encode(payload))
                    stream.write(b"</script>\n")
            stream.write(f"<!-- Three.js license\n{license_text}\n-->\n".encode())
            stream.write(after.replace("{{VIEWER_JS}}", bundle_js).encode())
        pending.replace(output)
        if index.get("trafficWorker"):
            (output.parent / "city-traffic-worker.js").write_bytes(args.city_traffic_worker.read_bytes())
    print(f"Packed {len(tiles)} base tiles, {len(payloads)} compressed assets, {output.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
