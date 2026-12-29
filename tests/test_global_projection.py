"""The one Earth grid: a global address is one place, and neighbours on Earth are neighbours in the save."""
import math
from pathlib import Path
import random
import sys
import unittest

import numpy as np
from pyproj import Geod, Proj

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import global_projection as grid  # noqa: E402

GEOD = Geod(ellps='WGS84')
WORLD_LIMIT = 29_999_984
CITIES = {'Chicago': (-87.63, 41.88), 'Mexico City': (-99.145, 19.436), 'London': (-0.1276, 51.5072),
          'Tokyo': (139.6917, 35.6895), 'Sydney': (151.2093, -33.8688), 'Sao Paulo': (-46.6333, -23.5505),
          'Johannesburg': (28.0473, -26.2041), 'Singapore': (103.8198, 1.3521), 'McMurdo': (166.67, -77.85)}


def sphere(count, seed=1):
    rng = random.Random(seed)
    return [(rng.uniform(-180, 180), math.degrees(math.asin(rng.uniform(-1, 1)))) for _ in range(count)]


class GridTests(unittest.TestCase):
    def test_every_place_is_in_exactly_one_lobe(self):
        lon, lat = np.array(sphere(20000)).T
        self.assertTrue((sum(grid.in_lobe(lobe, lon, lat).astype(int) for lobe in grid.LOBES) == 1).all())
        self.assertAlmostEqual(sum(grid._region(lobe).area for lobe in grid.LOBES), 360 * 180, places=6)

    def test_an_address_is_one_place_on_earth(self):
        for lon, lat in sphere(2000):
            x, z = grid.block_at(lon, lat)
            self.assertLess(max(abs(x), abs(z)), WORLD_LIMIT)
            self.assertEqual(grid.lobe_at(x, z), grid.lobe_of(lon, lat))
            back_lon, back_lat, owned = grid.place_at(x, z)
            self.assertTrue(owned)
            self.assertLess(GEOD.inv(lon, lat, float(back_lon), float(back_lat))[2], 1e-3)
        rectangles = [pages for _, _, pages in grid.LOBES.values()]
        for i, a in enumerate(rectangles):
            for b in rectangles[i + 1:]:
                self.assertTrue(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

    def test_two_metres_across_a_page_edge_is_two_blocks_in_all_four_directions(self):
        for name, place in CITIES.items():
            page, scale = grid.address_for(*place), grid.page_manifest(grid.address_for(*place))['projection']['blocks_per_metre']
            x, z = (page.x + 0.5) * grid.PAGE_M, (page.z + 0.5) * grid.PAGE_M
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                edge = x + dx * grid.PAGE_M / 2, z + dz * grid.PAGE_M / 2
                a = tuple(map(float, grid.place_at(edge[0] - dx, edge[1] - dz)[:2]))
                b = tuple(map(float, grid.place_at(edge[0] + dx, edge[1] + dz)[:2]))
                self.assertEqual(grid.address_for(*a), page)
                self.assertEqual(grid.address_for(*b), grid.PageAddress(page.x + dx, page.z + dz))
                self.assertAlmostEqual(GEOD.inv(*a, *b)[2] * scale, 2, delta=0.01, msg=name)

    def test_a_metre_is_about_a_block_and_squares_stay_square(self):
        for name, place in CITIES.items():
            factors = Proj(grid.lobe_crs(grid.lobe_of(*place))).get_factors(*place)
            self.assertLess(abs(factors.meridional_scale - 1), 0.15, name)
            self.assertAlmostEqual(factors.meridional_scale, factors.parallel_scale, places=6)
            self.assertAlmostEqual(factors.angular_distortion, 0, places=4)

    def test_lobes_meet_in_water(self):
        # Both banks of the canals and straits the cuts run through.
        for a, b, lobes in (((32.25, 30.70), (32.45, 30.70), ('africa', 'eurasia')),
                            ((-79.95, 9.10), (-79.52, 8.98), ('north-america', 'south-america')),
                            ((-5.35, 36.14), (-5.32, 35.89), ('eurasia', 'africa')),
                            ((103.82, 1.35), (104.03, 1.13), ('eurasia', 'oceania')),
                            ((-169.06, 65.78), (-168.92, 65.755), ('eurasia', 'north-america'))):
            self.assertEqual((grid.lobe_of(*a), grid.lobe_of(*b)), lobes)

    def test_between_lobes_there_is_nothing(self):
        self.assertIsNone(grid.lobe_at(-29_000_000, 29_000_000))
        self.assertFalse(grid.page_exists(grid.PageAddress(-1800, 1800)))
        corner = grid.LOBES['eurasia'][2]
        self.assertFalse(grid.page_exists(grid.PageAddress(corner[0], corner[1])))

    def test_a_page_across_the_antimeridian_says_so(self):
        self.assertTrue(grid.crosses_antimeridian(grid.page_geographic_bounds(grid.address_for(179.999, 66.5))))
        self.assertFalse(grid.crosses_antimeridian(grid.page_geographic_bounds(grid.address_for(*CITIES['Tokyo']))))

    def test_invalid_places_are_refused(self):
        for place in ((float('nan'), 0), (0, 91)):
            with self.assertRaises(ValueError):
                grid.block_at(*place)


if __name__ == '__main__':
    unittest.main()
