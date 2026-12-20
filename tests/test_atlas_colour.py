"""Atlas colour: Sentinel-2 cloud-free median, per-tile crops, and roof and ground blocks from it (offline)."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_colour  # noqa: E402

PLAN = {'frame': {'crs': 'EPSG:32723'},
        'atlas': {'envelope': {'west': 330000.0, 'east': 331000.0, 'south': 7390000.0, 'north': 7391000.0}}}
# Mean texture colours of the concrete blocks (as material_router.texture_colors reads them from the jar).
PALETTE = {'white_concrete': (207, 213, 214), 'light_gray_concrete': (125, 125, 115),
           'gray_concrete': (55, 58, 62), 'black_concrete': (8, 10, 15), 'brown_concrete': (96, 60, 32),
           'red_concrete': (142, 33, 33), 'orange_concrete': (224, 97, 1)}
NAN = np.nan


def scene(item, crs, west, north, width, height):
    """A fake read_scene: each item carries constant reflectance, and cloud (NaN) over its left half if cloudy."""
    out = np.empty((3, height, width), np.float32)
    out[:] = np.asarray(item['rgb'], np.float32)[:, None, None]
    if item.get('cloudy'):
        out[:, :, :width // 2] = NAN
    return out


class Compose(unittest.TestCase):
    def test_the_median_skips_cloud_and_counts_clear_scenes(self):
        clear = np.full((3, 2, 2), 0.10, np.float32)
        brighter = np.full((3, 2, 2), 0.30, np.float32)
        cloudy = np.full((3, 2, 2), 0.90, np.float32)
        cloudy[:, 0, 0] = NAN  # the cloud mask removed one cell; elsewhere a clear but bright scene
        median, count = atlas_colour.compose([clear, brighter, cloudy], (2, 2))
        self.assertEqual(median.dtype, np.uint16)
        self.assertEqual(median[:, 0, 0].tolist(), [2000] * 3)   # median of 0.10 and 0.30
        self.assertEqual(median[:, 1, 1].tolist(), [3000] * 3)   # median of 0.10, 0.30, 0.90
        self.assertEqual(count.tolist(), [[2, 3], [3, 3]])

    def test_a_cell_with_one_band_missing_is_not_clear(self):
        partial = np.full((3, 1, 1), 0.2, np.float32)
        partial[1] = NAN
        median, count = atlas_colour.compose([partial], (1, 1))
        self.assertEqual(count.tolist(), [[0]])
        self.assertEqual(median.ravel().tolist(), [0, 0, 0])

    def test_no_scenes_is_an_unobserved_page(self):
        median, count = atlas_colour.compose([], (3, 4))
        self.assertEqual(median.shape, (3, 3, 4))
        self.assertFalse(count.any())


def _assets(**hrefs):
    """A STAC item's assets: every band and the scene classification, with an href each unless overridden."""
    names = ('scl', 'red', 'green', 'blue')
    return {name: {'href': hrefs.get(name, f'https://example.test/{name}.tif')} for name in names}


