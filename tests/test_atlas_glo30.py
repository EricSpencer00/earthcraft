import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import atlas_glo30  # noqa: E402


def write_fixture(path, values, west, north, cell):
    import rasterio
    from rasterio.transform import from_origin
    height, width = values.shape
    with rasterio.open(path, 'w', driver='GTiff', height=height, width=width, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(west, north, cell, cell), nodata=-9999.0) as ds:
        ds.write(values.astype('float32'), 1)


class TileKeyTests(unittest.TestCase):
    def test_names_use_south_west_corner(self):
        name, url = atlas_glo30.tile_key(-23.55, -46.63)  # Sao Paulo centre
        self.assertEqual(name, 'Copernicus_DSM_COG_10_S24_00_W047_00_DEM')
        self.assertEqual(url, f'{atlas_glo30.BUCKET}/{name}/{name}.tif')

    def test_northern_eastern_and_exact_corners(self):
        self.assertEqual(atlas_glo30.tile_key(40.0, -74.0)[0], 'Copernicus_DSM_COG_10_N40_00_W074_00_DEM')
        self.assertEqual(atlas_glo30.tile_key(0.5, 0.5)[0], 'Copernicus_DSM_COG_10_N00_00_E000_00_DEM')
        self.assertEqual(atlas_glo30.tile_key(-0.5, 10.2)[0], 'Copernicus_DSM_COG_10_S01_00_E010_00_DEM')


class ReadPointsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / 'fixture.tif'
        # 2 x 2 degrees, 0.5 degree cells: rows run north to south, columns west to east
        values = np.array([[10.0, 20.0, 30.0, 40.0],
                           [11.0, 21.0, 31.0, 41.0],
                           [12.0, 22.0, -9999.0, 42.0],
                           [13.0, 23.0, 33.0, 43.0]])
        write_fixture(self.path, values, west=-47.0, north=-23.0, cell=0.5)

    def tearDown(self):
        self.dir.cleanup()

    def test_samples_nearest_pixel(self):
        # centre of row 0, column 1 -> 20.0; centre of row 3, column 0 -> 13.0
        lon = np.array([-46.25, -46.75])
        lat = np.array([-23.25, -24.75])
        np.testing.assert_allclose(atlas_glo30.read_points(str(self.path), lon, lat), [20.0, 13.0])

    def test_outside_raster_is_nan(self):
        lon = np.array([-46.25, -50.0])   # second point lies west of the raster
        lat = np.array([-23.25, -23.25])
        values = atlas_glo30.read_points(str(self.path), lon, lat)
        self.assertEqual(values[0], 20.0)
        self.assertTrue(np.isnan(values[1]))

    def test_nodata_cell_is_nan(self):
        # row 2 (lat -24.0 to -24.5 band), column 2 (lon -46.0 to -45.5) is nodata
        values = atlas_glo30.read_points(str(self.path), np.array([-45.75]), np.array([-24.25]))
        self.assertTrue(np.isnan(values[0]))


class ReadWindowTests(unittest.TestCase):
    def test_each_point_is_a_one_pixel_window_read(self):
        # The raster must never be read whole: every read asks for a single pixel window.
        import rasterio
        from unittest import mock
        dir_ = tempfile.TemporaryDirectory()
        self.addCleanup(dir_.cleanup)
        path = Path(dir_.name) / 'fixture.tif'
        write_fixture(path, np.arange(16, dtype=float).reshape(4, 4), west=-47.0, north=-23.0, cell=0.5)
        real_open = rasterio.open
        windows = []

        class Recording:
            def __init__(self, ds):
                self._ds = ds
                self.height, self.width = ds.height, ds.width

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return self._ds.close()

            def index(self, x, y):
                return self._ds.index(x, y)

            def read(self, *args, **kwargs):
                windows.append(kwargs.get('window'))
                return self._ds.read(*args, **kwargs)

        with mock.patch.object(rasterio, 'open', lambda src: Recording(real_open(src))):
            values = atlas_glo30.read_points(str(path), np.array([-46.75, -46.25]), np.array([-23.25, -23.75]))
        self.assertEqual(len(windows), 2)
        for window in windows:
            self.assertEqual((window.width, window.height), (1, 1))
        np.testing.assert_allclose(values, [0.0, 5.0])


class ReadBlockTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / 'fixture.tif'
        values = np.array([[10.0, 20.0, 30.0, 40.0],
                           [11.0, 21.0, 31.0, 41.0],
                           [12.0, 22.0, -9999.0, 42.0],
                           [13.0, 23.0, 33.0, 43.0]])
        write_fixture(self.path, values, west=-47.0, north=-23.0, cell=0.5)

    def test_matches_read_points_and_reads_once(self):
        import rasterio
        from unittest import mock
        real_open = rasterio.open
        reads = []

        class Recording:
            def __init__(self, ds):
                self._ds = ds
                self.height, self.width = ds.height, ds.width

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return self._ds.close()

            def index(self, x, y):
                return self._ds.index(x, y)

            def read(self, *args, **kwargs):
                reads.append(kwargs.get('window'))
                return self._ds.read(*args, **kwargs)

        lon = np.array([-46.25, -46.75, -45.75, -50.0, -46.25])   # the last point is outside the raster
        lat = np.array([-23.25, -24.75, -24.25, -23.25, -23.75])
        expected = atlas_glo30.read_points(str(self.path), lon, lat)
        with mock.patch.object(rasterio, 'open', lambda src: Recording(real_open(src))):
            values = atlas_glo30.read_block(str(self.path), lon, lat)
        self.assertEqual(len(reads), 1)
        np.testing.assert_allclose(values, expected)           # NaN positions match too
        self.assertTrue(np.isnan(values[2]))                    # nodata cell
        self.assertTrue(np.isnan(values[3]))                    # outside the raster

    def test_grid_shape_is_kept_and_empty_input_is_empty(self):
        lon = np.array([[-46.25, -46.75], [-46.25, -46.75]])
        lat = np.array([[-23.25, -23.25], [-23.75, -24.75]])
        values = atlas_glo30.read_block(str(self.path), lon, lat)
        self.assertEqual(values.shape, (2, 2))
        np.testing.assert_allclose(values, atlas_glo30.read_points(str(self.path), lon, lat))
        self.assertEqual(atlas_glo30.read_block(str(self.path), np.array([]), np.array([])).shape, (0,))


class SampleTests(unittest.TestCase):
    def test_default_reader_reads_each_tile_once_and_matches_read_points(self):
        import rasterio
        from unittest import mock
        dir_ = tempfile.TemporaryDirectory()
        self.addCleanup(dir_.cleanup)
        path = Path(dir_.name) / 'fixture.tif'
        values = np.array([[10.0, 20.0, 30.0, 40.0],
                           [11.0, 21.0, 31.0, 41.0],
                           [12.0, 22.0, -9999.0, 42.0],
                           [13.0, 23.0, 33.0, 43.0]])
        write_fixture(path, values, west=-47.0, north=-23.0, cell=0.5)
        real_open = rasterio.open
        opened = []

        def open_fixture(source):
            opened.append(source)            # every /vsicurl URL is answered by the local fixture
            return real_open(path)

        lon = np.array([[-46.25, -46.75], [-46.25, -45.75]])
        lat = np.array([[-23.25, -23.75], [-24.25, -24.25]])   # last point: row 2, column 2 is nodata
        with mock.patch.object(rasterio, 'open', open_fixture):
            values_out = atlas_glo30.sample(lon, lat)
        expected = atlas_glo30.read_points(str(path), lon, lat)
        self.assertEqual(values_out.shape, (2, 2))
        np.testing.assert_allclose(values_out, expected)     # NaN for the nodata cell, in the same place
        self.assertTrue(np.isnan(values_out[1, 1]))
        self.assertEqual(len(opened), len({atlas_glo30.tile_key(a, b)[1] for a, b in zip(lat.ravel(), lon.ravel())}))

    def test_groups_points_per_tile_and_marks_missing_tiles_nan(self):
        calls = []

        def opener(source, lons, lats):
            calls.append((source, len(lons)))
            if 'W048_00' in source:
                raise OSError('404 Not Found')
            return np.full(len(lons), 500.0)

        lon = np.array([-46.6, -46.1, -47.9])
        lat = np.array([-23.5, -23.9, -23.1])
        values = atlas_glo30.sample(lon, lat, opener=opener)
        np.testing.assert_allclose(values[:2], [500.0, 500.0])
        self.assertTrue(np.isnan(values[2]))
        self.assertEqual(len(calls), 2)                      # one open per tile, not per point
        self.assertTrue(all(src.startswith('/vsicurl/https://') for src, _ in calls))


