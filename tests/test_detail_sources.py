import json
from pathlib import Path
import unittest

CONFIG = Path(__file__).resolve().parents[1] / 'configs' / 'detail-sources.json'
STATUSES = {'in_use', 'planned'}


class DetailSourcesTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(CONFIG.read_text(encoding='utf-8'))

    def test_schema_and_unique_ids(self):
        self.assertEqual(self.data['schema'], 'earthcraft-detail-sources-v1')
        ids = [source['id'] for source in self.data['sources']]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_source_has_access_licence_and_status(self):
        for source in self.data['sources']:
            for key in ('id', 'name', 'access', 'licence', 'status', 'verified'):
                self.assertIn(key, source, source.get('id'))
            self.assertIn(source['status'], STATUSES, source['id'])
            self.assertIsInstance(source['verified'], bool, source['id'])
            self.assertTrue(source['licence'].strip(), source['id'])

    def test_in_use_sources_name_their_code(self):
        for source in self.data['sources']:
            if source['status'] == 'in_use':
                self.assertIn('code', source, source['id'])
                for path in source['code'].split(', '):
                    self.assertTrue((CONFIG.parents[1] / path).exists(), path)

    def test_in_use_canopy_is_wired_into_atlas_pages(self):
        canopy = [s for s in self.data['sources'] if s['id'] == 'meta-wri-canopy-height']
        self.assertEqual(len(canopy), 1)
        self.assertEqual(canopy[0]['status'], 'in_use')
        self.assertTrue(canopy[0]['verified'])
        atlas_page = (CONFIG.parents[1] / 'scripts' / 'atlas_page.py').read_text(encoding='utf-8')
        self.assertIn('atlas_canopy', atlas_page)

    def test_sentinel_access_is_read_back_before_a_colour_layer_relies_on_it(self):
        sentinel = [s for s in self.data['sources'] if s['id'] == 'sentinel-2-l2a']
        self.assertEqual(len(sentinel), 1)
        self.assertEqual(sentinel[0]['status'], 'in_use')
        self.assertTrue(sentinel[0]['verified'])
        self.assertIn('B04.tif', sentinel[0]['note'])
        self.assertIn('206', sentinel[0]['note'])

    def test_planned_sources_say_what_they_are_for(self):
        for source in self.data['sources']:
            if source['status'] == 'planned':
                self.assertIn('for', source, source['id'])


if __name__ == '__main__':
    unittest.main()


class CopernicusAccessTests(unittest.TestCase):
    def test_copernicus_glo30_access_is_read_back_before_terrain_relies_on_it(self):
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        dem = [s for s in data['sources'] if s['id'] == 'copernicus-glo-30']
        self.assertEqual(len(dem), 1)
        self.assertTrue(dem[0]['verified'])
        self.assertIn('206', dem[0]['note'])
        self.assertIn('copernicus-dem-30m', dem[0]['access'])


class SaoPauloLidarAccessTests(unittest.TestCase):
    def test_sao_paulo_lidar_access_is_read_back_and_licence_stays_open(self):
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        lidar = [s for s in data['sources'] if s['id'] == 'geosampa-mds-mdt']
        self.assertEqual(len(lidar), 1)
        self.assertTrue(lidar[0]['verified'])
        self.assertIn('laz-m3dc-pmsp', lidar[0]['access'])
        self.assertIn('ept-m3dc-pmsp', lidar[0]['access'])
        self.assertIn('200', lidar[0]['note'])
        self.assertIn('Unconfirmed', lidar[0]['licence'])
        self.assertIn('f2ddd371', lidar[0]['licence'])
        self.assertIn('semRestricoes', lidar[0]['licence'])
        self.assertEqual(lidar[0]['status'], 'planned')
