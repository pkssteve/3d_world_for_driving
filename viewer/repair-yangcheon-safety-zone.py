"""Shorten the reviewed centerline endpoints inside a Mokdongjungang-ro safety zone."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import area, intersection, polygons, union_all
from shapely.geometry import Polygon


JOINTS = runpy.run_path(str(Path(__file__).with_name("realign-centerline-joints.py")))
GAPS, PAINT, YELLOW = (JOINTS[key] for key in ("GAPS", "PAINT", "YELLOW"))
ZONE_ID = "14-0000018350"
EXPECTED_TILE = "tiles/tile_-2_-5.glb"
SEOUL_PROJECTION = "+proj=tmerc +lat_0=37.57930000 +lon_0=126.88925000 +ellps=WGS84 +units=m +no_defs"

# A005_A 2025-04-17, SHA-256 79a4758ac7e23670142ba4aa3e6596ab0664962f3d52f00678946bcaa07b78cd.
# The zone inset by 0.35 m, clipped to the audited 0.85 m corridor of OSM way 517044772.
MASK_XZ = ((-1695.811875, 4887.655622), (-1697.040966, 4886.926193), (-1695.309462, 4884.008599))


def clipped_tile(entry, mask, target):
    vertices, faces = entry
    triangle_positions = vertices[faces]
    footprints = polygons(triangle_positions[:, :, [0, 2]] * [1, -1])
    affected = area(intersection(footprints, mask)) > 1.e-8
    layers = PAINT["SURVEY"]["empty_layers"]()
    layer = layers[YELLOW]
    layer.positions.frombytes(vertices.astype("<f4", copy=False).tobytes())
    layer.indices.frombytes(faces[~affected].astype("<u4", copy=False).tobytes())
    for footprint, position in zip(footprints[affected], triangle_positions[affected], strict=True):
        if np.ptp(position[:, 1]) > .001:
            raise ValueError("The reviewed paint no longer lies on a level surface.")
        layer.surface(footprint.difference(mask), float(position[0, 1]))
    PAINT["SURVEY"]["write_glb"](target, layers, "Seoul Metropolitan Government and OSM contributors")
    new_vertices, new_faces = PAINT["READ"](target)[YELLOW]
    kept = len(faces) - int(affected.sum())
    if not np.array_equal(new_vertices[:len(vertices)], vertices) or not np.array_equal(new_faces[:kept], faces[~affected]):
        raise ValueError("The original triangles outside the cut changed.")
    return target.read_bytes(), int(affected.sum())


def repair(args):
    projection = json.loads((args.world / "manifest.json").read_text())["projection"]
    if projection != SEOUL_PROJECTION:
        raise ValueError("This reviewed cut requires the Seoul explorer projection.")
    mask = Polygon([(x, -z) for x, z in MASK_XZ])
    lines, _ = PAINT["REFERENCE"]["read_centerlines"](args.survey, mask.buffer(25), projection)
    survey_distance = min(line.distance(mask) for line in lines)
    if survey_distance < .40:
        raise ValueError("The cut is now near a surveyed yellow marking. Review the source before rebuilding.")

    args.output.mkdir(parents=True, exist_ok=False)
    result = args.output / "centerlines.zip"
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=args.output)))
        tiles = GAPS["TileGeometry"](args, stack, scratch)
        original_entry = tiles.old_paint(EXPECTED_TILE)
        before = PAINT["triangle_surface"](original_entry)
        inside_before = before.intersection(mask).area
        if not .15 <= inside_before <= .18:
            raise ValueError("The source paint differs from the reviewed v21 endpoints.")

        crossing = tiles.nearby(mask)
        if mask.intersects(union_all(crossing["crosswalks"] + crossing["surveyed_crosswalks"] + crossing["white"])):
            raise ValueError("The cut meets another surveyed marking.")

        replaced, affected_faces = clipped_tile(original_entry, mask, scratch / "clip.glb")
        with ZipFile(result, "w", compression=ZIP_DEFLATED, compresslevel=5) as output:
            for member in tiles.yellow.namelist():
                output.writestr(member, replaced if member == EXPECTED_TILE else tiles.yellow.read(member))

        patched = stack.enter_context(ZipFile(result))
        if patched.testzip() is not None or set(patched.namelist()) != set(tiles.yellow.namelist()):
            raise ValueError("The rebuilt archive is incomplete.")
        for member in patched.namelist():
            if member != EXPECTED_TILE and patched.read(member) != tiles.yellow.read(member):
                raise ValueError(f"An unrelated tile changed: {member}")

        after = PAINT["triangle_surface"](PAINT["tile_mesh"](patched, EXPECTED_TILE, scratch).get(YELLOW))
        inside_after = after.intersection(mask).area
        cut_margin = mask.buffer(.004)
        raw_boundary_difference = before.symmetric_difference(after).difference(cut_margin).area
        # The viewer snaps triangle vertices onto a millimeter grid. Check edits beyond that boundary tolerance.
        displaced = before.difference(after.buffer(.003)).union(after.difference(before.buffer(.003)))
        unexpected = displaced.difference(cut_margin).area
        if inside_after > .002 or unexpected > .002:
            raise ValueError(f"Paint readback differs from the intended cut: {inside_after=}, {unexpected=}")
        tile = patched.read(EXPECTED_TILE)
        (args.output / "tile-after.glb").write_bytes(tile)
        report = {"road": "목동중앙로", "osm_way": 517044772, "safety_zone_id": ZONE_ID,
                  "mask_xz": MASK_XZ, "survey_clearance_m": round(survey_distance, 3),
                  "inside_before_m2": round(inside_before, 4), "inside_after_m2": round(inside_after, 4),
                  "raw_boundary_difference_outside_cut_m2": round(raw_boundary_difference, 4),
                  "difference_outside_cut_beyond_3mm_m2": round(unexpected, 4), "tile": EXPECTED_TILE,
                  "unchanged_tiles": len(patched.namelist()) - 1, "affected_original_triangles": affected_faces,
                  "tile_sha256": sha256(tile).hexdigest()}
        (args.output / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "crosswalks", "yellow", "white", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    repair(parser.parse_args())


if __name__ == "__main__":
    main()
