"""Freshness is judged from published tile commits; integrity samples a tile the newest commit wrote."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import monitor


class FreshnessTests(unittest.TestCase):
    def setUp(self):
        shards = patch.object(monitor, 'dataset_repos', return_value=[monitor.HF_DATASET])
        shards.start()
        self.addCleanup(shards.stop)

    def report(self, age_hours):
        date = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
        commit = {'title': 'Generate tiles/atlas/v3/ec1/b0001/c0001: 1 tile(s) 1_2', 'date': date}
        result = monitor.MonitorReport()
        with patch.object(monitor, 'fetch_json', return_value=[commit]):
            monitor.check_pipeline_freshness(result)
        return result

    def test_recent_commit_passes(self):
        self.assertTrue(self.report(0.5).is_healthy())

    def test_old_commit_fails(self):
        self.assertFalse(self.report(4).is_healthy())

    def test_no_tile_commits_fails(self):
        result = monitor.MonitorReport()
        with patch.object(monitor, 'fetch_json', return_value=[{'title': 'Update README', 'date': ''}]):
            monitor.check_pipeline_freshness(result)
        self.assertFalse(result.is_healthy())


class IntegrityTests(unittest.TestCase):
    def test_tile_dir_comes_from_the_commit_diff(self):
        class Body:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b'diff --git a/tiles/atlas/v3/ec1/b0887/c1072/10_24/earthcraft.json b/x'
        with patch.object(monitor.urllib.request, 'urlopen', return_value=Body()):
            self.assertEqual(monitor.newest_tile_dir('abc'), 'tiles/atlas/v3/ec1/b0887/c1072/10_24')

    def test_chicago_tile_dir_is_found_too(self):
        class Body:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b'diff --git a/tiles/v2/-136_68/tile.json b/x'
        with patch.object(monitor.urllib.request, 'urlopen', return_value=Body()):
            self.assertEqual(monitor.newest_tile_dir('abc'), 'tiles/v2/-136_68')

    def test_unreadable_diff_gives_no_tile(self):
        with patch.object(monitor.urllib.request, 'urlopen', side_effect=OSError):
            self.assertIsNone(monitor.newest_tile_dir('abc'))


if __name__ == '__main__':
    unittest.main()
