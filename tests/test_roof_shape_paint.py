import os
import unittest
from unittest.mock import patch

import numpy as np

import metric_world
from metric_world import ROOF_SHAPES_ENV, paint_building, roof_shapes_enabled, shaped_roof


def footprint():
    mask = np.zeros((16, 16), bool)
    mask[4:10, 2:14] = True  # 6 x 12 m: the ridge of a gabled roof runs east-west
    wall = mask.copy()
    wall[5:9, 3:13] = False
    return mask, wall


def painted(building, roof=None):
    mask, wall = footprint()
    volume = np.zeros((32, 16, 16), np.uint8)
    paint_building(volume, np.full((16, 16), 100), 96, building, wall, mask, roof)
    return volume


def tops(volume, bottom=96):
    filled = volume != 0
    return np.where(filled.any(axis=0), bottom + volume.shape[0] - 1 - np.argmax(filled[::-1], axis=0), -1)


class RoofShapePaintTests(unittest.TestCase):
    building = {'low': 101, 'high': 112, 'block': 9, 'roof_block': 10}

    def test_switch_is_off_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(roof_shapes_enabled())
        with patch.dict(os.environ, {ROOF_SHAPES_ENV: '1'}):
            self.assertTrue(roof_shapes_enabled())

    def test_flat_paint_is_unchanged_without_a_roof(self):
        # The pre-change body of paint_building, inlined: walls low..high, cap at high.
        mask, wall = footprint()
        expected = np.zeros((32, 16, 16), np.uint8)
        levels = np.arange(101, 113)[:, None, None]
        expected[101 - 96:113 - 96][wall[None] & (levels > 100)] = 9
        expected[112 - 96, mask] = 10
        self.assertEqual(painted(dict(self.building)).tobytes(), expected.tobytes())
        self.assertEqual(painted(dict(self.building), None).tobytes(), expected.tobytes())

    def test_flat_and_unknown_shapes_stay_flat(self):
        mask, _ = footprint()
        for tags in ({}, {'roof:shape': 'flat'}, {'roof:shape': 'mansard'}, {'roof:shape': 'gabled', 'roof:height': '0'}):
            self.assertIsNone(shaped_roof(mask, tags, 100.4, 0, 12.0, 100, 112), tags)

    def test_gabled_roof_slopes_from_eave_to_ridge(self):
        mask, _ = footprint()
        roof_y, floor = shaped_roof(mask, {'roof:shape': 'gabled', 'roof:height': '4'}, 100.0, 0, 12.0, 100, 111)
        self.assertEqual(int(roof_y[mask].max()), 111)  # the ridge reaches the total height
        self.assertLess(int(roof_y[4, 8]), 111)  # the long eave sides sit lower
        self.assertGreaterEqual(int(roof_y[mask].min()), 107)  # never below the eave (100 + 12 - 4)
        self.assertEqual(roof_y[4, 3], roof_y[4, 10])  # constant along the ridge direction
        self.assertTrue((floor[mask] <= roof_y[mask]).all())
        volume = painted({'low': 100, 'high': 111, 'block': 9, 'roof_block': 10},
                         (roof_y, floor))
        top = tops(volume)
        np.testing.assert_array_equal(top[mask], roof_y[mask])  # the painted top is the roof line
        self.assertTrue((top[~mask] == -1).all())
        # The roof is a closed shell: every roof cell between neighbouring tops is filled.
        zs, xs = np.nonzero(mask)
        self.assertTrue((volume[floor[mask] - 96, zs, xs] == 10).all())

    def test_sloped_roof_defaults_and_caps_its_height(self):
        mask, _ = footprint()
        roof_y, _ = shaped_roof(mask, {'roof:shape': 'pyramidal'}, 100.0, 0, 12.0, 100, 111)
        self.assertGreaterEqual(int(roof_y[mask].min()), 100 + 12 - metric_world.DEFAULT_ROOF_HEIGHT_M - 1)
        roof_y, _ = shaped_roof(mask, {'roof:shape': 'hipped', 'roof:height': '40'}, 100.0, 2.0, 12.0, 102, 111)
        self.assertGreaterEqual(int(roof_y[mask].min()), 102)
        self.assertEqual(int(roof_y[mask].max()), 111)


if __name__ == '__main__':
    unittest.main()
