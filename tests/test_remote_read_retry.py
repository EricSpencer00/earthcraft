"""Remote raster reads GDAL refuses or cuts off defer the tile a bounded number of times, then fail it."""
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chicago_tiles import Journal
import regional_generate
from regional_fixtures import plan_for


class RasterioIOError(Exception):
    pass


class RemoteReadRetryTests(unittest.TestCase):
    def test_gdal_http_and_read_errors_are_retried(self):
        self.assertTrue(regional_generate.remote_read_failed(RasterioIOError('HTTP response code: 403')))
        self.assertTrue(regional_generate.remote_read_failed(RasterioIOError('Read failed. See previous exception for details.')))
        self.assertFalse(regional_generate.remote_read_failed(RasterioIOError('not a valid GeoTIFF')))
        self.assertFalse(regional_generate.remote_read_failed(ValueError('HTTP response code: 403')))

    def test_a_claim_carries_how_often_the_tile_was_deferred(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = Journal(Path(folder) / 'jobs.sqlite', plan_for(['0_0']))
            first = journal.claim_tile('w', 'quality', now=1)
            self.assertEqual(first['deferrals'], 0)
            journal.release_tile(first, 5, 'RasterioIOError: HTTP response code: 403')
            again = journal.claim_tile('w', 'quality', now=time.time() + 10)  # release_tile defers from the wall clock
            self.assertEqual(again['deferrals'], 1)
            journal.close()


if __name__ == '__main__':
    unittest.main()
