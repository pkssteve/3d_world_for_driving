"""Associate outgoing city lanes with the first surveyed crosswalk in their path."""
import argparse
from collections import Counter, defaultdict
import json
from math import atan2, hypot
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from shapely import STRtree, get_coordinates
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"/"seoul"))
from _tile_mesh import read_glb


def unit(a,b):
    dx,dz=b[0]-a[0],b[1]-a[1]
    step=hypot(dx,dz)
    return (dx/step,dz/step) if step else (0.,0.)


def edge_heading(edge,side):
    points=edge[6]
    return unit(points[0],points[1]) if side=="start" else unit(points[-2],points[-1])


def outer_path(edge):
    points=edge[6]
    gap=edge[10]*(edge[9]-1) if edge[10]>0 else 0.
    shifted=[]
    for index,(x,z) in enumerate(points):
        left=points[max(0,index-1)]
        right=points[min(len(points)-1,index+1)]
        dx,dz=unit(left,right)
        shifted.append((x-dz*gap,z+dx*gap))
    return LineString(shifted)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("network",type=Path)
    cli.add_argument("crosswalks",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("report",type=Path)
    args=cli.parse_args()
    data=json.loads(args.network.read_text())
    edges=data["edges"]
    targets=set()
    inward=defaultdict(list)
    for edge in edges:
        inward[edge[1]].append(edge)
        dx,dz=edge_heading(edge,"end")
        for next_index in edge[8]:
            ox,oz=edge_heading(edges[next_index],"start")
            angle=atan2(dx*oz-dz*ox,dx*ox+dz*oz)
            if .7 < angle < 2.65:
                targets.add(next_index)
    stripes=[]
    with ZipFile(args.crosswalks) as tiles,TemporaryDirectory() as work:
        temp=Path(work)/"crosswalk.glb"
        for name in tiles.namelist():
            if not name.endswith(".glb"):
                continue
            temp.write_bytes(tiles.read(name))
            for class_,(points,triangles) in read_glb(temp).items():
                if not class_.lower().startswith("crosswalk"):
                    continue
                for triangle in triangles:
                    shape=Polygon(points[triangle][:,(0,2)])
                    if shape.area>.008:
                        stripes.append(shape)
    if not stripes:
        raise ValueError("No surveyed crosswalk paint polygons found.")
    spatial=STRtree(stripes)
    matched=Counter()
    for index in sorted(targets):
        edge=edges[index]
        lane=outer_path(edge)
        if lane.length<.5:
            continue
        x,z=lane.coords[0]
        dx,dz=unit(lane.coords[0],lane.coords[1])
        limit=substring(lane,0,min(lane.length,27))
        search=LineString([(x-dx*7.5,z-dz*7.5),*limit.coords])
        corridor=search.buffer(.8,cap_style="flat")
        starts=[]
        for i in spatial.query(corridor,predicate="intersects"):
            cut=corridor.intersection(stripes[i])
            if cut.area < .025:
                continue
            starts.extend(search.project(Point(a,b)) for a,b in get_coordinates(cut))
        if not starts:
            continue
        station=min(starts)
        x,z=search.interpolate(station).coords[0]
        phase_matches=[]
        for back in inward[edge[0]]:
            bx,bz=edge_heading(back,"end")
            parallel=-(dx*bx+dz*bz)
            if back[2]>=0 and parallel>.72:
                phase_matches.append((parallel+(back[7]==edge[7])*.4,back[2]))
        phase=max(phase_matches)[1] if phase_matches else -1
        edge.append([round(station-7.5,2),phase,round(x,2),round(z,2)])
        matched["targets"]+=1
        if data["nodes"][edge[0]][2]>=0:
            matched["signalized_targets"]+=1
    args.output.write_text(json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n")
    args.report.write_text(json.dumps({"candidate_exits":len(targets),"survey_triangle_count":len(stripes),
        "matched":matched},indent=2)+"\n")
    print(dict(matched))


if __name__=="__main__":
    main()
