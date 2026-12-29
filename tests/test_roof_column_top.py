import unittest

import numpy as np

from metric_world import building_top_grid, paint_building, shaped_roof


def footprint():
    mask = np.zeros((16, 16), bool)
    mask[4:10, 2:14] = True
    wall = mask.copy()
    wall[5:9, 3:13] = False
    return mask, wall


class RoofColumnTopTests(unittest.TestCase):
    """The heightmap must name the roof that is painted: a sloped roof tops out below the flat high."""

    def setUp(self):
        self.mask, self.wall = footprint()
        self.building = {'low': 101, 'high': 112, 'block': 9, 'roof_block': 10,
                         'mask': self.mask, 'wall': self.wall}
        roof = shaped_roof(self.mask, {'roof:shape': 'gabled', 'roof:height': '4'}, 100.0, 0, 12.0, 100, 112)
        self.building['roof_y'], self.building['roof_floor'] = roof

    def test_sloped_roof_column_top_is_the_roof_not_the_flat_high(self):
        top = building_top_grid(self.building)
        self.assertEqual(top.shape, (16, 16))
        np.testing.assert_array_equal(top[self.mask], self.building['roof_y'][self.mask])
        self.assertLess(int(top[self.mask].min()), self.building['high'])

    def test_column_top_matches_the_painted_top_on_every_roof_column(self):
        volume = np.zeros((32, 16, 16), np.uint8)
        paint_building(volume, np.full((16, 16), 100), 96, self.building, self.wall, self.mask,
                       (self.building['roof_y'], self.building['roof_floor']))
        filled = volume != 0
        painted_top = np.where(filled.any(axis=0), 96 + 32 - 1 - np.argmax(filled[::-1], axis=0), -1)
        np.testing.assert_array_equal(painted_top[self.mask], building_top_grid(self.building)[self.mask])

    def test_flat_building_uses_its_high(self):
        flat = {'high': 112, 'mask': self.mask}
        np.testing.assert_array_equal(building_top_grid(flat), np.full((16, 16), 112))


if __name__ == '__main__':
    unittest.main()
