from pathlib import Path
import sys
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from point_geometry import voxelize


class PointGeometryTests(unittest.TestCase):
    def test_axes_and_under_overhang_gap_remains_empty(self):
        meta={'west':-32,'north':33,'size':64}
        cells=voxelize([[0.2,0.2,182.2],[0.2,0.2,190.2],[0.3,0.3,190.3]],meta,-116)
        np.testing.assert_array_equal(cells,[[32,66,32],[32,74,32]])
        self.assertNotIn([32,70,32],cells.tolist())

    def test_invalid_observations_fail_closed(self):
        meta={'west':-32,'north':33,'size':64}
        for points in ([[float('nan'),0,1]],[[32,0,1]],[[0,-31,1]]):
            with self.assertRaises(ValueError):voxelize(points,meta,0)

if __name__=='__main__':unittest.main()
