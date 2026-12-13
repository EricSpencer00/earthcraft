"""The layers datapack: raised dimensions in the one save and the overworld <-> layer transfer (offline)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_layers  # noqa: E402


def plan(page, layer, offset):
    return {'atlas': {'page_id': page, 'save_offset_blocks': offset}, 'layer': {'index': layer}}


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
        plans = [plan('ec1/b0741/c0518', 1, [18432, -36864]), plan('ec1/b0740/c0518', 2, [18432, -55296]),
                 plan('ec1/b0865/c0309', 0, [0, 0])]
        receipt = atlas_layers.write_datapack(self.height, plans, self.out)
        self.assertEqual((receipt['raised_pages'], receipt['layers']), (2, [1, 2]))
        tick = (self.out / 'data/earthcraft/function/layers/tick.mcfunction').read_text().splitlines()
        self.assertFalse(any('x=0,z=0' in line for line in tick))
        # Layer 1 keeps the height in metres where it can: overworld y 2000 is layer-1 y -48.
        self.assertIn('execute in minecraft:overworld as @a[x=18432,z=-36864,dx=18431,dz=18431,y=17,dy=2013] '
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

    def test_a_save_with_another_height_is_refused(self):
        (self.height / 'data/minecraft/dimension_type/overworld.json').write_text(
            json.dumps({'min_y': -64, 'height': 384}))
        with self.assertRaises(ValueError):
            atlas_layers.write_datapack(self.height, [], self.out)


if __name__ == '__main__':
    unittest.main()
