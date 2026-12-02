"""Combine Mapo-gu GLB tiles into a CARLA 0.9.15 Unreal import package."""

import argparse
import errno
import json
import os
from pathlib import Path
import shutil
import sys

import bpy
from mathutils import Vector


CLASS_TAGS = {
    "Ground": "Terrain_Ground", "Water": "Terrain_Water", "Vegetation": "Grass_Park",
    "Road": "Road_Road", "RoadLine": "Road_Marking", "Sidewalk": "Road_Sidewalk",
    "CenterLineYellow": "Road_Marking_Yellow",
    "Crosswalk": "Road_Marking", "Rail": "Terrain_Rail", "Buildings": "Sangam_Building",
    "Trees": "Grass_Tree", "Poles": "Sangam_Pole", "MunicipalMounts": "Sangam_Pole",
    "MunicipalPedestrianSignals": "Sangam_Pole",
}


def load_tiles(folder, manifest, include_preview_models=False):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    layers = set()
    for index,tile in enumerate(manifest["tiles"]):
        before = {item.as_pointer() for item in bpy.data.objects}
        bpy.ops.import_scene.gltf(filepath=str(folder / tile["path"]))
        for item in bpy.data.objects:
            if item.as_pointer() in before or item.type != "MESH":
                continue
            label = item.get("semantic_class")
            if label != "TrafficLight" and label not in CLASS_TAGS:
                raise ValueError(f"Missing or unknown mesh class {label!r}.")
            if label == "TrafficLight" and not include_preview_models:
                bpy.data.objects.remove(item, do_unlink=True)
                continue
            item.name = f"SM_{CLASS_TAGS.get(label,label)}_MapoGu_{index:03}"
            layers.add(label)
    if not {"Road","Ground","Buildings"} <= layers:
        raise ValueError("The district is missing essential mesh classes.")
    return sorted(layers)


def overview(scene, tiles, output):
    west=min(row["bounds_m"][0] for row in tiles)
    south=min(row["bounds_m"][1] for row in tiles)
    east=max(row["bounds_m"][2] for row in tiles)
    north=max(row["bounds_m"][3] for row in tiles)
    center=Vector(((east+west)/2,(north+south)/2,0))
    width,depth=east-west,north-south
    width=max(width,depth)
    camera_data=bpy.data.cameras.new("District overview")
    camera=bpy.data.objects.new("District overview",camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location=center+Vector((width*.18,-width*.57,width*.80))
    camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
    camera_data.type="ORTHO"
    camera_data.ortho_scale=width*1.10
    camera_data.clip_end=width*5
    scene.camera=camera

    sunlight=bpy.data.lights.new("Afternoon","SUN")
    sunlight.energy=2.
    sun=bpy.data.objects.new("Afternoon",sunlight)
    bpy.context.collection.objects.link(sun)
    sun.rotation_euler=(.45,-.38,-.2)
    scene.world.use_nodes=True
    background=scene.world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value=(.70,.78,.88,1)
    background.inputs["Strength"].default_value=.65
    scene.render.engine="CYCLES"
    scene.cycles.device="CPU"
    scene.cycles.samples=6
    scene.cycles.use_denoising=False
    scene.render.resolution_x=1420
    scene.render.resolution_y=940
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    scene.render.filepath=str(output)
    bpy.ops.render.render(write_still=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--preview",action="store_true")
    parser.add_argument("--preview-only",action="store_true")
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    if args.output.exists():
        parser.error("Choose a new output directory.")
    manifest=json.loads((args.district/"manifest.json").read_text())
    args.output.mkdir(parents=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC"
    scene["Attribution"]="Map geometry © OpenStreetMap contributors, ODbL. Optional fixtures from Seoul Open Data Plaza."
    layers=load_tiles(args.district,manifest,include_preview_models=args.preview_only)
    if not args.preview_only:
        target=args.output/"MapoGu.fbx"
        bpy.ops.export_scene.fbx(filepath=str(target),object_types={"MESH"},axis_forward="-Y",axis_up="Z",
                                 apply_scale_options="FBX_SCALE_UNITS",add_leaf_bones=False,use_custom_props=True)
        source, final = args.district/manifest["opendrive"], args.output/"MapoGu.xodr"
        try:
            os.link(source,final)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            shutil.copyfile(source,final)
        payload={"maps":[{"name":"MapoGu","source":"MapoGu.fbx","xodr":"MapoGu.xodr","use_carla_materials":False}],"props":[]}
        (args.output/"MapoGu.json").write_text(json.dumps(payload,indent=2)+"\n")
    if args.preview or args.preview_only:
        overview(scene,manifest["tiles"],args.output/"overview.png")
    print(f"Mapo-gu layers {layers}",flush=True)


if __name__=="__main__":
    main()