class PrepareTests(unittest.TestCase):
    LON, LAT, SIZE = -46.63, -23.55, 16  # Sao Paulo centre; the smallest bounded chart

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.patch = unittest.mock.patch('aws_terrain.require_preparation_capacity', return_value=0)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.dir.cleanup()

    @staticmethod
    def ramp(lons, lats):
        return 500.0 + 10.0 * (lats - lats.min()) + 0.5 * (lons - lons.min()) * 100

    def test_writes_the_same_files_as_the_terrarium_path(self):
        import hashlib
        import json
        out = self.root / 'tile'
        atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, sampler=self.ramp)
        for name in ('elevation.tif', 'rasters.npz', 'osm-ways.json', 'cook-buildings-2022.json', 'sources.json'):
            self.assertTrue((out / name).is_file(), name)
        meta = json.loads((out / 'sources.json').read_text())
        self.assertEqual(meta['elevation_sha256'], hashlib.sha256((out / 'elevation.tif').read_bytes()).hexdigest())
        self.assertEqual(meta['rasters_sha256'], hashlib.sha256((out / 'rasters.npz').read_bytes()).hexdigest())
        self.assertEqual(meta['elevation_source'], atlas_glo30.SOURCE_LABEL)
        self.assertEqual(meta['elevation_licence'], atlas_glo30.LICENSE)
        self.assertEqual(meta['elevation_attribution'], atlas_glo30.ATTRIBUTION)
        self.assertNotIn('elevation_interpolated_cells', meta)
        self.assertTrue(meta['elevation_assets'])
        self.assertTrue(all(a['url'].startswith(atlas_glo30.BUCKET) for a in meta['elevation_assets']))
        lo, hi = meta['elevation_range_m']
        self.assertLess(lo, hi)

    def test_raster_holds_the_sampled_values(self):
        import rasterio
        out = self.root / 'tile'
        atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, sampler=self.ramp)
        with rasterio.open(out / 'elevation.tif') as ds:
            grid = ds.read(1)
        self.assertEqual(grid.shape, (self.SIZE, self.SIZE))
        self.assertTrue(np.isfinite(grid).all())

    def test_missing_value_refuses_and_writes_nothing(self):
        out = self.root / 'tile'

        def with_gap(lons, lats):
            values = self.ramp(lons, lats)
            values[0, 0] = np.nan
            return values

        with self.assertRaises(ValueError):
            atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, sampler=with_gap)
        self.assertFalse(out.exists())

    def test_nodata_value_refuses(self):
        out = self.root / 'tile'
        with self.assertRaises(ValueError):
            atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out,
                                sampler=lambda lons, lats: np.full(lons.shape, -9999.0))
        self.assertFalse(out.exists())

    def test_interpolated_prepare_records_the_blend_and_its_resampling(self):
        import json
        out = self.root / 'tile'
        atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, fallback_zooms=(14,), sampler=self.ramp)
        meta = json.loads((out / 'sources.json').read_text())
        self.assertEqual(meta['elevation_interpolated_cells'], self.SIZE * self.SIZE)
        self.assertIn('Bilinear', meta['resampling'])
        self.assertEqual(meta['elevation_licence'], atlas_glo30.LICENSE)

    def test_interpolated_prepare_refuses_when_too_few_cells_blend(self):
        out = self.root / 'tile'

        def stripes(lons, lats):  # neighbouring pixel columns alternate 100 / 400: no corner set agrees, nothing blends
            return np.where(np.floor(lons * 3600) % 2 == 0, 100.0, 400.0)

        with self.assertRaises(ValueError):
            atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, fallback_zooms=(14,), sampler=stripes)
        self.assertFalse(out.exists())

    def test_existing_destination_is_refused(self):
        out = self.root / 'tile'
        out.mkdir()
        with self.assertRaises(FileExistsError):
            atlas_glo30.prepare(self.LON, self.LAT, self.SIZE, out, sampler=self.ramp)


class BilinearTests(unittest.TestCase):
    LON, LAT = -46.63, -23.55

    @staticmethod
    def ramp(lons, lats):
        return 500.0 + 10.0 * (lats + 30.0) + 100.0 * (lons + 50.0)

    def test_linear_surface_is_reproduced_and_every_point_blends(self):
        lon, lat = np.meshgrid(np.linspace(self.LON, self.LON + 0.01, 6), np.linspace(self.LAT, self.LAT + 0.01, 6))
        out, count = atlas_glo30.bilinear(lon, lat, np.full(lon.shape, -1.0), sampler=self.ramp)
        np.testing.assert_allclose(out, self.ramp(lon, lat), rtol=0, atol=1e-6)
        self.assertEqual(count, lon.size)

    def test_cliff_between_corners_keeps_the_nearest_pixel(self):
        centres, _, _ = atlas_glo30._pixel_frame(np.array([self.LON]), np.array([self.LAT]))
        cut = centres[0][0] + 0.5 / atlas_glo30.PIXELS_PER_DEGREE  # between the 00 and 10 centres

        def step(lons, lats):
            return np.where(lons > cut, 400.0, 100.0)

        lon, lat = np.array([self.LON]), np.array([self.LAT])
        out, count = atlas_glo30.bilinear(lon, lat, np.array([123.0]), sampler=step)
        np.testing.assert_allclose(out, [123.0])
        self.assertEqual(count, 0)

    def test_missing_corner_keeps_the_nearest_pixel(self):
        lon, lat = np.array([self.LON]), np.array([self.LAT])
        out, count = atlas_glo30.bilinear(lon, lat, np.array([77.0]),
                                          sampler=lambda a, b: np.full(a.shape, np.nan))
        np.testing.assert_allclose(out, [77.0])
        self.assertEqual(count, 0)


if __name__ == '__main__':
    unittest.main()
