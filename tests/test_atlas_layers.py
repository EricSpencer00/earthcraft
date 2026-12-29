"""The layers datapack: raised dimensions in the one save and the overworld <-> layer transfer (offline)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_layers  # noqa: E402


def plan(x, z, layer):
    return {'atlas': {'page_id': f'ec2/x{x}/z{z}', 'x': x, 'z': z}, 'layer': {'index': layer}}


class AtlasLayersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.height = root / 'earthcraft_height'
        (self.height / 'data/minecraft/dimension_type').mkdir(parents=True)
        (self.height / 'pack.mcmeta').write_text(json.dumps({'pack': {'pack_format': 88, 'description': 'h'}}))
        (self.height / 'data/minecraft/dimension_type/overworld.json').write_text(
            json.dumps({'min_y': -2032, 'height': 4064, 'logical_height': 4064, 'has_skylight': True}))
        self.out = root / 'earthcraft_layers'

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_raised_pages_get_a_transfer(self):
        plans = [plan(-1015, -460, 1), plan(-1015, -459, 2), plan(0, 0, 0)]
        receipt = atlas_layers.write_datapack(self.height, plans, self.out)
        self.assertEqual((receipt['raised_pages'], receipt['layers']), (2, [1, 2]))
        tick = (self.out / 'data/earthcraft/function/layers/tick.mcfunction').read_text().splitlines()
        self.assertFalse(any('x=0,z=0' in line for line in tick))
        # Layer 1 keeps the height in metres where it can: overworld y 2000 is layer-1 y -48.
        self.assertIn('execute in minecraft:overworld as @a[x=-16629760,z=-7536640,dx=16383,dz=16383,y=17,dy=2013] '
                      'at @s in earthcraft:layer_1 run tp @s ~ ~-2048 ~', tick)
        # Layer 2 starts above the overworld's top, so arrivals land on the ground.
        self.assertFalse(any('layer_2 run tp' in line for line in tick))
        self.assertTrue(any('earthcraft:layer_2 run spreadplayers' in line for line in tick))
        # Tags are set after every move in, before anyone is sent back down.
        first_tag = next(i for i, line in enumerate(tick) if line.startswith('tag @a remove'))
        self.assertTrue(all('minecraft:overworld as' in line for line in tick[:first_tag]))
        self.assertTrue(any('in earthcraft:layer_1 as @a[distance=0..,tag=!' in line and 'tp @s ~ ~2048 ~' in line
                            for line in tick[first_tag:]))

    def test_layers_share_the_saves_overworld_type_and_hold_no_sea(self):
        atlas_layers.write_datapack(self.height, [], self.out)
        kind = json.loads((self.out / 'data/earthcraft/dimension_type/layer.json').read_text())
        self.assertEqual((kind['min_y'], kind['height']), (-2032, 4064))
        for layer in range(1, 5):
            dimension = json.loads((self.out / f'data/earthcraft/dimension/layer_{layer}.json').read_text())
            self.assertEqual(dimension['type'], 'earthcraft:layer')
            self.assertEqual(dimension['generator']['settings']['layers'], [{'block': 'minecraft:air', 'height': 1}])
        tags = json.loads((self.out / 'data/minecraft/tags/function/tick.json').read_text())
        self.assertEqual(tags['values'], ['earthcraft:layers/tick'])

    def test_each_game_version_keeps_its_own_dimension_type(self):
        overlay = self.height / 'overlay_newer/data/minecraft/dimension_type'
        overlay.mkdir(parents=True)
        (overlay / 'overworld.json').write_text(json.dumps({'min_y': -2032, 'height': 4064, 'attributes': {}}))
        atlas_layers.write_datapack(self.height, [], self.out)
        base = json.loads((self.out / 'data/earthcraft/dimension_type/layer.json').read_text())
        newer = json.loads((self.out / 'overlay_newer/data/earthcraft/dimension_type/layer.json').read_text())
        self.assertNotIn('attributes', base)
        self.assertIn('attributes', newer)

    def test_a_save_with_another_height_is_refused(self):
        (self.height / 'data/minecraft/dimension_type/overworld.json').write_text(
            json.dumps({'min_y': -64, 'height': 384}))
        with self.assertRaises(ValueError):
            atlas_layers.write_datapack(self.height, [], self.out)


if __name__ == '__main__':
    unittest.main()
