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


class SparseColumnTest(unittest.TestCase):
    def _footprint(self):
        fp = np.zeros((12, 12), dtype=bool)
        fp[1:11, 1:11] = True
        return fp

    def test_ferris_wheel_columns_are_sparse(self):
        # Two legs and a ring of cells reaching 60 m; the rest of the footprint is open ground.
        fp = self._footprint()
        h = np.zeros((12, 12))
        h[2:10, 2] = 60.0      # left leg
        h[2:10, 9] = 60.0      # right leg
        h[2, 2:10] = 60.0      # top of the ring
        self.assertTrue(bd.sparse_column(h, fp))

    def test_solid_building_is_not_sparse(self):
        fp = self._footprint()
        h = np.where(fp, 12.0, 0.0)
        self.assertFalse(bd.sparse_column(h, fp))

    def test_a_single_tall_scan_cell_is_not_a_structure(self):
        fp = self._footprint()
        h = np.zeros((12, 12))
        h[5, 5] = 30.0
        self.assertFalse(bd.sparse_column(h, fp))

    def test_low_structures_are_not_sparse(self):
        fp = self._footprint()
        h = np.zeros((12, 12))
        h[2:10, 2] = 5.0       # under min_height everywhere
        self.assertFalse(bd.sparse_column(h, fp))

    def test_empty_footprint_is_not_sparse(self):
        self.assertFalse(bd.sparse_column(np.full((12, 12), 60.0), np.zeros((12, 12), dtype=bool)))

    def test_nan_cells_count_as_open_air(self):
        # Scan misses (NaN) over most of the footprint are open air, not missing roof: still sparse.
        fp = self._footprint()
        h = np.full((12, 12), np.nan)
        h[2:10, 2] = 60.0
        h[2:10, 9] = 60.0
        h[2, 2:10] = 60.0
        self.assertTrue(bd.sparse_column(h, fp))


class SparseUntaggedRegularizeTest(unittest.TestCase):
    def _run(self, height_above_ground, switch):
        world = _world(H=80, top=70)
        mask = np.zeros((16, 16), bool)
        mask[2:14, 2:14] = True
        # Put a few tall scan cells in an otherwise open footprint: a wheel-like column.
        world['vol'][:, :, :] = 0
        for r in range(2, 14):
            world['vol'][r, 2, 3:63] = 1
        world['vol'][2, 2:14, 60] = 1
        footprint = {'id': 'way/2', 'geom': box(0, 0, 1, 1), 'tags': {'building': 'yes'}, 'source': 'osm'}
        protect = np.zeros((16, 16), bool)
        old = os.environ.get('EARTHCRAFT_SPARSE_OPEN')
        try:
            if switch is None:
                os.environ.pop('EARTHCRAFT_SPARSE_OPEN', None)
            else:
                os.environ['EARTHCRAFT_SPARSE_OPEN'] = switch
            return bd.regularize(world, [footprint], _Tile(mask), (0, 0, 100, 100), protect)
        finally:
            if old is None:
                os.environ.pop('EARTHCRAFT_SPARSE_OPEN', None)
            else:
                os.environ['EARTHCRAFT_SPARSE_OPEN'] = old

    def test_switch_off_keeps_the_solid_shell_path(self):
        edits, report = self._run(None, None)
        self.assertNotIn('skipped_sparse_column', report)

    def test_switch_on_routes_sparse_untagged_footprint_to_open_path(self):
        edits, report = self._run(None, '1')
        self.assertEqual(edits, [])
        self.assertEqual(report['skipped_sparse_column'], 1)
        self.assertEqual(report['regularized'], 0)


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
