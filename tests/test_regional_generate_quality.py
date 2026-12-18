"""A measured pass keeps atlas water, and a failed one never replaces a measured tile with its LQ fallback."""
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import regional_generate as rg  # noqa: E402


def npz(**arrays):
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    buffer.seek(0)
    return np.load(buffer)


class KeepWaterTests(unittest.TestCase):
    def test_wet_cells_keep_the_carved_bed_and_the_surface(self):
        surface = np.array([[np.nan, 0.0], [0.0, np.nan]], np.float32)
        bed = np.array([[5.0, -3.0], [-4.0, 6.0]], np.float32)
        lidar = np.array([[5.5, 0.4], [1.2, 6.5]], np.float32)
        elevation, extra = rg.keep_water(npz(elevation=bed, cover=np.zeros((2, 2), np.uint8), water_surface=surface), lidar)
        np.testing.assert_array_equal(elevation, [[5.5, -3.0], [-4.0, 6.5]])
        np.testing.assert_array_equal(extra['water_surface'], surface)

    def test_dry_tiles_are_unchanged(self):
        lidar = np.ones((2, 2), np.float32)
        elevation, extra = rg.keep_water(npz(elevation=np.zeros((2, 2)), cover=np.zeros((2, 2), np.uint8)), lidar)
        self.assertIs(elevation, lidar)
        self.assertEqual(extra, {})


class PublishedQualityTests(unittest.TestCase):
    def worker(self, published):
        files = {} if published is None else {f"{rg.tile_prefix('1_1')}/tile.json": json.dumps({'quality': published}).encode()}
        reader = SimpleNamespace(info=lambda paths: {p: len(files[p]) for p in paths if p in files},
                                 read=lambda path, limit, expected: files[path])
        return SimpleNamespace(reader=reader)

    def test_reads_the_published_quality(self):
        for published in (None, 'LQ', 'scan-points-and-roof'):
            self.assertEqual(rg.Worker.published_quality(self.worker(published), '1_1'), published)


if __name__ == '__main__':
    unittest.main()
