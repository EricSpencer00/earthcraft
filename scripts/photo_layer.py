"""Turn a photoscan export (one building measured from open photos) into a street-detail layer.

    PYTHONPATH=scripts python scripts/photo_layer.py --export EXPORT --regions COPY/region \\
        --frame frame.json --out detail/photos
    PYTHONPATH=scripts python scripts/detail_apply.py --regions COPY/region --layer detail/photos --out STAGED/region

photoscan (https://github.com/EricSpencer00/photoscan) anchors photos of one building to LiDAR and
exports one-metre voxels with block colours. It must be given this world's frame first
(``photoscan lidar --frame``), so an export cell is a block here and nothing is resampled.

The scan keeps priority over photos. A photo voxel on, or one block from, a scanned wall only
colours that wall, and only while the wall is still the generic block. A photo voxel becomes a new
block only where the world has no structure within one block. An export is refused when its anchor
to the LiDAR is poor, its heading was not confirmed by the photos' geotags, or a photo has no
credit. This script reads region copies and writes a layer; it never changes a world.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from pyproj import CRS

from detail_context import GROUND_BLOCKS, WATER
from detail_guard import WriteGuard
from detail_layer import LayerBuilder
from detail_render import load_window
from regional_facades import GENERATED_WALL, ROADS

SCHEMA = 'photoscan-export-v1'
MAX_ACCURACY_M, MAX_COVERAGE_M, MAX_HEADING_DEG = 1.5, 2.5, 45  # photoscan's own gate for using an anchor
MAX_VOXELS = 500_000
NEIGHBOURS = sorted(((x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)),
                    key=lambda d: sum(map(abs, d)))  # the cell itself first, then faces, edges, corners


def offset(grid, frame):
    """Whole blocks from export cells to world blocks, or ValueError when the grids do not coincide."""
    if not CRS.from_user_input(grid['crs']).equals(CRS.from_user_input(frame['crs'])):
        raise ValueError('Export uses another CRS; run photoscan with --frame for this world')
    if grid['cell'] != 1 or grid.get('y_round', 'floor') != 'floor':
        raise ValueError('Export cells are not one-metre blocks with floored heights')
    if abs(grid['y_offset'] - frame['vertical_offset_m']) > 1e-6:
        raise ValueError('Export uses another vertical offset')
    dx, dz = grid['west'] - frame['west'], frame['north'] - grid['north']
    if abs(dx - round(dx)) > 1e-6 or abs(dz - round(dz)) > 1e-6:
        raise ValueError('Export cells do not line up with whole blocks')
    return int(round(dx)), int(round(dz))


def admit(manifest):
    """The anchor receipt of an export good enough to use; ValueError otherwise."""
    if manifest.get('schema') != SCHEMA:
        raise ValueError(f'Not a {SCHEMA} export')
    anchor = manifest.get('reconstruction', {}).get('anchor', {})
    receipt = {key: anchor.get(key) for key in ('accuracy_median_m', 'coverage_median_m', 'heading_vs_geotags_deg')}
    for (key, value), limit in zip(receipt.items(), (MAX_ACCURACY_M, MAX_COVERAGE_M, MAX_HEADING_DEG)):
        if value is None or not value <= limit:
            raise ValueError(f'Export refused: {key} is {value}, limit {limit}')
    credits = manifest.get('attribution') or []
    if not credits or any('licence unknown' in c or 'by unknown' in c for c in credits):
        raise ValueError('Export refused: every photo needs an author and a licence')
    return receipt


def build(export, regions, frame):
    """(LayerBuilder, report) for one export against the current blocks of region copies."""
    export = Path(export)
    raw = (export / 'manifest.json').read_bytes()
    manifest = json.loads(raw)
    receipt = admit(manifest)
    dx, dz = offset(manifest['grid'], frame)
    with np.load(export / 'voxels.npz', allow_pickle=False) as arrays:
        cells, blocks, confidence = arrays['cells'].astype(int), arrays['block'], arrays['confidence']
    if not 0 < len(cells) <= MAX_VOXELS:
        raise ValueError(f'Export holds {len(cells)} voxels, limit {MAX_VOXELS}')
    cells = cells + [dx, 0, dz]
    lo, hi = cells.min(0) - 1, cells.max(0) + 2
    volume, names = load_window(regions, (lo[0], lo[2], hi[0], hi[2]), int(lo[1]), int(hi[1]))
    bare = [name.split('[', 1)[0] for name in names]
    air = np.array([name in ('minecraft:air', 'minecraft:cave_air', 'minecraft:void_air') for name in bare])
    ground = np.array([name in GROUND_BLOCKS | WATER | ROADS for name in bare])
    wall = np.array([name == GENERATED_WALL for name in bare])
    layer = LayerBuilder('photos', frame, 'One building measured from open photos (photoscan)')
    shared = {'dataset': 'photoscan export', 'license': 'Per photo, listed in photos', 'evidence': 'observed',
              'photos': manifest['attribution'], 'export_manifest_sha256': hashlib.sha256(raw).hexdigest(),
              'voxels_sha256': hashlib.sha256((export / 'voxels.npz').read_bytes()).hexdigest()}
    colour, geometry = layer.source('photo_colour', **shared), layer.source('photo_geometry', **shared)
    kept = 0
    for i in np.argsort(-confidence, kind='stable'):  # the surest voxel colours a wall several map to
        cell = cells[i]
        near = [(cell + d, volume[tuple((cell + d - lo)[[2, 0, 1]])]) for d in NEIGHBOURS]
        own = near[0][1]
        structure = [(at, k) for at, k in near if not air[k] and not ground[k]]
        if structure:
            target = next(((at, k) for at, k in structure if wall[k]), None)
            if target is None or blocks[i] == GENERATED_WALL:
                kept += 1
            else:
                layer.add(target[0][0], target[0][1], target[0][2], str(blocks[i]), colour, expect=names[target[1]])
        elif air[own]:
            layer.add(cell[0], cell[1], cell[2], str(blocks[i]), geometry)
        else:
            kept += 1
    return layer, {'voxels': len(cells), 'edits': layer.counts_by_kind(), 'kept_world_block': kept, 'anchor': receipt}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--export', type=Path, required=True, help='photoscan export directory')
    p.add_argument('--regions', type=Path, required=True, help='Directory of COPIED r.X.Z.mca files (read only)')
    p.add_argument('--frame', type=Path, required=True, help='JSON with crs, west, north, vertical_offset_m')
    p.add_argument('--out', type=Path, required=True, help='New layer directory')
    p.add_argument('--max-bytes', type=int, default=50 * 10**6)
    p.add_argument('--free-floor', type=int, default=15 * 2**30)
    a = p.parse_args()
    layer, report = build(a.export, a.regions, json.loads(a.frame.read_text()))
    layer.write(a.out, WriteGuard(a.out, a.max_bytes, a.free_floor), {'report': report})
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
