import unittest

import numpy as np

from metric_world import NO_SHAPED_ROOF, paint_building, roof_cap, shaped_roof, shaped_roof_tops


def footprint():
    mask = np.zeros((16, 16), bool)
    mask[4:10, 2:14] = True
    wall = mask.copy()
    wall[5:9, 3:13] = False
    return mask, wall


class RoofColourCapTests(unittest.TestCase):
    def test_flat_roof_cap_is_the_flat_top_row(self):
        mask, _ = footprint()
        yy = np.arange(96, 128)[:, None, None]
        selected = np.ones((32, 16, 16), bool) & mask[None]
        none = np.full((16, 16), NO_SHAPED_ROOF, np.int64)
        expected = selected & (yy == 111)
        np.testing.assert_array_equal(roof_cap(selected, yy, none, 111), expected)

    def test_roof_colour_follows_the_sloped_roof_line(self):
        mask, _ = footprint()
        roof_y, floor = shaped_roof(mask, {'roof:shape': 'gabled', 'roof:height': '4'}, 100.0, 0, 12.0, 100, 111)
        building = {'low': 100, 'high': 111, 'block': 9, 'roof_block': 10,
                    'mask': mask, 'roof_y': roof_y, 'roof_floor': floor}
        _, wall = footprint()
        volume = np.zeros((32, 16, 16), np.uint8)
        paint_building(volume, np.full((16, 16), 100), 96, building, wall, mask, (roof_y, floor))
        yy = np.arange(96, 128)[:, None, None]
        selected = (volume != 0) & mask[None]
        shaped = shaped_roof_tops([building], slice(0, 16), slice(0, 16))
        cap = roof_cap(selected, yy, shaped, 111)
        # One roof cell per column, at that column's roof line, not at the flat ridge height.
        self.assertTrue((cap.sum(axis=0)[mask] == 1).all())
        cap_y = 96 + np.argmax(cap, axis=0)
        np.testing.assert_array_equal(cap_y[mask], roof_y[mask])
        self.assertLess(int(roof_y[4, 8]), 111)  # the eave side really is lower than the ridge
        self.assertFalse(cap[111 - 96][mask & (roof_y < 111)].any())

    def test_negative_roof_lines_are_not_mistaken_for_no_roof(self):
        mask, _ = footprint()
        building = {'mask': mask, 'roof_y': np.full((16, 16), -5, np.int64)}
        shaped = shaped_roof_tops([building], slice(0, 16), slice(0, 16))
        self.assertTrue((shaped[mask] == -5).all())
        self.assertTrue((shaped[~mask] == NO_SHAPED_ROOF).all())


if __name__ == '__main__':
    unittest.main()
