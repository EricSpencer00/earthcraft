import unittest

import numpy as np

from roof_shapes import SHAPES, roof_tops


def rect(h, w):
    m = np.zeros((h + 4, w + 4), dtype=bool)
    m[2:2 + h, 2:2 + w] = True
    return m


class RoofShapesTest(unittest.TestCase):
    def test_flat_and_unknown_are_one_height(self):
        m = rect(8, 8)
        for shape in ('flat', 'mansard', 'unknown', None):
            tops = roof_tops(m, shape, 6.0)
            self.assertTrue(np.allclose(tops[m], 6.0), shape)
            self.assertTrue(np.isnan(tops[~m]).all(), shape)

    def test_empty_footprint_is_all_nan(self):
        tops = roof_tops(np.zeros((5, 5), bool), 'pyramidal', 9.0)
        self.assertTrue(np.isnan(tops).all())

    def test_pyramidal_peaks_at_the_centre(self):
        m = rect(9, 9)
        tops = roof_tops(m, 'pyramidal', 8.0)
        self.assertAlmostEqual(tops[6, 6], 8.0)
        self.assertLess(tops[2, 2], tops[6, 6])
        self.assertTrue((tops[m] <= 8.0 + 1e-9).all())

    def test_gabled_ridge_runs_along_the_longer_side(self):
        m = rect(6, 30)  # 6 tall, 30 wide: ridge along x, slope across y
        tops = roof_tops(m, 'gabled', 5.0)
        self.assertAlmostEqual(tops[4, 15], 5.0)  # a ridge row at the centre
        self.assertEqual(tops[4, 10], tops[4, 20])  # constant along the ridge
        self.assertLess(tops[2, 15], tops[4, 15])  # falls toward the eaves

    def test_hipped_stops_sloping_at_half_the_short_side(self):
        m = rect(6, 30)
        tops = roof_tops(m, 'hipped', 4.0)
        self.assertAlmostEqual(tops[4, 15], 4.0)
        self.assertAlmostEqual(tops[4, 10], 4.0)  # flat ridge along the long axis

    def test_dome_is_round_and_bounded(self):
        m = rect(11, 11)
        tops = roof_tops(m, 'dome', 10.0)
        self.assertAlmostEqual(tops[7, 7], 10.0)
        self.assertTrue((tops[m] >= 0).all() and (tops[m] <= 10.0 + 1e-9).all())
        self.assertLess(tops[2, 2], tops[7, 7])

    def test_known_shapes_listed(self):
        self.assertEqual(SHAPES, ('flat', 'gabled', 'hipped', 'pyramidal', 'dome'))


if __name__ == '__main__':
    unittest.main()
