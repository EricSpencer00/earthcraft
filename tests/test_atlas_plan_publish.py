import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

import atlas_page  # noqa: E402
import overture_ways  # noqa: E402


class FakeLayer:
    def __init__(self, name):
        self.NAME = name
        self.VERSION = 'fake-1'

    def build(self, plan):
        return b'layer ' + self.NAME.encode()


class EmptyDataset:
    """Nothing is published yet: every read is a missing file."""

    def read(self, path, limit=None, expected=None):
        raise FileNotFoundError(path)

    def info(self, paths, revision=None):
        return {}


class PublishedDataset(EmptyDataset):
    """Only the page's plan is published."""

    def __init__(self, plan):
        self.plan = plan

    def read(self, path, limit=None, expected=None):
        if path.endswith('/plan.json'):
            return json.dumps(self.plan).encode()
        raise FileNotFoundError(path)


class PlanPublishTests(unittest.TestCase):
    """A plan whose publish failed must be published by the next attempt, even when its way index was already built."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.address = atlas_page.parse_page('ec1/b0761/c1709')
        self.root = atlas_page.page_root(self.address)
        self.plan = {'tile_prefix': self.root, 'frame': {'crs': 'EPSG:3857', 'vertical_offset_m': 0}, 'tiles': []}
        self.layers = {'a': FakeLayer('cover.bin'), 'b': FakeLayer('canopy.bin')}

    def fake_index(self, window, path, crs, log=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b'index')
        Path(path).with_suffix('.json').write_bytes(b'{}')
        return {'metadata': {'ways': 0}}

    def test_failed_plan_publish_is_retried_when_the_index_already_exists(self):
        published = []

        def publish(paths_root, dest, *, repo, scratch, python=None, min_free=None):
            names = sorted(p.name for p in Path(paths_root, 'indexes').iterdir())
            published.append((dest, sorted(p.name for p in Path(paths_root).iterdir()), names))
            if len(published) == 1:
                raise RuntimeError('403 Forbidden: Authorization error')

        control, cache, scratch = self.tmp / 'control', self.tmp / 'cache', self.tmp / 'scratch'
        with mock.patch.object(atlas_page, 'plan_page', return_value=(self.plan, None)), \
                mock.patch.object(atlas_page, 'way_window', return_value=None), \
                mock.patch.object(atlas_page, 'PAGE_LAYERS', self.layers), \
                mock.patch.object(overture_ways, 'build_index', side_effect=self.fake_index), \
                mock.patch.object(atlas_page, 'publish', side_effect=publish):
            with self.assertRaises(RuntimeError):
                atlas_page.prepare_page(self.address, control, cache, dataset=EmptyDataset(), repo='x/y',
                                        scratch=scratch, python='python')
            # The first attempt built the way index, then its publish failed. The retry must publish again.
            plan, skip = atlas_page.prepare_page(self.address, control, cache, dataset=EmptyDataset(), repo='x/y',
                                                 scratch=scratch, python='python')

        self.assertIsNone(skip)
        self.assertEqual(len(published), 2, 'the retry never published the plan')
        dest, top, indexes = published[1]
        self.assertEqual(dest, self.root)
        self.assertIn('plan.json', top)
        self.assertIn('overture-ways.sqlite', indexes)
        self.assertIn('cover.bin', indexes)
        self.assertIn('canopy.bin', indexes)
        self.assertEqual(json.loads((control / 'plan.json').read_text()), self.plan)

    def test_a_plan_already_on_the_dataset_is_not_republished(self):
        control, cache, scratch = self.tmp / 'control', self.tmp / 'cache', self.tmp / 'scratch'
        indexes = control / 'indexes'  # already downloaded: nothing to build or publish
        indexes.mkdir(parents=True)
        for name in ('overture-ways.sqlite', 'overture-ways.json', 'cover.bin', 'canopy.bin'):
            (indexes / name).write_bytes(b'x')
        with mock.patch.object(atlas_page, 'plan_page', return_value=(self.plan, None)), \
                mock.patch.object(atlas_page, 'way_window', return_value=None), \
                mock.patch.object(atlas_page, 'PAGE_LAYERS', self.layers), \
                mock.patch.object(overture_ways, 'build_index', side_effect=self.fake_index), \
                mock.patch.object(atlas_page, 'publish') as publish:
            current = {**self.plan, **atlas_page.versions()}  # a plan at every current version is not stale
            dataset = PublishedDataset(current)
            atlas_page.prepare_page(self.address, control, cache, dataset=dataset, repo='x/y', scratch=scratch,
                                    python='python')
        publish.assert_not_called()

if __name__ == '__main__':
    unittest.main()
