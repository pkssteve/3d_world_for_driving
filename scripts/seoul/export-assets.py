"""Export labeled pilot meshes to GLB and FBX with Blender."""

import argparse
import json
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector


CARLA_MESH_TAGS = {
    'Ground': 'Terrain_Ground',
    'Road': 'Road_Road',
    'RoadLine': 'Road_Marking',
    'Sidewalk': 'Road_Sidewalk',
    'Buildings': 'Sangam_Building',
    'Poles': 'Sangam_Pole',
}
UPWARD_SURFACES = {'Ground', 'Road', 'RoadLine', 'Sidewalk'}


def import_meshes(path, omitted):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for name, group in json.loads(path.read_text()).items():
        if name in omitted:
            continue
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(group['vertices'], [], group['faces'])
        mesh.validate()
        editable = bmesh.new()
        editable.from_mesh(mesh)
        bmesh.ops.remove_doubles(editable, verts=list(editable.verts), dist=.00001)
        bmesh.ops.recalc_face_normals(editable, faces=list(editable.faces))
        if name in UPWARD_SURFACES:
            editable.normal_update()
            downward = [face for face in editable.faces if face.normal.z < 0.]
            bmesh.ops.reverse_faces(editable, faces=downward)
        editable.to_mesh(mesh)
        editable.free()
        mesh.update()
        asset_name = f'SM_{CARLA_MESH_TAGS.get(name, name)}_SangamDMC'
        object_ = bpy.data.objects.new(asset_name, mesh)
        bpy.context.collection.objects.link(object_)
        object_['semantic_class'] = name
        material = bpy.data.materials.new(name)
        material.diffuse_color = (*group['color'], 1.)
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Base Color'].default_value = material.diffuse_color
        shader.inputs['Roughness'].default_value = .86
        object_.data.materials.append(material)


def render_overview(scene, target):
    sun = bpy.data.lights.new('Afternoon', type='SUN')
    sun.energy = 2.2
    light = bpy.data.objects.new('Afternoon', sun)
    bpy.context.collection.objects.link(light)
    light.rotation_euler = (.55, -.25, -.45)
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get('Background')
    background.inputs['Color'].default_value = (.55,.62,.73,1)
    background.inputs['Strength'].default_value = .40
    camera_data = bpy.data.cameras.new('District overview')
    camera = bpy.data.objects.new('District overview', camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location = (600.,-850.,860.)
    camera.rotation_euler = (Vector((0,0,10))-camera.location).to_track_quat('-Z','Y').to_euler()
    camera_data.type = 'ORTHO'
    camera_data.ortho_scale = 1575
    camera_data.clip_end = 4000
    scene.camera = camera
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 24
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 1000
    scene.render.resolution_y = 810
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(target)
    bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mesh', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--preview', action='store_true')
    parser.add_argument('--omit-class', action='append', default=[], metavar='CLASS')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene['Attribution'] = 'Road and building geometry © OpenStreetMap contributors, ODbL. Signal mount coordinates from Seoul Open Data Plaza.'
    scene['Source units and axes'] = 'Mesh positions X east, Y north, Z up in meters before export axis conversion.'
    import_meshes(args.mesh, set(args.omit_class))
    bpy.ops.export_scene.gltf(filepath=str(args.output/'SangamDMC.glb'), export_format='GLB', export_extras=True)
    bpy.ops.export_scene.fbx(filepath=str(args.output/'SangamDMC.fbx'), object_types={'MESH'},
                             axis_forward='-Y', axis_up='Z', apply_scale_options='FBX_SCALE_UNITS',
                             add_leaf_bones=False, use_custom_props=True)
    if args.preview:
        render_overview(scene, args.output/'overview.png')


if __name__ == '__main__':
    main()
