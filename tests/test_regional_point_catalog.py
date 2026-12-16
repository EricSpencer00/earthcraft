import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pyproj import CRS, Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import regional_point_catalog  # noqa: E402

# An atlas-style page frame: a local transverse Mercator chart around San Francisco, metres.
FRAME = {'crs': CRS.from_proj4('+proj=tmerc +lat_0=37.77 +lon_0=-122.42 +k=1 +x_0=0 +y_0=0 '
                               '+ellps=WGS84 +units=m +no_defs').to_wkt()}
PLAN = {'frame': FRAME, 'tiles': [
    {'id': '0_0', 'west': 0, 'north': 512, 'size': 512},
    {'id': '1_0', 'west': 512, 'north': 512, 'size': 512},
    {'id': '5_5', 'west': 2560, 'north': -2048, 'size': 512}]}
NS = 'http://s3.amazonaws.com/doc/2006-03-01/'


def mercator(west, south, east, north):
    x, y = Transformer.from_crs(FRAME['crs'], 3857, always_xy=True).transform([west, east] * 2,
                                                                              [north, north, south, south])
    return [min(x), min(y), max(x), max(y)]


def listing(names, token=None):
    prefixes = ''.join(f'<CommonPrefixes><Prefix>{name}/</Prefix></CommonPrefixes>' for name in names)
    tail = (f'<IsTruncated>true</IsTruncated><NextContinuationToken>{token}</NextContinuationToken>'
            if token else '<IsTruncated>false</IsTruncated>')
    return f'<ListBucketResult xmlns="{NS}">{prefixes}{tail}</ListBucketResult>'.encode()


class PlanQueryTest(unittest.TestCase):
    def test_query_covers_every_tile_of_an_atlas_frame(self):
        query = regional_point_catalog.plan_query(PLAN)
        for tile in PLAN['tiles']:
            corner = mercator(tile['west'], tile['north'] - tile['size'], tile['west'] + tile['size'], tile['north'])
            self.assertLessEqual(query[0], corner[0]); self.assertLessEqual(query[1], corner[1])
            self.assertGreaterEqual(query[2], corner[2]); self.assertGreaterEqual(query[3], corner[3])
        # San Francisco in Web Mercator, not Chicago.
        self.assertTrue(-13_700_000 < query[0] < -13_600_000)


class CoverageTest(unittest.TestCase):
    def test_tiles_without_survey_bounds_take_the_overture_lane(self):
        x0, y0, x1, y1 = mercator(0, 0, 1024, 512)
        catalog = {'surveys': [
            {'project': 'CA_SanFrancisco_B23', 'year_from_project_name': 2023, 'bounds': [x0, y0, 0, x1, y1, 100]},
            {'project': 'CA_GoldenGate_2010', 'year_from_project_name': 2010, 'bounds': [x0, y0, 0, x1, y1, 100]}]}
        report = regional_point_catalog.coverage(PLAN, catalog)
        self.assertEqual(report['tiles']['0_0'], {'lane': 'lidar',
                                                  'surveys': ['CA_SanFrancisco_B23', 'CA_GoldenGate_2010']})
        self.assertEqual(report['tiles']['1_0']['lane'], 'lidar')
        self.assertEqual(report['tiles']['5_5'], {'lane': 'overture', 'surveys': []})
        self.assertEqual((report['lidar_candidate_tiles'], report['overture_tiles']), (2, 1))
        self.assertFalse(report['points_acquired'])


class DiscoverTest(unittest.TestCase):
    def test_follows_listing_pages_and_keeps_overlapping_surveys(self):
        inside = mercator(0, 0, 512, 512)
        outside = mercator(50_000, 50_000, 51_000, 51_000)
        pages = {
            'https://usgs-lidar-public.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=CA_':
                listing(['CA_SanFrancisco_B23'], token='a/b=='),
            'https://usgs-lidar-public.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=CA_'
            '&continuation-token=a%2Fb%3D%3D': listing(['CA_Sierra_2019', 'CA_Native_2018']),
            'https://usgs-lidar-public.s3.amazonaws.com/CA_SanFrancisco_B23/ept.json':
                {'srs': {'horizontal': '3857'}, 'bounds': [*inside[:2], 0, *inside[2:], 100], 'points': 10},
            'https://usgs-lidar-public.s3.amazonaws.com/CA_Sierra_2019/ept.json':
                {'srs': {'horizontal': '3857'}, 'bounds': [*outside[:2], 0, *outside[2:], 100], 'points': 10},
            'https://usgs-lidar-public.s3.amazonaws.com/CA_Native_2018/ept.json':
                {'srs': {'horizontal': '26910'}, 'bounds': [0, 0, 0, 1, 1, 1], 'points': 10}}
        seen = []

        def fake_get(url, path, limit=None):
            seen.append((url, Path(path).name))
            value = pages[url]
            return value if isinstance(value, bytes) else json.dumps(value).encode()

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(regional_point_catalog, 'frozen_get', side_effect=fake_get):
            record = regional_point_catalog.discover(PLAN, folder, prefixes=('CA_',))
            self.assertTrue((Path(folder) / 'catalog.json').exists())
        self.assertEqual([survey['project'] for survey in record['surveys']], ['CA_SanFrancisco_B23'])
        self.assertEqual(record['surveys'][0]['year_from_project_name'], 2023)
        self.assertIn(('https://usgs-lidar-public.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=CA_', 'CA_.xml'),
                      seen)
        self.assertIn('CA_.2.xml', [name for _, name in seen])

    def test_truncated_listing_without_token_is_refused(self):
        raw = f'<ListBucketResult xmlns="{NS}"><IsTruncated>true</IsTruncated></ListBucketResult>'.encode()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(regional_point_catalog, 'frozen_get', return_value=raw):
            with self.assertRaises(ValueError):
                regional_point_catalog.list_projects(('CA_',), folder)


if __name__ == '__main__':
    unittest.main()
