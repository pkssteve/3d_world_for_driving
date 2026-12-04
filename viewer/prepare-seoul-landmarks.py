"""Attach surveyed landmark locations to the existing metric Seoul tile grid."""
import argparse
from array import array
from collections import Counter, defaultdict
from contextlib import ExitStack
from math import atan2, floor, hypot, pi
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from pyproj import Transformer
from shapely import STRtree, make_valid, union_all
from shapely.affinity import rotate, translate
from shapely.geometry import Point, Polygon, box, shape
from shapely.geometry.polygon import orient
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "seoul"))
from _tile_mesh import Layer, parts, read_glb, write_glb


PUBLIC = [
    ("sungnye-elementary", "서울숭례초등학교", "elementary", 416462295, None, None, None, "https://archive.sb.go.kr/story/1505"),
    ("yonggang-middle", "용강중학교", "middle", 412469494, None, None, None, "https://data.seoul.go.kr/dataList/OA-20505/S/1/datasetView.do"),
    ("underwood-hall", "연세대학교 언더우드관", "underwood", 246156115, None, None, None, "https://www.heritage.go.kr/heri/cul/culSelectDetail.do?ccbaCpno=1331102760000"),
    ("coex", "코엑스 동문", "coex", 74013220, (127.06065, 37.51189), (93, 25, 18), pi/2, "https://business.coex.co.kr/exhibition-hall/coex-lease-info/floor-plan/"),
    ("gangnam-daero", "강남대로 GT타워", "gt", 301605795, None, None, None, "https://c-a-b.org.uk/aluminium-projects/g-t-tower/"),
    ("jamsil-baseball", "잠실야구장", "baseball", 6114542, None, (234, 214, 35), None, "https://stadium.seoul.go.kr/about/jsbpark"),
    ("olympic-park", "올림픽공원 세계평화의문", "peace-gate", 16563734, None, (62, 37, 24), None, "https://www.ksponco.or.kr/menu.es?mid=a20107010000"),
    ("children-park", "서울어린이대공원 팔각당", "children-pavilion", 629022482, None, None, None, "https://www.sisul.or.kr/open_content/childrenpark/guidance/facility/rent_octagons.jsp"),
    ("banpo-park", "반포한강공원 세빛섬 가빛섬", "floating-island", 305677067, None, None, None, "https://www.somesevit.co.kr/kr/company/facilities.do"),
    ("banpo-chavit", "반포한강공원 세빛섬 채빛섬", "floating-island", 270550732, None, None, None, "https://www.somesevit.co.kr/kr/company/facilities.do"),
    ("banpo-solvit", "반포한강공원 세빛섬 솔빛섬", "floating-island", 305677071, None, None, None, "https://www.somesevit.co.kr/kr/company/facilities.do"),
]


def frame(polygon):
    rectangle = list(polygon.minimum_rotated_rectangle.exterior.coords)
    axis = [(rectangle[j+1][0]-rectangle[j][0], rectangle[j+1][1]-rectangle[j][1]) for j in range(2)]
    axis.sort(key=lambda step: hypot(*step), reverse=True)
    angle = atan2(-axis[0][1], axis[0][0])
    return [round(hypot(*step), 2) for step in axis], (angle + pi/2) % pi-pi/2


