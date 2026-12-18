"""Open structures (Ferris wheels, towers, masts, cranes) are not regularized into closed shells."""
import os
import sys
import unittest

import numpy as np
from shapely.geometry import box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import detail_buildings as bd  # noqa: E402


class _Tile:
    """Stands in for the rasterizer: every footprint covers the same mask."""

    def __init__(self, mask):
        self.mask = mask
        self.x0 = 0
        self.z0 = 0

    def raster(self, shapes):
        return self.mask.copy()


def _world(rows=16, cols=16, H=12, ground=2, top=6):
    names = np.array(['minecraft:air', 'minecraft:stone', 'minecraft:glass'], dtype=object)
    vol = np.zeros((rows, cols, H), dtype=np.int32)
    vol[4:12, 4:12, ground + 1:top + 1] = 1  # a solid block standing on the ground
    return {'vol': vol, 'names': names, 'ylo': 0, 'ground_y': np.full((rows, cols), ground)}


class OpenStructureClassifierTest(unittest.TestCase):
    def test_tagged_open_structures(self):
        self.assertTrue(bd.open_structure({'attraction': 'big_wheel', 'building': 'yes'}))
        for kind in ('tower', 'mast', 'crane'):
            self.assertTrue(bd.open_structure({'man_made': kind, 'building': 'yes'}))

    def test_ordinary_buildings_are_not_open_structures(self):
        self.assertFalse(bd.open_structure({'building': 'yes'}))
        self.assertFalse(bd.open_structure({'building': 'apartments', 'man_made': 'works'}))
        self.assertFalse(bd.open_structure({'attraction': 'roller_coaster'}))
        self.assertFalse(bd.open_structure({}))
        self.assertFalse(bd.open_structure(None))


class RegularizeOpenStructureTest(unittest.TestCase):
    def _run(self, tags):
        world = _world()
        mask = np.zeros((16, 16), bool)
        mask[2:14, 2:14] = True
        footprint = {'id': 'way/1', 'geom': box(0, 0, 1, 1), 'tags': tags, 'source': 'osm'}
        protect = np.zeros((16, 16), bool)
        return bd.regularize(world, [footprint], _Tile(mask), (0, 0, 100, 100), protect)

    def test_ordinary_building_is_regularized(self):
        edits, report = self._run({'building': 'yes'})
        self.assertGreater(len(edits), 0)
        self.assertEqual(report['regularized'], 1)
        self.assertNotIn('skipped_open_structure', report)

    def test_big_wheel_keeps_its_scan_voxels(self):
        edits, report = self._run({'attraction': 'big_wheel', 'building': 'yes'})
        self.assertEqual(edits, [])
        self.assertEqual(report['skipped_open_structure'], 1)
        self.assertEqual(report['regularized'], 0)


if __name__ == '__main__':
    unittest.main()
