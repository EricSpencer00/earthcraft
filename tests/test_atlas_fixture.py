"""The browser's atlas fixture (tests/fixtures/atlas/points.json) still matches global_projection.py."""
import json
import math
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import atlas_fixture  # noqa: E402


class AtlasFixtureTest(unittest.TestCase):
    def test_fixture_matches_the_generator(self):
        committed = json.loads(atlas_fixture.FIXTURE.read_text())
        fresh = atlas_fixture.points()
        self.assertEqual(committed['band_count'], fresh['band_count'])
        self.assertEqual(len(committed['points']), len(fresh['points']))
        for old, new in zip(committed['points'], fresh['points']):
            for key in ('name', 'page', 'root', 'band', 'column', 'tile', 'envelope'):
                self.assertEqual(old[key], new[key], (old['name'], key))
            for key in ('x', 'z'):
                self.assertTrue(math.isclose(old[key], new[key], abs_tol=1e-6), (old['name'], key))


if __name__ == '__main__':
    unittest.main()
