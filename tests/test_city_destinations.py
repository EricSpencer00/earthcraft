"""Cities report the Chicago metric tile that holds them and whether that tile is published."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import progress_snapshot as snapshot  # noqa: E402


class CityDestinationsTest(unittest.TestCase):
    def setUp(self):
        self.frame = json.loads((ROOT / 'configs' / 'world-frame.json').read_text())

    def test_frame_tiles_match_the_site_frame(self):
        # Chicago's origin is block (32, 33) in the frame, so it sits in tile 0_0.
        self.assertEqual(snapshot._frame_tile(self.frame, -87.62443, 41.8972), '0_0')
        # Elmhurst is block (-26182.7, -267.9): tile -52_-1, as in configs/cities.json.
        self.assertEqual(snapshot._frame_tile(self.frame, -87.9403418, 41.8994745), '-52_-1')
        # Loyola is block (-2747.7, -11299.1): tile -6_-23.
        self.assertEqual(snapshot._frame_tile(self.frame, -87.65798, 41.99922), '-6_-23')
        # Paris is far outside the frame.
        self.assertIsNone(snapshot._frame_tile(self.frame, 2.3522, 48.8566))

    def test_published_flag_follows_the_dataset(self):
        cities = {c['id']: c for c in snapshot._city_destinations(ROOT, {}, {'0_0', '-52_-1'})}
        self.assertTrue(cities['elmhurst-il']['frame_tile_published'])
        self.assertTrue(cities['chicago-il']['frame_tile_published'])
        self.assertFalse(cities['loyola-chicago']['frame_tile_published'])
        self.assertEqual(cities['elmhurst-il']['frame_tile_id'], '-52_-1')

    def test_unknown_dataset_gives_no_claim(self):
        cities = {c['id']: c for c in snapshot._city_destinations(ROOT, {}, None)}
        self.assertIsNone(cities['elmhurst-il']['frame_tile_published'])
        self.assertEqual(cities['elmhurst-il']['frame_tile_id'], '-52_-1')


if __name__ == '__main__':
    unittest.main()
