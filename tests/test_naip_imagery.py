import sys
import unittest
from datetime import datetime,timezone
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from naip_imagery import choose_source, spectral_masks, source_crs,normalize_crop
import naip_imagery
import rasterio
from rasterio.transform import from_origin


class NaipTests(unittest.TestCase):
    def test_normalization_budget_cannot_silently_expand(self):
        meta={'size':16,'west':0,'north':16,'crs':'EPSG:3857'}
        for bound in (0,4_000_001,4_000_000.0):
            with self.assertRaisesRegex(ValueError,'pixel budget'):normalize_crop('not-opened.tif',meta,bound)
    def test_exact_acquisition_not_publication_year_controls_temporal_choice(self):
        meta={'size':16,'west':0,'north':16,'crs':'EPSG:3857'}
        def record(identity,capture,year):
            return {'attributes':{'Category':1,'band_count':4,'resolution_units':'METER',
                'resolution_value':.6,'Year':year,'OBJECTID':identity,
                'acquisition_date':datetime.fromisoformat(capture).replace(tzinfo=timezone.utc).timestamp()*1000},
                'geometry':{'rings':[[[-1,-1],[1,-1],[1,1],[-1,1],[-1,-1]]]}}
        a=record(1,'2022-01-01',2022);b=record(2,'2021-12-31',2021)
        self.assertEqual(choose_source([a,b],meta,target_capture='2021-12-31')['attributes']['OBJECTID'],2)
        a['attributes'].pop('acquisition_date')
        with self.assertRaises(ValueError):choose_source([a],meta,target_capture='2022-01-01')
    def test_source_projection_follows_metadata_not_chicago(self):
        for zone,epsg in [('16N',26916),('10N',26910)]:
            self.assertEqual(source_crs({'projection_name':'UTM','projection_zone':zone,'datum':'NAD83'}),epsg)
        with self.assertRaises(ValueError):source_crs({'projection_name':'UTM','projection_zone':'16S','datum':'NAD83'})

    def test_spectral_flags_do_not_fill_missing_or_dark_pixels(self):
        bands=np.array([[[100,10,100,0]],[[100,10,120,0]],[[100,10,80,0]],[[100,20,240,0]]],np.uint8)
        valid=np.array([[True,True,True,False]])
        ndvi,shadow,vegetation,usable=spectral_masks(bands,valid)
        np.testing.assert_array_equal(shadow,[[False,True,False,False]])
        np.testing.assert_array_equal(vegetation,[[False,True,True,False]])
        np.testing.assert_array_equal(usable,[[True,False,False,False]])
        self.assertTrue(np.isnan(ndvi[0,3]))

    def test_no_coverage_does_not_become_a_mosaic_or_default(self):
        meta={'size':16,'west':0,'north':16,'crs':'EPSG:3857'}
        with self.assertRaises(ValueError):choose_source([],meta)
        feature={'attributes':{'Category':1,'band_count':4,'resolution_units':'METER',
                   'resolution_value':.6,'Year':2019,'OBJECTID':1},
                 'geometry':{'rings':[[[10,10],[11,10],[11,11],[10,11],[10,10]]]}}
        with self.assertRaises(ValueError):choose_source([feature],meta)

    def test_single_covering_source_and_closest_year_are_selected(self):
        meta={'size':16,'west':0,'north':16,'crs':'EPSG:3857'}
        def feature(year,identity):
            return {'attributes':{'Category':1,'band_count':4,'resolution_units':'METER',
                    'resolution_value':.6,'Year':year,'OBJECTID':identity},
                    'geometry':{'rings':[[[-1,-1],[1,-1],[1,1],[-1,1],[-1,-1]]]}}
        selected=choose_source([feature(2019,1),feature(2023,2)],meta,2022)
        self.assertEqual(selected['attributes']['OBJECTID'],2)


if __name__=='__main__':unittest.main()


class CogCropTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.cog = Path(self.dir.name) / 'quad.tif'
        data = (np.arange(4 * 50 * 60).reshape(4, 50, 60) % 251).astype(np.uint8)
        with rasterio.open(self.cog, 'w', driver='GTiff', width=60, height=50, count=4, dtype='uint8',
                           crs='EPSG:26916', transform=from_origin(1000.0, 2000.0, 0.6, 0.6)) as out:
            out.write(data)
        self.data = data

    def tearDown(self):
        self.dir.cleanup()

    def search(self, gsd=0.6, epsg=26916):
        import io, json as j
        from unittest import mock
        body = j.dumps({'features': [{'id': 'quad', 'properties': {'gsd': gsd, 'proj:epsg': epsg},
                                      'assets': {'image': {'href': str(self.cog)}}}]}).encode()
        return mock.patch.object(naip_imagery.urllib.request, 'urlopen', return_value=io.BytesIO(body))

    def test_reads_the_exact_window_on_the_selected_grid(self):
        attrs = {'acquisition_date': 1565308800000}
        out = Path(self.dir.name) / 'crop.tif'
        with self.search():
            asset = naip_imagery.cog_crop(attrs, 26916, [0, 0, 1, 1], 1000.0 + 6 * 0.6, 2000.0 - 3 * 0.6, 10, 8, 0.6, out)
        with rasterio.open(out) as crop:
            self.assertTrue((crop.read() == self.data[:, 3:11, 6:16]).all())
            self.assertTrue(crop.transform.almost_equals(from_origin(1000.0 + 3.6, 2000.0 - 1.8, 0.6, 0.6)))
        self.assertEqual(asset['via'], 'planetary-computer-cog')

    def test_refuses_another_grid_or_pixel_size(self):
        attrs = {'acquisition_date': 1565308800000}
        out = Path(self.dir.name) / 'crop.tif'
        with self.search(), self.assertRaises(ValueError):  # half a pixel off the COG grid
            naip_imagery.cog_crop(attrs, 26916, [0, 0, 1, 1], 1000.3, 2000.0, 10, 8, 0.6, out)
        with self.search(gsd=0.3), self.assertRaises(LookupError):
            naip_imagery.cog_crop(attrs, 26916, [0, 0, 1, 1], 1000.0, 2000.0, 10, 8, 0.6, out)


class StacFallbackTests(CogCropTests):
    def items(self, *specs):
        import io, json as j
        from unittest import mock
        # footprints in lon/lat covering the whole test area
        feats = [{'id': i, 'properties': {'gsd': g, 'datetime': d, 'proj:epsg': 26916},
                  'geometry': {'type': 'Polygon', 'coordinates': [[[-89, 41], [-87.5, 41], [-87.5, 42], [-89, 42], [-89, 41]]]},
                  'assets': {'image': {'href': str(self.cog)}}} for i, g, d in specs]
        return mock.patch.object(naip_imagery.urllib.request, 'urlopen', return_value=io.BytesIO(j.dumps({'features': feats}).encode()))

    def test_closest_year_within_the_crop_budget(self):
        meta = {'crs': 'EPSG:26916', 'west': 400000, 'north': 4600000, 'size': 512}
        with self.items(('a', 0.6, '2019-08-09T00:00:00Z'), ('b', 0.6, '2021-09-08T00:00:00Z'), ('c', 0.3, '2023-07-01T00:00:00Z')):
            attrs, href = naip_imagery.stac_choose(meta, [0, 0, 1, 1], preferred_year=2022)
        self.assertEqual((attrs['stac_item'], attrs['Year'], attrs['resolution_value']), ('b', 2021, 0.6))  # 0.3 m is over budget

    def test_epsg_reads_both_stac_spellings(self):
        self.assertEqual(naip_imagery.item_epsg({'proj:epsg': 26916}), 26916)
        self.assertEqual(naip_imagery.item_epsg({'proj:code': 'EPSG:26918'}), 26918)

    def test_a_survey_without_a_year_takes_the_newest_capture(self):
        meta = {'crs': 'EPSG:26916', 'west': 400000, 'north': 4600000, 'size': 512}
        with self.items(('a', 0.6, '2019-08-09T00:00:00Z'), ('b', 0.6, '2021-09-08T00:00:00Z')):
            attrs, _ = naip_imagery.stac_choose(meta, [0, 0, 1, 1], preferred_year=None)
        self.assertEqual(attrs['stac_item'], 'b')

    def test_grid_crop_snaps_to_the_cog_grid(self):
        out = Path(self.dir.name) / 'grid.tif'
        left, top, pixel, width, height, asset = naip_imagery.cog_grid_crop(str(self.cog), 26916, [1005.0, 1010.0], [1985.0, 1990.0], out)
        self.assertAlmostEqual((left - 1000.0) / 0.6, round((left - 1000.0) / 0.6))
        with rasterio.open(out) as crop:
            self.assertEqual((crop.width, crop.height), (width, height))
            col, row = round((left - 1000.0) / 0.6), round((2000.0 - top) / 0.6)
            self.assertTrue((crop.read() == self.data[:, row:row + height, col:col + width]).all())