def features_of(layer):
    points, indices = layer
    links = list(range(len(points)))

    def root(i):
        while links[i] != i:
            links[i] = links[links[i]]
            i = links[i]
        return i

    for a, b, c in indices:
        first = root(a)
        links[root(b)] = first
        links[root(c)] = first
    connected = defaultdict(list)
    for face_id, face in enumerate(indices):
        connected[root(face[0])].append(face_id)
    for members in connected.values():
        triangles = points[indices[members]]
        a, b, c = np.moveaxis(triangles, 1, 0)
        high = float(triangles[:,:,1].max())
        roof = (np.cross(b-a,c-a)[:,1] > .002) & ((high-triangles[:,:,1].min(axis=1)) < .015)
        if high < 2 or not roof.any():
            continue
        footprint = union_all([Polygon(t[:,(0,2)]) for t in triangles[roof]])
        if footprint.area > 9:
            yield {"shape":footprint, "height":high, "bottom":float(triangles[:,:,1].min()), "faces":members}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scene", type=Path)
    cli.add_argument("named_features", type=Path)
    cli.add_argument("profiles", type=Path)
    cli.add_argument("lotte_override", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("overrides", type=Path)
    cli.add_argument("report", type=Path)
    cli.add_argument("--civic", type=Path)
    args = cli.parse_args()
    scene = args.scene
    manifest = json.loads((scene/"manifest.json").read_text())
    features = defaultdict(list)
    for item in json.loads(args.named_features.read_text()):
        features[item["id"]].append(item)
    profiles = json.loads(args.profiles.read_text())
    forward = Transformer.from_crs(4326, manifest["projection"], always_xy=True)

    def map_coordinates(lon,lat):
        x,y = forward.transform(lon,lat)
        return x,-y

    def named(identity):
        if not identity:
            return None
        known = features[identity]
        if not known:
            raise ValueError(f"Missing OSM feature {identity}")
        def place(item):
            path = [map_coordinates(*p) for p in item["coords"]]
            return make_valid(Polygon(path)) if len(path) > 3 and path[0] == path[-1] else Point(path[0])
        areas = [g for row in known if (g := place(row)).area > 0]
        return union_all(areas) if areas else place(known[0])

    def complex_geometry(spec):
        if spec.get("boundary"):
            return Polygon([map_coordinates(*lonlat) for lonlat in spec["boundary"]])
        if spec.get("osm"):
            osm = spec["osm"]
            return union_all([named(identity) for identity in osm]) if isinstance(osm,list) else named(osm)
        matches = [identity for identity,rows in features.items() if any(
            re.search(spec["match"], row["tags"].get("name","").replace(" ",""))
            for row in rows)]
        geometries = [(identity,named(identity)) for identity in matches]
        if not geometries:
            return None
        if spec.get("center"):
            center = Point(*map_coordinates(*spec["center"]))
            geometries = [(identity,geometry) for identity,geometry in geometries
                          if geometry.distance(center)<spec["radius"]*1.5]
            if not geometries:
                return None
        # A named non-building area takes priority over a gate or a similarly named service.
        identity, geometry = max(geometries, key=lambda pair: pair[1].area)
        spec["resolvedOsm"] = identity
        return geometry

    districts = [(f["properties"]["name"], transform(map_coordinates, shape(f["geometry"])))
                 for f in json.loads((scene/"seoul-boundaries.geojson").read_text())["features"]]
    tile_size = manifest["tile_size_m"]
    recipes, pending, report = [], [], {"public":[], "residential":[]}
    regions = {}
    for id_,name,model,osm_id,coords,size,yaw,citation in PUBLIC:
        area = named(osm_id)
        center = Point(*map_coordinates(*coords)) if coords else area.centroid
        if model in {"baseball","peace-gate"} and not osm_id:
            area = center.buffer(112 if model=="baseball" else 24)
        dimensions, rotation = frame(area)
        entry = {"id":id_,"name":name,"model":model,"position":[center.x,0,center.y],
                 "yaw":rotation if yaw is None else yaw,"size":size or [*dimensions, 14],
                "source":citation}
        if model == "baseball":
            entry.update(yaw=0,viewAngle=.43)
        if model == "peace-gate":
            entry.update(viewAngle=1.2)
        if model == "floating-island":
            entry["size"][2] = {"banpo-park":27,"banpo-chavit":19,"banpo-solvit":13}[id_]
            entry.update(viewDistance=190, viewAngle=-.57)
        if model == "underwood":
            entry["size"][2] = 12.7
        if model == "gt":
            entry["size"][2] = 130
        if model == "coex":
            entry.update(viewDistance=148, viewAngle=-.06)
        recipes.append(entry)
        if model in {"elementary","middle"}:
            pending.append((entry, area))
        elif model in {"underwood","gt","children-pavilion","baseball","peace-gate","floating-island"}:
            regions[id_] = area
    if args.civic:
        visitors = json.loads(args.civic.read_text())
        for district_name, district_shape in districts:
            if any(item["id"]==f"office-{district_name}" for item in visitors):
                continue
            target = district_name + "청"
            known = []
            for identity, rows in features.items():
                if not any(row["tags"].get("name","").replace(" ","") in (target,target+"본관") for row in rows):
                    continue
                candidate = named(identity)
                if candidate is not None and district_shape.buffer(100).covers(candidate.representative_point()):
                    known.append((identity,candidate))
            if known:
                identity,_ = max(known,key=lambda pair:pair[1].area)
                level = features[identity][0]["tags"].get("building:levels","")
                h = float(level)*3.55 if level.isdigit() else 24.0
                visitors.append({"id":f"office-{district_name}","name":target,"model":"district-office",
                    "osm":identity,"height":h,"replace":True,"range":1180,
                    "source":"https://www.openstreetmap.org/copyright"})
            else:
                report.setdefault("missing_district_offices",[]).append(district_name)
        for spec in visitors:
            footprint = named(spec.get("osm"))
            center = Point(*map_coordinates(*spec["center"])) if spec.get("center") else footprint.centroid
            has_outline = footprint is not None and footprint.area>2
            dims,yaw = frame(footprint) if has_outline else ([38.,22.],0.)
            size = spec.get("size", [*dims,spec.get("height",13.)])
            if spec["model"]=="ddp":
                yaw += pi/2
            yaw = spec.get("yaw",yaw)
            item = {k:v for k,v in spec.items() if k not in ("center","replace","height")}
            item.update(position=[center.x,0,center.y],size=size,yaw=yaw)
            recipes.append(item)
            if spec.get("replace"):
                w,d,_ = size
                half = rotate(box(-w/2,-d/2,w/2,d/2),-yaw,origin=(0,0),use_radians=True)
                regions[item["id"]] = footprint if has_outline else translate(half,center.x,center.y)
    for spec in profiles:
        geom = complex_geometry(spec)
        center = geom.centroid if geom is not None else Point(*map_coordinates(*spec["center"]))
        area = geom if geom is not None and geom.area>0 else center.buffer(spec["radius"])
        # A named apartment building is the source anchor when the site has no tagged perimeter.
        profile = {k:spec[k] for k in ("id","name","palette","crown","bay","glaze","bands","source")}
        if spec.get("sign"):
            profile["sign"] = spec["sign"]
        profile.update(model="residential", position=[center.x,0,center.y], yaw=spec.get("yaw", .28), towers=[])
        width = max(44., min(500., hypot(area.bounds[2]-area.bounds[0], area.bounds[3]-area.bounds[1])*.7))
        profile["size"] = [width,width,min(110, spec["maxLevels"]*3.1)]
        profile["viewDistance"] = min(840,max(175,width*1.62))
        profile["range"] = max(960,min(2200,width*3.2))
        pending.append((profile,area))
        recipes.append(profile)

    mask = {**regions, **{item["id"]:area for item,area in pending}}
    coex = next(x for x in recipes if x["model"]=="coex")
    mask[coex["id"]] = Point(coex["position"][0],coex["position"][2]).buffer(10)
    clipped_sites = STRtree(list(mask.values()))
    site_names = list(mask)
    loaded = {}
    buildings = defaultdict(list)
    report["tiles"] = {}
    with TemporaryDirectory() as scratch, ExitStack() as stack:
        work = Path(scratch)
        archives = {}
        baseline = stack.enter_context(ZipFile(args.lotte_override))
        base_paths = {Path(path).name:path for path in baseline.namelist()}
        for row in manifest["tiles"]:
            filename = Path(row["path"]).name
            _,col,line=Path(filename).stem.split("_")
            x,y = int(col)*tile_size, int(line)*tile_size
            # Tile rows use projected northing, while the browser's z is negative.
            tile = box(x,-y-tile_size,x+tile_size,-y)
            touching = clipped_sites.query(tile, predicate="intersects")
            if not len(touching):
                continue
            if row["bundle"] not in archives:
                archives[row["bundle"]] = stack.enter_context(ZipFile(scene/row["bundle"]))
            raw = baseline.read(base_paths[filename]) if filename in base_paths else archives[row["bundle"]].read(row["path"])
            tmp = work/filename
            tmp.write_bytes(raw)
            layers = loaded[filename] = read_glb(tmp)
            tmp.unlink()
            if "Buildings" not in layers:
                continue
            for building in features_of(layers["Buildings"]):
                building["tile"] = filename
                for i in clipped_sites.query(building["shape"], predicate="intersects"):
                    buildings[site_names[i]].append(building)

        deleted = defaultdict(set)
        for item, area in pending:
            id_ = item["id"]
            candidates = buildings[id_]
            valid = []
            for b in candidates:
                polygon = b["shape"]
                if polygon.intersection(area).area / polygon.area > .65:
                    valid.append(b)
            if item["model"] != "residential":
                top = max(valid or candidates, key=lambda b: b["shape"].area)
                q = max(parts(top["shape"]), key=lambda p:p.area)
                dimensions, rotation = frame(q)
                item.update(position=[q.centroid.x,0,q.centroid.y],yaw=rotation,
                    size=[*dimensions,max(10,min(25,top["height"]))])
                deleted[top["tile"]].update(top["faces"])
                item["replaced"] = 1
                continue
            spec = next(p for p in profiles if p["id"] == id_)
            chosen = [b for b in valid if b["shape"].area>=spec.get("minArea",110) and b["height"]>=spec.get("minMeshHeight",6)]
            chosen.sort(key=lambda b:(b["shape"].area,-b["shape"].centroid.x), reverse=True)
            chosen = chosen[:spec.get("maxBuildings",len(chosen))]
            footprints = spec.get("surveyedFootprints", [])
            if footprints:
                for b in chosen:
                    deleted[b["tile"]].update(b["faces"])
                chosen = [{"shape":named(identity), "height":spec["maxLevels"]*spec["floorHeight"]}
                          for identity in footprints]
            survey = spec.get("towerSurvey")
            if survey is not None and len(chosen) != len(survey):
                raise ValueError(f"{id_}: expected {len(survey)} surveyed towers, found {len(chosen)}")
            if not chosen:
                report["residential"].append({"name":item["name"],"status":"No qualifying footprint"})
                continue
            levels_source = []
            for order,b in enumerate(chosen):
                polygon = max(parts(b["shape"]), key=lambda p:p.area)
                q = orient(polygon.simplify(.20, preserve_topology=True), sign=1.)
                dimensions,yaw = frame(q)
                center = q.centroid
                height = b["height"]
                levels = round(height/3.12)
                if levels >= spec.get("measuredMin",9):
                    levels = min(spec["maxLevels"], levels)
                    evidence = "documented" if footprints else "tile"
                else:
                    lo,hi = spec["estLevels"]
                    levels = lo + (order*31) % (hi-lo+1)
                    evidence = "estimated"
                if len(chosen)==1 and spec["estLevels"][0]==spec["maxLevels"]:
                    levels = spec["maxLevels"]
                height = round(levels*spec.get("floorHeight",3.1),2) if evidence=="estimated" else round(min(height,levels*spec.get("floorHeight",3.28)),2)
                tower = {"offset":[round(center.x-item["position"][0],2),round(center.y-item["position"][2],2)],
                    "ring":[[round(x-center.x,2),round(z-center.y,2)] for x,z in list(q.exterior.coords)[:-1]],
                    "height":height,"yaw":round(yaw,6),"levels":levels,"size":dimensions, "ground":0}
                if survey:
                    tower.update(survey[order])
                    evidence = "documented"
                item["towers"].append(tower)
                levels_source.append(evidence)
                if "tile" in b:
                    deleted[b["tile"]].update(b["faces"])
            report["residential"].append({"name":item["name"],"id":id_,"buildings":len(chosen),
                "levels":dict(Counter(levels_source)),"max_modeled_height_m":max(t["height"] for t in item["towers"]),
                "source":item["source"],"osm":spec.get("osm",spec.get("resolvedOsm"))})

        for item in recipes:
            model = item["model"]
            if model == "residential":
                continue
            id_ = item["id"]
            area = mask.get(id_)
            removed = []
            for b in buildings[id_]:
                poly = b["shape"]
                if area is None or model in {"elementary","middle","coex"}:
                    continue
                overlap = area.intersection(poly).area / poly.area
                if overlap>.74 and area.area/poly.area<30:
                    deleted[b["tile"]].update(b["faces"])
                    removed.append(b)
            report["public"].append({"id":id_,"name":item["name"],"existing_blocks_replaced":item.pop("replaced",len(removed)),
                "source":item["source"]})

        with ZipFile(args.overrides,"w",compression=ZIP_DEFLATED,compresslevel=5) as dst:
            for filename,path in base_paths.items():
                if filename not in deleted:
                    dst.writestr(filename,baseline.read(path))
            for filename,skip in deleted.items():
                layer_map = {}
                for name,(points,faces) in loaded[filename].items():
                    if name == "Buildings":
                        keep=np.ones(len(faces),dtype=bool)
                        keep[list(skip)] = False
                        faces = faces[keep]
                        used, inverse = np.unique(faces,return_inverse=True)
                        points, faces = points[used],inverse.reshape(-1,3)
                    layer = layer_map[name] = Layer()
                    layer.positions = array("f",points.reshape(-1))
                    layer.indices = array("I",faces.reshape(-1))
                out=work/filename
                write_glb(out,layer_map,"© OpenStreetMap contributors")
                dst.write(out,filename)
                report["tiles"][filename] = len(skip)
    active = [recipe for recipe in recipes if recipe["model"]!="residential" or recipe["towers"]]
    for item in active:
        x,_,z = item["position"]
        item["district"] = next(name for name,area in districts if area.buffer(4).covers(Point(x,z)))
        item["position"] = [round(x,2),0,round(z,2)]
        item["yaw"] = round(item["yaw"],6)
    args.output.write_text(json.dumps(active,ensure_ascii=False,separators=(",",":"))+"\n")
    args.report.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print(f"Prepared {len(active)} landmark views and {len(report['tiles'])} local tiles")


if __name__ == "__main__":
    main()
