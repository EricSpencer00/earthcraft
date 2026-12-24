"""photoscan export -> detail layer, checked on the real saved chunks around the Chicago Water Tower."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import photo_layer
from detail_apply import apply
from detail_guard import WriteGuard
from detail_render import load_window

FIXTURE = Path(__file__).resolve().parent / 'fixtures/anvil/water-tower-r.0.0.region'
CRS = '+proj=tmerc +lat_0=41.8972 +lon_0=-87.62443 +k=1 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs'
FRAME = {'crs': CRS, 'west': -32, 'north': 33, 'vertical_offset_m': -116}
WALL = 'minecraft:stone_bricks'


def block(regions, x, y, z):
    volume, names = load_window(regions, (x, z, x + 1, z + 1), y, y + 1)
    return names[volume[0, 0, 0]]


class PhotoLayerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.regions = self.root / 'region'
        self.regions.mkdir()
        shutil.copy(FIXTURE, self.regions / 'r.0.0.mca')
        volume, names = load_window(self.regions, (16, 16, 64, 64), 64, 120)
        z, x, y = np.argwhere(volume == names.index(WALL))[0]
        self.wall = (int(x) + 16, int(y) + 64, int(z) + 16)

    def export(self, cells, blocks, confidence=None, grid=None, **changes):
        """An export whose grid starts 10 blocks east and 10 south of the frame's origin."""
        out = self.root / 'export'
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        np.savez_compressed(out / 'voxels.npz', cells=np.array(cells) - [10, 0, 10], block=np.array(blocks),
                            confidence=np.array(confidence or [0.9] * len(cells)))
        manifest = {'schema': 'photoscan-export-v1', 'attribution': ['"Tower" by A. Person, CC BY 4.0, https://example.org/1'],
                    'grid': {'crs': CRS, 'west': -22.0, 'north': 23.0, 'width': 64, 'depth': 64, 'cell': 1.0,
                             'y_offset': -116.0, 'y_round': 'floor', **(grid or {})},
                    'reconstruction': {'anchor': {'accuracy_median_m': 0.4, 'coverage_median_m': 0.9,
                                                  'heading_vs_geotags_deg': 6.0}}}
        manifest.update(changes)
        (out / 'manifest.json').write_text(json.dumps(manifest))
        return out

    def test_photo_colours_the_scanned_wall_and_adds_only_what_the_scan_lacks(self):
        x, y, z = self.wall
        far = (50, 100, 50)
        export = self.export([(x, y, z), far], ['minecraft:sandstone', 'minecraft:bricks'])
        layer, report = photo_layer.build(export, self.regions, FRAME)
        self.assertEqual(report['edits'], {'photo_colour': 1, 'photo_geometry': 1})
        layer.write(self.root / 'layer', WriteGuard(self.root / 'layer', 10**6, 0))
        receipt = apply(self.regions, [self.root / 'layer'], self.root / 'out', WriteGuard(self.root / 'out', 10**7, 0))
        self.assertEqual((receipt['totals']['applied'], receipt['totals']['precondition_failed']), (2, 0))
        self.assertEqual(block(self.root / 'out', x, y, z), 'minecraft:sandstone')
        self.assertEqual(block(self.root / 'out', *far), 'minecraft:bricks')
        source = json.loads((self.root / 'layer/manifest.json').read_text())['sources'][0]
        self.assertIn('CC BY 4.0', source['photos'][0])

    def test_a_voxel_beside_a_wall_colours_it_and_the_surest_voxel_wins(self):
        volume, names = load_window(self.regions, (16, 16, 64, 64), 64, 125)
        solid = volume != 0
        top = np.argwhere(solid & (volume == names.index(WALL)))
        z, x, y = top[top[:, 2].argmax()]
        x, y, z = int(x) + 16, int(y) + 64, int(z) + 16
        export = self.export([(x, y, z), (x, y + 1, z)], ['minecraft:sandstone', 'minecraft:bricks'], [0.7, 0.95])
        layer, report = photo_layer.build(export, self.regions, FRAME)
        self.assertEqual(report['edits'], {'photo_colour': 1})
        self.assertEqual(layer.get(x, y, z), 'minecraft:bricks')

    def test_ground_is_left_alone(self):
        volume, names = load_window(self.regions, (60, 60, 61, 61), 60, 70)
        surface = 60 + int(np.flatnonzero(volume[0, 0])[-1])
        layer, report = photo_layer.build(self.export([(60, surface, 60)], ['minecraft:bricks']), self.regions, FRAME)
        self.assertEqual((report['edits'], report['kept_world_block']), ({}, 1))

    def test_refuses_grids_that_are_not_this_worlds_blocks(self):
        for change in ({'crs': 'EPSG:32616'}, {'cell': 0.5}, {'y_offset': 0.0}, {'west': -21.5}, {'y_round': 'round'}):
            with self.subTest(change), self.assertRaises(ValueError):
                photo_layer.build(self.export([self.wall], ['minecraft:bricks'], grid=change), self.regions, FRAME)

    def test_refuses_poor_anchors_and_uncredited_photos(self):
        good = {'accuracy_median_m': 0.4, 'coverage_median_m': 0.9, 'heading_vs_geotags_deg': 6.0}
        bad = [{'schema': 'photoscan-buildings-v1'}, {'attribution': []},
               {'attribution': ['"x" by unknown, licence unknown, ']},
               *({'reconstruction': {'anchor': {**good, **c}}} for c in (
                   {'accuracy_median_m': 1.6}, {'coverage_median_m': float('nan')}, {'heading_vs_geotags_deg': None},
                   {'heading_vs_geotags_deg': 90.0}))]
        for change in bad:
            with self.subTest(change), self.assertRaises(ValueError):
                photo_layer.build(self.export([self.wall], ['minecraft:bricks'], **change), self.regions, FRAME)

    def test_command_writes_a_layer_and_leaves_the_regions_unchanged(self):
        before = (self.regions / 'r.0.0.mca').read_bytes()
        (self.root / 'frame.json').write_text(json.dumps(FRAME))
        argv = ['photo_layer.py', '--export', str(self.export([self.wall], ['minecraft:bricks'])), '--regions', str(self.regions),
                '--frame', str(self.root / 'frame.json'), '--out', str(self.root / 'layer'), '--free-floor', '0']
        with mock.patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()):
            photo_layer.main()
        manifest = json.loads((self.root / 'layer/manifest.json').read_text())
        self.assertEqual((manifest['schema'], manifest['edits']), ('earthcraft.detail-layer.v1', 1))
        self.assertEqual((self.regions / 'r.0.0.mca').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
