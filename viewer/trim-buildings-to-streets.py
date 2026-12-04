"""Remove overlap between Seoul's ground-level road surface and building footprints."""
import argparse
from array import array
from collections import Counter, defaultdict
from contextlib import ExitStack
import importlib.util
import json
from math import floor
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from pyproj import Transformer
from shapely import STRtree, make_valid, union_all
from shapely.geometry import Polygon, shape
from shapely.ops import transform

module_file = Path(__file__).with_name("prepare-seoul-landmarks.py")
spec = importlib.util.spec_from_file_location("seoul_footprints", module_file)
src = importlib.util.module_from_spec(spec)
spec.loader.exec_module(src)
Layer, parts, read_glb, write_glb = src.Layer, src.parts, src.read_glb, src.write_glb


def flip(x,z):
    return np.asarray(x),-np.asarray(z)


def road_mask(layers):
    """Ignore elevated road surfaces so grade-separated intersections stay valid."""
    road = layers.get("Road")
    if road is None:
        return None
    points,faces = road
    p = points[faces]
    local = p[np.logical_and(np.min(p[:,:,1],axis=1)>=-.012,np.max(p[:,:,1],axis=1)<=.085)]
    polygons = [Polygon(row[:,(0,2)]) for row in local]
    return union_all([poly for poly in polygons if poly.area>.001])


def find_conflicts(layers, surface):
    if surface is None or surface.is_empty or "Buildings" not in layers:
        return [],[]
    samples = list(src.features_of(layers["Buildings"]))
    footprints = [row["shape"] for row in samples]
    if not footprints:
        return samples,[]
    index = STRtree(footprints)
    candidates = sorted({int(i) for mask in parts(surface) for i in index.query(mask,predicate="intersects")})
    return samples,candidates