class Search(unittest.TestCase):
    def test_a_scene_whose_needed_asset_is_not_an_https_url_is_skipped(self):
        features = [{'id': 'EMPTY_SCL', 'properties': {'eo:cloud_cover': 0}, 'assets': _assets(scl='')},
                    {'id': 'S3_RED', 'properties': {'eo:cloud_cover': 0},
                     'assets': _assets(red='s3://sentinel-s2-l2a/tiles/50/T/MK/B04.jp2')},
                    {'id': 'NO_BLUE', 'properties': {'eo:cloud_cover': 1}, 'assets': {
                        k: v for k, v in _assets().items() if k != 'blue'}},
                    {'id': 'OK', 'properties': {'eo:cloud_cover': 5}, 'assets': _assets()}]

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def opener(request, timeout):
            return Response(json.dumps({'features': features}).encode())
        import datetime
        items = atlas_colour.search((-46.7, -23.6, -46.6, -23.5), today=datetime.date(2026, 12, 18), opener=opener)
        self.assertEqual([item['id'] for item in items], ['OK'])

    def test_the_query_asks_for_the_clearest_scenes_over_the_box(self):
        sent = {}

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def opener(request, timeout):
            sent.update(json.loads(request.data), url=request.full_url)
            features = [{'id': f'S{i}', 'properties': {'eo:cloud_cover': c}, 'assets': _assets()}
                        for i, c in enumerate([9, 1, 5])]
            return Response(json.dumps({'features': features}).encode())
        import datetime
        items = atlas_colour.search((-46.7, -23.6, -46.6, -23.5), today=datetime.date(2026, 12, 18), opener=opener)
        self.assertEqual([item['id'] for item in items], ['S1', 'S2', 'S0'])
        self.assertEqual(sent['url'], atlas_colour.STAC)
        self.assertEqual(sent['collections'], ['sentinel-2-l2a'])
        self.assertEqual(sent['bbox'], [-46.7, -23.6, -46.6, -23.5])
        self.assertEqual(sent['datetime'], '2024-12-18T00:00:00Z/2026-12-18T00:00:00Z')
        self.assertEqual(sent['query'], {'eo:cloud_cover': {'lt': atlas_colour.MAX_CLOUD}})

    def test_reflectance_scale_and_offset_come_from_the_asset(self):
        asset = {'raster:bands': [{'nodata': 0, 'scale': 0.0001, 'offset': -0.1}]}
        self.assertEqual(atlas_colour.scale_offset(asset), (0.0001, -0.1))
        self.assertEqual(atlas_colour.scale_offset({}), (0.0001, 0.0))
        applied = {'earthsearch:boa_offset_applied': True}  # the pixels already carry the offset
        self.assertEqual(atlas_colour.scale_offset(asset, applied), (0.0001, 0.0))
        self.assertEqual(atlas_colour.scale_offset(asset, {'earthsearch:boa_offset_applied': False}), (0.0001, -0.1))


class Page(unittest.TestCase):
    def built(self, items):
        return np.load(io.BytesIO(atlas_colour.build(PLAN, items=items, reader=scene)))

    def test_the_page_grid_is_the_envelope_plus_halo_at_10_m(self):
        crs, west, north, width, height = atlas_colour.page_grid(PLAN)
        self.assertEqual((crs, west, north), ('EPSG:32723', 329936.0, 7391064.0))
        self.assertEqual((width, height), (113, 113))

    def test_build_keeps_the_median_scenes_and_version(self):
        data = self.built([{'id': 'B', 'rgb': (0.2, 0.1, 0.05)}, {'id': 'A', 'rgb': (0.1, 0.1, 0.1), 'cloudy': True}])
        self.assertEqual(str(data['version']), atlas_colour.VERSION)
        self.assertEqual(data['scenes'].tolist(), ['A', 'B'])
        self.assertEqual(data['reflectance'][:, 0, -1].tolist(), [1500, 1000, 750])  # both scenes clear
        self.assertEqual(data['reflectance'][:, 0, 0].tolist(), [2000, 1000, 500])   # only B clear
        self.assertEqual(int(data['count'][0, 0]), 1)
        self.assertEqual(int(data['count'][0, -1]), 2)

    def test_tile_colour_is_on_the_tile_grid_and_crop_records_source_and_licence(self):
        page = self.built([{'id': 'S2B_23KKQ_20260103_0_L2A', 'rgb': (0.12, 0.08, 0.06)}])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / atlas_colour.NAME
            out = io.BytesIO()
            np.savez_compressed(out, **{key: page[key] for key in page.files})
            path.write_bytes(out.getvalue())
            source = Path(tmp) / 'source'
            source.mkdir()
            meta = {'size': 512, 'west': 330000.0, 'north': 7391000.0}
            (source / 'sources.json').write_text(json.dumps(meta))
            record = atlas_colour.crop(path, source)
            rgb, observed = atlas_colour.load(source)
            self.assertEqual(rgb.shape, (512, 512, 3))
            self.assertTrue(observed.all())
            self.assertEqual(rgb[0, 0].tolist(), atlas_colour.display([1200, 800, 600]).tolist())
            written = json.loads((source / 'sources.json').read_text())['colour']
            self.assertEqual(written, record)
            self.assertEqual(record['version'], atlas_colour.VERSION)
            self.assertIn('Sentinel-2 L2A', record['source'])
            self.assertIn('Copernicus', record['license'])
            self.assertEqual(record['scenes'], ['S2B_23KKQ_20260103_0_L2A'])
            self.assertEqual(record['observed_cells'], 512 * 512)
            with self.assertRaises(ValueError):  # a tile beyond the page halo
                atlas_colour.tile_colour(path, {'size': 512, 'west': 331000.0, 'north': 7391000.0})

    def test_a_wrong_version_is_an_error(self):
        page = self.built([])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / atlas_colour.NAME
            np.savez(path, **{**{key: page[key] for key in page.files}, 'version': np.array('old')})
            with self.assertRaises(ValueError):
                atlas_colour.tile_colour(path, {'size': 16, 'west': 330000.0, 'north': 7391000.0})


