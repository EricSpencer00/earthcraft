"""browser_build finds a page's way index in whichever repo holds it, not only where its plan is.

A plan written later goes to the newest shard while the index stays on the base dataset (ec1/b0619/c1928)."""
import tempfile
import unittest
from pathlib import Path

import browser_build as bb

BASE, SHARD = bb.BASE_REPO, f'{bb.BASE_REPO}-shard-3'
ROOT = 'tiles/atlas/v3/ec1/b0619/c1928'


def hub_with(files):
    """A HubReader over a fake dataset: files maps (repo, path) to bytes; newest repo first."""
    def get(url):
        for (repo, path), data in files.items():
            if url == f'{bb.HUB}/datasets/{repo}/resolve/main/{path}':
                return data
        return None
    return bb.HubReader(repos=[SHARD, BASE], get=get)


class FetchWayIndexTest(unittest.TestCase):
    def test_index_on_base_is_found_when_plan_is_on_newest_shard(self):
        hub = hub_with({
            (SHARD, f'{ROOT}/plan.json'): b'{}',
            (BASE, f'{ROOT}/indexes/{bb.WAY_INDEX}.sqlite'): b'SQLITE',
            (BASE, f'{ROOT}/indexes/{bb.WAY_INDEX}.json'): b'JSON',
        })
        with tempfile.TemporaryDirectory() as tmp:
            indexes = Path(tmp) / 'indexes'
            bb.fetch_way_index(hub, 'ec1/b0619/c1928', ROOT, indexes)
            self.assertEqual((indexes / f'{bb.WAY_INDEX}.sqlite').read_bytes(), b'SQLITE')
            self.assertEqual((indexes / f'{bb.WAY_INDEX}.json').read_bytes(), b'JSON')

    def test_missing_index_in_every_repo_raises(self):
        hub = hub_with({(SHARD, f'{ROOT}/plan.json'): b'{}'})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(LookupError, 'has no published way index yet'):
                bb.fetch_way_index(hub, 'ec1/b0619/c1928', ROOT, Path(tmp) / 'indexes')

    def test_existing_local_index_is_kept_and_not_fetched(self):
        hub = hub_with({(BASE, f'{ROOT}/indexes/{bb.WAY_INDEX}.json'): b'REMOTE'})
        with tempfile.TemporaryDirectory() as tmp:
            indexes = Path(tmp) / 'indexes'
            indexes.mkdir()
            (indexes / f'{bb.WAY_INDEX}.json').write_bytes(b'LOCAL')
            (indexes / f'{bb.WAY_INDEX}.sqlite').write_bytes(b'LOCAL')
            bb.fetch_way_index(hub, 'ec1/b0619/c1928', ROOT, indexes)
            self.assertEqual((indexes / f'{bb.WAY_INDEX}.json').read_bytes(), b'LOCAL')


class StalePlanTest(unittest.TestCase):
    def test_a_plan_without_current_trees_and_colour_is_refused(self):
        # ec1/b0896/c0488 (Detroit) was planned with bilinear terrain and no trees or colour; tiles built from it
        # shipped without them. A stale plan must stop the build, not quietly drop layers.
        import json
        import atlas_page
        with tempfile.TemporaryDirectory() as tmp:
            control = Path(tmp) / 'work' / 'control'
            (control / 'indexes').mkdir(parents=True)
            plan = {'tile_prefix': ROOT, 'tiles': [{'id': '1_12'}], 'frame': {}, **atlas_page.versions(),
                    'terrain': 'bilinear-v1', 'canopy': None, 'colour': None}
            (control / 'plan.json').write_text(json.dumps(plan))
            for ext in ('sqlite', 'json'):
                (control / 'indexes' / f'{bb.WAY_INDEX}.{ext}').write_bytes(b'x')
            with self.assertRaisesRegex(bb.StalePlan, 'canopy, colour, terrain'):
                bb.build_tile('ec1/b0619/c1928', '1_12', Path(tmp) / 'work', Path(tmp) / 'cache', hub=hub_with({}))


if __name__ == '__main__':
    unittest.main()
