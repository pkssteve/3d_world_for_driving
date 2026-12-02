"""Stage a matched map and collision mesh for CARLA 0.9.15's Unreal importer."""

import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mesh', type=Path, required=True)
    parser.add_argument('--xodr', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Use a new output directory for the Unreal import package.')
    if args.mesh.suffix.lower() != '.fbx' or args.mesh.stat().st_size == 0:
        parser.error('Provide the exported FBX mesh.')
    if not ET.parse(args.xodr).getroot().findall('road'):
        parser.error('The OpenDRIVE map contains no road.')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as tempdir:
        temp = Path(tempdir) / 'SangamDMC'
        temp.mkdir()
        copyfile(args.mesh, temp / 'SangamDMC.fbx')
        copyfile(args.xodr, temp / 'SangamDMC.xodr')
        manifest = {'maps': [{'name': 'SangamDMC', 'source': 'SangamDMC.fbx', 'xodr': 'SangamDMC.xodr',
                              'use_carla_materials': False}], 'props': []}
        (temp / 'SangamDMC.json').write_text(json.dumps(manifest, indent=2) + '\n')
        temp.rename(args.output)


if __name__ == '__main__':
    main()
