"""contribution_build builds a requested set of tiles and publishes them in one commit.

Tiles already on the dataset with every current layer are skipped; one built before the current trees or
colour is built again, and one tile's failure does not hold back the others."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import contribution_build as cb

PAGE, ROOT = 'ec2/x122/z310', 'tiles/atlas/v3/ec2/x122/z310'


class FakeHub:
    def __init__(self, published):
        self.published = published  # {path: tile.json layers}

    def find(self, path):
        if path not in self.published:
            return None, None
        layers, quality = self.published[path] if isinstance(self.published[path], tuple) else (self.published[path], 'LQ')
        return 'repo', json.dumps({'layers': layers, 'quality': quality}).encode()


class FakePackage:
    def __init__(self, tile):
        self.tile = tile


class ContributionBuildTest(unittest.TestCase):
    def test_parse_tiles(self):
        self.assertEqual(cb.parse_tiles('3_4, 1_-2,3_4'), ['1_-2', '3_4'])
        self.assertEqual(cb.parse_tiles('-32440_-14737'), ['-32440_-14737'])
        for bad in ('', '3-4', ','.join(f'{i}_0' for i in range(cb.MAX_TILES + 1))):
            with self.assertRaises(ValueError):
                cb.parse_tiles(bad)

    def test_one_commit_with_skips_and_failures(self):
        commits = []

        def build_tile(page, tile, work, cache, **kwargs):
            if tile == '9_9':
                raise RuntimeError('terrain source down')
            self.assertEqual(kwargs['palette_path'], cb.PALETTE)
            return FakePackage(tile)

        def export(package, out):
            Path(out, 'tile.json').parent.mkdir(parents=True, exist_ok=True)
            Path(out, 'tile.json').write_text(package.tile)

        def publish(staging, dest, **kwargs):
            commits.append((dest, sorted(p.parent.name for p in Path(staging).rglob('tile.json'))))

        current, stale = cb.atlas_page.versions(), {**cb.atlas_page.versions(), 'canopy': None, 'colour': None}
        # 5_5: an older full-quality tile, never replaced by this LQ build.
        hub = FakeHub({f'{ROOT}/2_2/tile.json': current, f'{ROOT}/4_4/tile.json': stale,
                       f'{ROOT}/5_5/tile.json': (stale, 'scan-points-and-roof')})
        with tempfile.TemporaryDirectory() as work, \
                mock.patch.object(cb.browser_build, 'build_tile', build_tile), \
                mock.patch.object(cb.browser_build, 'export', export):
            summary = cb.build(PAGE, ['1_1', '2_2', '3_3', '4_4', '5_5', '9_9'], work, repo='r', hub=hub, publish=publish,
                               log=lambda *a, **k: None)
            self.assertFalse(Path(work).exists(), 'scratch removed')
        self.assertEqual(commits, [(ROOT, ['1_1', '3_3', '4_4'])])
        self.assertEqual((summary['built'], summary['skipped'], summary['failed']), (3, 2, 1))

    def test_a_deadline_publishes_what_is_built_and_an_outage_costs_only_its_tile(self):
        clock, commits = iter([0, 0, 0, 100]), []

        class Hub:
            def find(self, path):
                if '/2_2/' in path:
                    raise TimeoutError('hub')
                return None, None
        with tempfile.TemporaryDirectory() as work, \
                mock.patch.object(cb.time, 'time', lambda: next(clock)), \
                mock.patch.object(cb.browser_build, 'build_tile', lambda page, tile, *a, **k: FakePackage(tile)), \
                mock.patch.object(cb.browser_build, 'export', lambda package, out: Path(out).mkdir(parents=True)):
            summary = cb.build(PAGE, ['1_1', '2_2', '3_3', '4_4', '5_5'], work, repo='r', hub=Hub(), deadline=50,
                               publish=lambda staging, *a, **k: commits.append(sorted(p.name for p in Path(staging).iterdir())),
                               log=lambda *a, **k: None)
        self.assertEqual(commits, [['1_1', '3_3']])
        self.assertEqual([summary[k] for k in ('built', 'failed', 'transient', 'left')], [2, 1, 1, 2])


class ReadRetryTest(unittest.TestCase):
    def answers(self, *codes):
        import io
        import urllib.error
        rest = list(codes)

        def urlopen(request, timeout=None):
            code = rest.pop(0)
            if code != 200:
                raise urllib.error.HTTPError(request.full_url, code, 'x', {'Retry-After': '42'} if code == 429 else {}, None)
            return io.BytesIO(b'ok')
        return mock.patch('urllib.request.urlopen', urlopen)

    def test_a_busy_hub_is_waited_out(self):
        waits = []
        with self.answers(429, 503, 200):
            self.assertEqual(cb.browser_build._get('https://h/x', sleep=waits.append), b'ok')
        self.assertGreaterEqual(waits[0], 42)
        self.assertLess(waits[1], 42)

    def test_a_full_disk_is_the_machines_fault_not_the_tiles(self):
        import regional_cache
        with self.assertRaises(ValueError) as caught:
            regional_cache.require_free('/', 2**80, 'Preserve free space')
        self.assertTrue(cb.browser_build.transient(caught.exception))
        self.assertTrue(cb.browser_build.transient(OSError(28, 'No space left on device')))
        self.assertFalse(cb.browser_build.transient(ValueError('Arrays are not equal')))

    def test_missing_is_none_and_a_real_error_is_not_retried(self):
        with self.answers(404):
            self.assertIsNone(cb.browser_build._get('https://h/x', sleep=self.fail))
        with self.answers(400), self.assertRaises(Exception):
            cb.browser_build._get('https://h/x', sleep=self.fail)


if __name__ == '__main__':
    unittest.main()