def editable(layers,skipped):
    result = {}
    for name,(points,faces) in layers.items():
        if name=="Buildings" and skipped:
            keep = np.ones(len(faces),dtype=bool)
            keep[list(skipped)] = False
            used, remap = np.unique(faces[keep],return_inverse=True)
            points,faces = points[used],remap.reshape(-1,3)
        layer = result[name] = Layer()
        layer.positions = array("f",points.reshape(-1))
        layer.indices = array("I",faces.reshape(-1))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scene",type=Path)
    cli.add_argument("overrides",type=Path)
    cli.add_argument("metadata",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("metadata_output",type=Path)
    cli.add_argument("report",type=Path)
    cli.add_argument("--infill",type=Path)
    args = cli.parse_args()
    manifest=json.loads((args.scene/"manifest.json").read_text())
    raw_landmarks=json.loads(args.metadata.read_text())
    tile_size=manifest["tile_size_m"]
    tall=defaultdict(list)
    external=defaultdict(list)

    for item in raw_landmarks:
        if item["model"]!="residential":
            continue
        origin=item["position"]
        for tower in item["towers"]:
            x,z=tower["offset"]
            x+=origin[0]
            z+=origin[2]
            tall[f"tile_{floor(x/tile_size)}_{floor(-z/tile_size)}.glb"].append((item,tower,x,z))
    if args.infill:
        project=Transformer.from_crs(4326,manifest["projection"],always_xy=True)
        divisions = json.loads((args.scene/"seoul-boundaries.geojson").read_text())["features"]
        city=union_all([transform(project.transform,shape(f["geometry"])) for f in divisions])
        for line in args.infill.open():
            row=json.loads(line)
            poly=make_valid(transform(project.transform,shape(row["geometry"])))
            if poly.area < 18 or poly.area > 1600:
                continue
            center=poly.centroid
            if not city.covers(center):
                continue
            if not city.covers(poly):
                poly=poly.intersection(city)
            external[f"tile_{floor(center.x/tile_size)}_{floor(center.y/tile_size)}.glb"].append(
                (transform(flip,poly),row.get("height_m"),row.get("subtype")))
    stats=Counter()
    changed=[]
    with TemporaryDirectory(dir=args.output.parent) as folder, ExitStack() as stack:
        local=Path(folder)/"base.glb"
        new=Path(folder)/"modified.glb"
        original=stack.enter_context(ZipFile(args.overrides))
        patched={Path(p).name:p for p in original.namelist()}
        archives={x:stack.enter_context(ZipFile(args.scene/x)) for x in {r["bundle"] for r in manifest["tiles"]}}
        with ZipFile(args.output,"w",compression=ZIP_DEFLATED,compresslevel=3) as target:
            for row in manifest["tiles"]:
                filename=Path(row["path"]).name
                prior=original.read(patched[filename]) if filename in patched else archives[row["bundle"]].read(row["path"])
                local.write_bytes(prior)
                layers=read_glb(local)
                surface=road_mask(layers)
                stats["reviewed_tiles"]+=1
                roof_rows,conflicts=find_conflicts(layers,surface)
                if filename in external and not roof_rows and "Buildings" in layers:
                    roof_rows=list(src.features_of(layers["Buildings"]))
                remove=set()
                rebuild=[]
                for i in conflicts:
                    building=roof_rows[i]
                    if building["bottom"] > 2.55:
                        continue
                    outline=building["shape"]
                    hit=outline.intersection(surface).area
                    if hit < .025:
                        continue
                    remainder=outline.difference(surface.buffer(.07))
                    # Small cast shadows and metric rounding should not create false facades.
                    kept=[poly for poly in parts(remainder) if poly.area>=4.]
                    remove.update(building["faces"])
                    rebuild.extend((poly,building["height"]) for poly in kept)
                    stats["building_components_trimmed"]+=1
                    stats["building_road_overlap_m2"]+=hit
                for item,tower,x,z in tall[filename]:
                    if surface is None or surface.is_empty:
                        continue
                    outline=Polygon([(u+x,v+z) for u,v in tower["ring"]])
                    hit=outline.intersection(surface).area
                    if hit < .025:
                        continue
                    remains=[p for p in parts(outline.difference(surface.buffer(.32))) if p.area>8.]
                    if not remains:
                        item["towers"].remove(tower)
                    else:
                        kept=max(remains,key=lambda p:p.area)
                        tower["ring"]=[[round(u-x,3),round(v-z,3)] for u,v in list(src.orient(kept,sign=1).exterior.coords)[:-1]]
                    stats["apartments_trimmed"]+=1
                    stats["apartment_road_overlap_m2"]+=hit
                if filename in external:
                    mapped=[row["shape"] for row in roof_rows]
                    mapped.extend(Polygon([(u+x,v+z) for u,v in tower["ring"]])
                                  for _,tower,x,z in tall[filename])
                    occupied=STRtree(mapped)
                    for poly,height,subtype in external[filename]:
                        existing=occupied.query(poly,predicate="intersects")
                        if any(poly.intersection(mapped[i]).area > poly.area*.08 for i in existing):
                            continue
                        if surface is not None and poly.intersection(surface).area > .10:
                            continue
                        if subtype not in ("residential","commercial","retail",None):
                            continue
                        if any(poly.intersection(p).area > poly.area*.26 for p,_ in rebuild):
                            continue
                        altitude = max(3.2,min(32.,float(height))) if height else (10.8 if subtype in ("commercial","retail") else 8.6)
                        rebuild.extend((p,altitude) for p in parts(poly))
                        stats["mapped_infill"]+=1
                        stats["infill_"+(subtype or "unclassified")]+=1
                if remove or rebuild:
                    result=editable(layers,remove)
                    shell=result.setdefault("Buildings",Layer())
                    for polygon,height in rebuild:
                        shell.building(transform(flip,polygon),height,.010)
                    attribution = "© OpenStreetMap contributors"
                    if args.infill:
                        attribution += " · Overture Maps Foundation"
                    write_glb(new,result,attribution)
                    target.write(new,filename)
                    new.unlink()
                    changed.append(filename)
                elif filename in patched:
                    target.writestr(filename,prior)
    if any(item["model"]=="residential" and not item["towers"] for item in raw_landmarks):
        raw_landmarks=[item for item in raw_landmarks if item["model"]!="residential" or item["towers"]]
    args.metadata_output.write_text(json.dumps(raw_landmarks,ensure_ascii=False,separators=(",",":"))+"\n")
    args.report.write_text(json.dumps({"counts":stats,"changed_tiles":changed},ensure_ascii=False,indent=2)+"\n")
    print(dict(stats),flush=True)


if __name__ == "__main__":
    main()