class Blocks(unittest.TestCase):
    def test_display_is_monotonic_and_clipped(self):
        values = atlas_colour.display(np.array([0, 500, 1000, 2000, 4000, 9000]))
        self.assertEqual(values[0], 0)
        self.assertEqual(values[-2:].tolist(), [255, 255])
        self.assertTrue((np.diff(values.astype(int)) >= 0).all())

    def test_green_reads_vegetation_not_grey_or_red(self):
        rgb = np.array([[[60, 90, 50], [120, 120, 118], [150, 90, 70], [80, 84, 82]]], np.uint8)
        self.assertEqual(atlas_colour.green(rgb).tolist(), [[True, False, False, False]])

    def test_roofs_take_the_nearest_concrete_and_need_observed_cells(self):
        rgb = np.zeros((4, 4, 3), np.uint8)
        rgb[:] = (190, 90, 30)  # ceramic tile roofs
        mask = np.zeros((4, 4), bool)
        mask[:2, :2] = True
        observed = np.ones((4, 4), bool)
        block, colour = atlas_colour.roof_block(rgb, observed, mask, PALETTE)
        self.assertEqual((block, colour), ('orange_concrete', [190, 90, 30]))
        rgb[:] = (130, 128, 120)
        self.assertEqual(atlas_colour.roof_block(rgb, observed, mask, PALETTE)[0], 'light_gray_concrete')
        observed[:2, :2] = False
        observed[0, 0] = True
        self.assertEqual(atlas_colour.roof_block(rgb, observed, mask, PALETTE), (None, None))

    def test_roof_blocks_are_in_the_world_palette(self):
        import metric_world
        for block in (*atlas_colour.ROOF_BLOCKS, atlas_colour.PAVED_BLOCK):
            self.assertIn(block, metric_world.BLOCK)


class Registry(unittest.TestCase):
    def test_the_colour_layer_is_a_page_layer(self):
        import atlas_page
        self.assertIs(atlas_page.PAGE_LAYERS['colour'], atlas_colour)
        stale = {'state': 'complete', 'terrain': atlas_page.TERRAIN_VERSION,
                 **{key: layer.VERSION for key, layer in atlas_page.PAGE_LAYERS.items()}, 'colour': None}
        self.assertFalse(atlas_page.done(stale))  # a finished page without colour is rebuilt in place
        self.assertTrue(atlas_page.done({**stale, 'colour': atlas_colour.VERSION}))

    def test_browser_builds_fetch_the_colour_index(self):
        import browser_build
        self.assertIn(atlas_colour.NAME, browser_build.index_names({'colour': atlas_colour.VERSION}))
        self.assertNotIn(atlas_colour.NAME, browser_build.index_names({}))

    def test_the_source_is_recorded_with_its_licence(self):
        sources = json.loads((Path(__file__).resolve().parents[1] / 'configs/detail-sources.json').read_text())
        entry = next(s for s in sources['sources'] if s['id'] == 'sentinel-2-l2a')
        self.assertEqual(entry['status'], 'in_use')
        self.assertIn('atlas_colour.py', entry['code'])
        self.assertIn('Copernicus', entry['licence'])


if __name__ == '__main__':
    unittest.main()
