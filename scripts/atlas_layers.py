"""The datapack that appends high ground upward in the one save: layer dimensions and the transfer.

atlas_page.py puts a page whose ground stands too high for the overworld (y -2032..2031 at
1 block = 1 m, sea level y 0) in raised layer k: the dimension earthcraft:layer_k, with the same y
range and y = metres above sea level - 2048 k. Its region files go to dimensions/earthcraft/layer_k/
inside the same save, so there is still one save and every layer keeps one datum.

A page is a 16,384-block square of the one grid, and a raised page owns its square in every dimension. Each
tick the transfer moves a player who enters that square into the page's layer, at the same x and z,
keeping their height in metres where the layer reaches it and landing them on the ground where it
does not; a player who leaves the square goes back to the overworld the same way.

  atlas_layers.py datapack --height-pack SAVE/datapacks/earthcraft_height --plans PLAN.json... --out DIR

The dimension type copies the save's own overworld type from earthcraft_height, so every layer has
the overworld's height, sky and light. Copy DIR into SAVE/datapacks/ while Minecraft is closed.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_page  # noqa: E402
import global_projection as atlas  # noqa: E402

PACK = 'earthcraft_layers'
TAG = 'earthcraft_in_layer_page'


def raised_pages(plans):
    """[(layer, x, z)] for each raised page: its layer and the north-west block."""
    pages = {}
    for plan in plans:
        layer = plan.get('layer', {}).get('index', 0)
        if layer:
            page = plan['atlas']
            pages[page['page_id']] = (layer, page['x'] * atlas.PAGE_M, page['z'] * atlas.PAGE_M)
    return sorted(pages.values())


def transfer_commands(pages):
    """The tick function: overworld <-> layer for each raised page's square."""
    step, bottom = atlas_page.LAYER_STEP_M, atlas_page.DIMENSION_MIN_Y
    top = bottom + atlas_page.DIMENSION_HEIGHT - 2
    size = atlas.PAGE_M - 1
    full = f'y={bottom},dy={atlas_page.DIMENSION_HEIGHT - 1},dx={size},dz={size}'
    land = f'spreadplayers ~ ~ 0 1 under {top} false @s'
    lines = []
    for layer, x, z in pages:
        dimension, shift = atlas_page.layer_dimension(layer), layer * step
        # Into the page's layer. Keep the height where the layer reaches it (y - 2048 k from bottom+1 to
        # top), otherwise land on the ground; the second command only finds those the first did not move.
        low = bottom + 1 + shift
        if low <= top:
            lines.append(f'execute in minecraft:overworld as @a[x={x},z={z},dx={size},dz={size},y={low},'
                         f'dy={top - low}] at @s in {dimension} run tp @s ~ ~-{shift} ~')
        lines.append(f'execute in minecraft:overworld as @a[x={x},z={z},{full}] at @s in {dimension} run {land}')
    # Then mark who stands in a square of their own layer, and send everyone else in a layer back down.
    lines.append(f'tag @a remove {TAG}')
    for layer, x, z in pages:
        lines.append(f'execute in {atlas_page.layer_dimension(layer)} run tag @a[x={x},z={z},{full}] add {TAG}')
    for layer in sorted({layer for layer, _, _ in pages}):
        dimension, shift = atlas_page.layer_dimension(layer), layer * step
        if top - shift > bottom:
            lines.append(f'execute in {dimension} as @a[distance=0..,tag=!{TAG},y={bottom},dy={top - shift - bottom}] '
                         f'at @s in minecraft:overworld run tp @s ~ ~{shift} ~')
        lines.append(f'execute in {dimension} as @a[distance=0..,tag=!{TAG}] at @s in minecraft:overworld run {land}')
    return lines


def write_datapack(height_pack, plans, out):
    height_pack, out = Path(height_pack), Path(out)
    pages = raised_pages(plans)
    base = Path('data/minecraft/dimension_type/overworld.json')
    if not (height_pack / base).is_file():
        raise ValueError(f'No overworld dimension type in {height_pack}')
    # The base type and one per version overlay, each kept where the game version that reads it looks.
    kinds = {}
    for path in height_pack.rglob('overworld.json'):
        kind = json.loads(path.read_text())
        if (kind['min_y'], kind['height']) != (atlas_page.DIMENSION_MIN_Y, atlas_page.DIMENSION_HEIGHT):
            raise ValueError('The save\'s overworld height differs from the atlas frame')
        kinds[path.relative_to(height_pack).parents[3]] = kind
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copy2(height_pack / 'pack.mcmeta', out / 'pack.mcmeta')
    for overlay, kind in kinds.items():
        (out / overlay / 'data/earthcraft/dimension_type').mkdir(parents=True)
        (out / overlay / 'data/earthcraft/dimension_type/layer.json').write_text(json.dumps(kind, indent=1))
    data = out / 'data'
    (data / 'earthcraft/dimension').mkdir(parents=True)
    for layer in range(1, atlas_page.MAX_LAYER + 1):
        # Air everywhere: a raised layer stands above the sea and holds only the pages built in it.
        dimension = {'type': 'earthcraft:layer', 'generator': {'type': 'minecraft:flat', 'settings': {
            'biome': 'minecraft:plains', 'features': False, 'lakes': False,
            'layers': [{'block': 'minecraft:air', 'height': 1}], 'structure_overrides': []}}}
        (data / f'earthcraft/dimension/layer_{layer}.json').write_text(json.dumps(dimension, indent=1))
    (data / 'earthcraft/function/layers').mkdir(parents=True)
    (data / 'earthcraft/function/layers/tick.mcfunction').write_text('\n'.join(transfer_commands(pages)) + '\n')
    (data / 'minecraft/tags/function').mkdir(parents=True)
    (data / 'minecraft/tags/function/tick.json').write_text(json.dumps({'values': ['earthcraft:layers/tick']}))
    return {'pack': PACK, 'raised_pages': len(pages), 'layers': sorted({p[0] for p in pages})}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    pack = sub.add_parser('datapack', help='write the layers datapack from page plans')
    pack.add_argument('--height-pack', required=True, help="the save's datapacks/earthcraft_height")
    pack.add_argument('--plans', nargs='+', required=True, help='plan.json of each built page')
    pack.add_argument('--out', required=True, help=f'output folder, normally SAVE/datapacks/{PACK}')
    args = parser.parse_args(argv)
    plans = [json.loads(Path(path).read_text()) for path in args.plans]
    print(json.dumps(write_datapack(args.height_pack, plans, args.out)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
