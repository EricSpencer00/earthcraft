"""contribution_build builds a requested set of tiles and publishes them in one commit.

Tiles already on the dataset are skipped, and one tile's failure does not hold back the others."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import contribution_build as cb

PAGE, ROOT = 'ec1/b0600/c1472', 'tiles/atlas/v3/ec1/b0600/c1472'


class FakeHub:
    def __init__(self, published):
        self.published = published

    def find(self, path):
        return ('repo', b'{}') if path in self.published else (None, None)


class FakePackage:
    def __init__(self, tile):
        self.tile = tile


class ContributionBuildTest(unittest.TestCase):
    def test_parse_tiles(self):
        self.assertEqual(cb.parse_tiles('3_4, 1_-2,3_4'), ['1_-2', '3_4'])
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

        hub = FakeHub({f'{ROOT}/2_2/tile.json'})
        with tempfile.TemporaryDirectory() as work, \
                mock.patch.object(cb.browser_build, 'build_tile', build_tile), \
                mock.patch.object(cb.browser_build, 'export', export):
            summary = cb.build(PAGE, ['1_1', '2_2', '3_3', '9_9'], work, repo='r', hub=hub, publish=publish,
                               log=lambda *a, **k: None)
            self.assertFalse(Path(work).exists(), 'scratch removed')
        self.assertEqual(commits, [(ROOT, ['1_1', '3_3'])])
        self.assertEqual((summary['built'], summary['skipped'], summary['failed']), (2, 1, 1))


if __name__ == '__main__':
    unittest.main()
