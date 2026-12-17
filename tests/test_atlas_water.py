"""Atlas water: sea mask from coastline land polygons, bathymetry beds, lake levels and islands (offline)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from affine import Affine
import numpy as np
from pyproj import Transformer
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_cover  # noqa: E402
import atlas_water  # noqa: E402
import aws_terrain  # noqa: E402

CRS = 'EPSG:32610'
WEST, NORTH, SIZE = 550_000, 4_180_000, 64
FRAME = {'crs': CRS, 'west': WEST, 'north': NORTH, 'vertical_offset_m': 62,
         'dimension_min_y': -64, 'dimension_height': 1024}
TO_LONLAT = Transformer.from_crs(CRS, 4326, always_xy=True)


def way(way_id, tags, local):
    """A closed way from tile-local (x east, z south) metres."""
    xs, zs = zip(*local)
    lon, lat = TO_LONLAT.transform(np.asarray(xs) + WEST, NORTH - np.asarray(zs))
    return {'id': way_id, 'tags': tags, 'closed': True, 'coordinates': list(zip(map(float, lon), map(float, lat)))}


def square(x0, z0, x1, z1):
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)]


class OceanFillTests(unittest.TestCase):
    def test_ocean_layers_end_at_sea_level(self):
        for min_y in (-64, -2032):
            layers = atlas_water.ocean_layers(min_y)
            self.assertEqual(min_y + sum(h for _, h in layers) - 1, 0)
            self.assertEqual(layers[-1], ('water', -atlas_water.OCEAN_FILL_FLOOR_Y))
        with self.assertRaises(ValueError):
            atlas_water.ocean_layers(-16)


class WaterModelTests(unittest.TestCase):
    def test_published_v1_plans_build_and_unknown_models_are_refused(self):
        atlas_water.check_model('sea-level-v1')
        atlas_water.check_model(atlas_water.VERSION)
        with self.assertRaises(ValueError):
            atlas_water.check_model('sea-level-v0')


class TerrainRepairTests(unittest.TestCase):
    def test_corrupt_zoom15_pixels_take_the_coarser_observation(self):
        tile = np.full((4, 4), 2.0)
        tile[1, 1], tile[2, 3] = -14940.0, -4773.0           # the New York artifacts
        tile[0, 0] = 60.0                                     # a real 58 m cliff pixel stays
        z14, z12 = np.full((4, 4), 1.0), np.full((4, 4), 3.0)
        repaired, count = atlas_water.repair_terrain(tile, [z14, z12])
        self.assertEqual(count, 2)
        self.assertEqual(repaired[1, 1], 2.0)                 # -14940 is impossible: median of 1, 3
        self.assertEqual(repaired[0, 0], 60.0)
        self.assertTrue(np.all(repaired[tile == 2.0] == 2.0))

    def test_two_corrupt_zooms_are_outvoted_and_impossible_depths_ignored(self):
        tile = np.array([[-14940.0, 5.0]])
        coarse = [np.array([[-13924.0, 5.0]]), np.array([[-12000.0, 5.0]]), np.array([[2.0, 5.0]]),
                  np.array([[3.0, 5.0]])]
        repaired, count = atlas_water.repair_terrain(tile, coarse)
        self.assertEqual((repaired[0, 0], count), (2.5, 1))

    def test_underwater_pixels_far_deeper_than_every_zoom_are_artifacts(self):
        tile = np.array([[-157.0, -40.0, 120.0]])           # artifact, real 40 m sea floor, real hill
        coarse = [np.array([[-3.0, -12.0, 60.0]])] * 6
        repaired, count = atlas_water.repair_terrain(tile, coarse)
        self.assertEqual(count, 1)
        self.assertEqual(repaired.tolist(), [[-3.0, -40.0, 120.0]])


class AtlasWaterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / 'sources'
        self.source.mkdir()
        elevation = np.full((SIZE, SIZE), 6.0, np.float32)
        elevation[:, 32:] = -20.0                  # east half: sea floor 20 m down
        elevation[60:, 60:] = -400.0               # a trench below the dimension floor
        cover = np.zeros((SIZE, SIZE), np.uint8)
        cover[44:55, 22:32] = atlas_water.COVER_WATER       # an unmapped 110-cell pond
        cover[2, 40:42] = atlas_water.COVER_WATER           # a 2-cell speck (in the sea anyway)
        cover[58, 2:4] = atlas_water.COVER_WATER            # a 2-cell speck on land
        elevation[34:39, :32] = np.array([7.0, 6.5, 6.0, 6.5, 7.0], np.float32)[:, None]  # a small valley
        aws_terrain.write_rasters(self.source / 'rasters.npz', elevation, cover)
        with rasterio.open(self.source / 'elevation.tif', 'w', driver='GTiff', width=SIZE, height=SIZE, count=1,
                           dtype='float32', crs=CRS, transform=Affine(1, 0, WEST, 0, -1, NORTH)) as tif:
            tif.write(elevation, 1)
        (self.source / 'sources.json').write_text(json.dumps(
            {'size': SIZE, 'west': WEST, 'north': NORTH, 'crs': CRS, 'elevation_raster': 'elevation.tif',
             'missing_layers': ['water-surface semantics']}))
        self.ways = [
            way('coast', {'earthcraft:land': 'land'}, square(-10, -10, 32, 74)),
            way('lake', {'natural': 'water', 'water': 'lake'}, square(2, 2, 30, 30)),
            way('lake~hole0', {'earthcraft:hole': 'water'}, square(24, 24, 28, 28)),
            way('marsh', {'natural': 'wetland'}, square(4, 40, 20, 56)),
            way('road', {'highway': 'primary'}, [(0, 30), (30, 30)]) | {'closed': False},
            way('stream', {'waterway': 'stream'}, [(0, 36.5), (31, 36.5)]) | {'closed': False},
            way('culvert', {'waterway': 'ditch', 'tunnel': 'culvert'}, [(0, 62), (31, 62)]) | {'closed': False},
        ]

    def coarse(self, meta, zoom, cache):
        with np.load(self.source / 'rasters.npz') as data:   # coarser zooms agree with the tile
            return data['elevation'].astype(float)

    def tearDown(self):
        self.tmp.cleanup()

    def run_apply(self):
        with mock.patch.object(atlas_water, 'lake_surface', return_value=5.5), \
                mock.patch.object(atlas_water, 'zoom_samples', self.coarse):
            drawn, receipt = atlas_water.apply(self.source, self.ways, FRAME, self.tmp.name)
        with np.load(self.source / 'rasters.npz') as data:
            return drawn, receipt, data['elevation'], data['water_surface']

    def test_markers_never_reach_the_builder(self):
        drawn, _, _, _ = self.run_apply()
        self.assertEqual([w['id'] for w in drawn], ['lake', 'marsh', 'road', 'stream', 'culvert'])

    def test_sea_outside_the_land_polygons_uses_bathymetry(self):
        _, receipt, bed, surface = self.run_apply()
        self.assertTrue(np.all(surface[:, 34:58] == 0.0))
        self.assertTrue(np.all(bed[:, 34:58] == -20.0))
        self.assertTrue(np.isnan(surface[40, 10]))          # dry land stays dry, even the marsh
        self.assertEqual(bed[40, 10], 6.0)
        self.assertEqual(receipt['version'], 'sea-level-v2')
        self.assertGreater(receipt['sea_cells'], 0)

    def test_lakes_are_level_deepen_from_the_shore_and_keep_islands_dry(self):
        _, receipt, bed, surface = self.run_apply()
        lake = surface[3:29, 3:29]
        inside = np.isfinite(lake)
        self.assertTrue(np.all(lake[inside] == 5.5))
        self.assertTrue(np.isnan(surface[25, 25]))           # island
        self.assertLess(bed[14, 14], bed[3, 3])              # deeper away from the shore
        self.assertEqual(5.5 - bed[3, 3], atlas_water.MIN_DEPTH_M)
        self.assertTrue(np.all(5.5 - bed[3:29, 3:29][inside] <= atlas_water.LAKE_MAX_DEPTH_M))
        self.assertEqual(receipt['lakes'][0]['id'], 'lake')

    def test_centreline_rivers_get_a_channel_at_the_valley_floor(self):
        _, receipt, bed, surface = self.run_apply()
        channel = surface[35:38, 2:30]
        self.assertTrue(np.all(channel == 6.0))              # the valley floor, never above the banks
        self.assertTrue(np.all(bed[35:38, 2:30] <= 5.0))     # stream depth 1 m
        self.assertTrue(np.isnan(surface[33, 10]) and np.isnan(surface[39, 10]))  # 3 m wide
        self.assertTrue(np.all(np.isnan(surface[61:63, 2:30])))  # culverts stay dry
        self.assertEqual([r['id'] for r in receipt['rivers']], ['stream'])
        self.assertEqual(receipt['river_cells'], receipt['rivers'][0]['cells'])

    def test_worldcover_water_fills_unmapped_ponds_but_not_specks(self):
        _, receipt, bed, surface = self.run_apply()
        self.assertTrue(np.all(surface[44:55, 22:32] == 6.0))
        self.assertTrue(np.all(bed[44:55, 22:32] == 5.0))
        self.assertTrue(np.all(np.isnan(surface[58, 2:4])))
        self.assertEqual(receipt['cover_water_cells'], 110)

    def cover_index(self, grid, *, version=atlas_cover.VERSION, west=WEST, north=NORTH, res=1.0):
        """A page land cover file (atlas_cover's format) holding grid at res metres from (west, north)."""
        path = Path(self.tmp.name) / 'worldcover.npz'
        np.savez_compressed(path, classes=grid, west=np.float64(west), north=np.float64(north),
                            res=np.float64(res), version=np.array(version))
        return path

    def test_plans_without_land_cover_keep_the_zero_raster(self):
        cover = np.zeros((SIZE, SIZE), np.uint8)
        out, label = atlas_water.atlas_cover({'size': SIZE}, cover)
        self.assertIs(out, cover)
        self.assertEqual(label, 'not measured')
        _, receipt, _, _ = self.run_apply()
        self.assertEqual(receipt['cover_source'], 'not measured')

    def test_page_land_cover_feeds_classes_and_water_stays_in_the_patch_logic(self):
        grid = np.zeros((SIZE, SIZE), np.uint8)
        grid[:, :16] = 10                                # tree cover west edge
        grid[44:55, 22:32] = atlas_water.COVER_WATER     # the unmapped 110-cell pond
        grid[58, 2:4] = atlas_water.COVER_WATER          # a 2-cell speck on land
        index = self.cover_index(grid)
        with mock.patch.object(atlas_water, 'lake_surface', return_value=5.5), \
                mock.patch.object(atlas_water, 'zoom_samples', self.coarse):
            _, receipt = atlas_water.apply(self.source, self.ways, FRAME, self.tmp.name, cover_index=index)
        with np.load(self.source / 'rasters.npz') as data:
            stored, surface = data['cover'], data['water_surface']
        self.assertEqual(receipt['cover_water_cells'], 110)
        self.assertEqual(receipt['cover_source'], atlas_cover.SOURCE)
        self.assertTrue(np.all(surface[44:55, 22:32] == 6.0))
        self.assertEqual(int(stored[0, 0]), 10)          # tree cover reaches the surface raster
        self.assertFalse((stored == atlas_water.COVER_WATER).any())  # water is the surface raster's job

    def test_coarse_page_cover_is_sampled_nearest_on_the_tile_grid(self):
        grid = np.array([[10, 40], [30, 60]], np.uint8)  # 32 m cells: four quadrants of the tile
        out = atlas_cover.tile_classes(self.cover_index(grid, res=32.0), {'west': WEST, 'north': NORTH, 'size': SIZE})
        self.assertEqual([int(out[0, 0]), int(out[0, 63]), int(out[63, 0]), int(out[63, 63])], [10, 40, 30, 60])
        self.assertEqual(int(out[31, 31]), 10)
        self.assertEqual(int(out[32, 32]), 60)

    def test_wrong_version_or_a_tile_outside_the_page_is_an_error_not_grass(self):
        grid = np.zeros((SIZE, SIZE), np.uint8)
        meta = {'west': WEST, 'north': NORTH, 'size': SIZE}
        with self.assertRaisesRegex(ValueError, 'not ' + atlas_cover.VERSION):
            atlas_cover.tile_classes(self.cover_index(grid, version='worldcover-old'), meta)
        with self.assertRaisesRegex(ValueError, 'outside the page land cover'):
            atlas_cover.tile_classes(self.cover_index(grid, west=WEST + 8), meta)

    def test_beds_below_the_dimension_floor_are_held_and_counted(self):
        _, receipt, bed, _ = self.run_apply()
        floor = FRAME['dimension_min_y'] + atlas_water.FLOOR_MARGIN - FRAME['vertical_offset_m']
        self.assertEqual(bed[62, 62], floor)
        self.assertEqual(receipt['bed_clamped_cells'], 16)
        self.assertEqual(receipt['bed_clamped_below_m'], -400.0)

    def test_receipt_and_raster_digest_are_recorded(self):
        self.run_apply()
        meta = json.loads((self.source / 'sources.json').read_text())
        self.assertEqual(meta['rasters_sha256'], aws_terrain.digest(self.source / 'rasters.npz'))
        self.assertNotIn('water-surface semantics', meta['missing_layers'])
        self.assertIn('measured lake bathymetry', meta['missing_layers'])
        with rasterio.open(self.source / 'elevation.tif') as bed, \
                rasterio.open(self.source / 'elevation-observed.tif') as observed:
            self.assertEqual(observed.read(1)[62, 62], -400.0)
            self.assertGreater(bed.read(1)[62, 62], -400.0)
        self.assertEqual(meta['elevation_sha256'], aws_terrain.digest(self.source / 'elevation.tif'))


@unittest.skipUnless(os.environ.get('EARTHCRAFT_WORLD_TEMPLATES') and os.environ.get('EARTHCRAFT_CLIENT_JAR'),
                     'Minecraft world templates and client JAR required')
class WaterBuildTests(AtlasWaterTests):
    def test_built_tile_holds_water_from_bed_to_surface_and_verifies(self):
        from inspect_world import chunks
        from metric_world import build
        from verify_metric_world import unpack, verify
        self.run_apply()
        (self.source / 'osm-ways.json').write_text('[]')
        (self.source / 'cook-buildings-2022.json').write_text('{"features": []}')
        world = Path(self.tmp.name) / 'world'
        build(self.source, world, world_frame=FRAME | {'dimension_height': 1024})
        verify(world)
        columns = {}
        for region in (world / 'region').glob('*.mca'):
            for _, tag, _ in chunks(region):
                cx, cz = int(tag['xPos']), int(tag['zPos'])
                for section in tag['sections']:
                    palette = [str(p['Name']).removeprefix('minecraft:') for p in section['block_states']['palette']]
                    if len(palette) == 1:
                        values = np.zeros(4096, int)
                    else:
                        values = unpack(section['block_states']['data'], max(4, (len(palette) - 1).bit_length()), 4096)
                    blocks = np.array(palette)[values].reshape(16, 16, 16)
                    for x, z in ((40, 8), (14, 14), (25, 25), (10, 36), (26, 50)):
                        if (x // 16, z // 16) == (cx, cz):
                            for k in range(16):
                                columns.setdefault((x, z), {})[int(section['Y']) * 16 + k] = blocks[k, z % 16, x % 16]
        sea = columns[(40, 8)]
        self.assertEqual(sea[62], 'water')                    # sea level at y 62 (offset 62)
        self.assertEqual(sea[63], 'air')
        self.assertEqual(sea[62 - 20], 'sand')                # bed at -20 m
        self.assertTrue(all(sea[y] == 'water' for y in range(43, 63)))
        lake = columns[(14, 14)]
        self.assertEqual(lake[67], 'water')                   # lake surface 5.5 m -> y 67
        self.assertEqual(lake[68], 'air')
        stream = columns[(10, 36)]
        self.assertEqual(stream[68], 'water')                 # valley floor 6 m -> y 68
        self.assertEqual(stream[69], 'air')
        self.assertEqual(stream[67], 'sand')                  # 1 m deep
        pond = columns[(26, 50)]
        self.assertEqual((pond[68], pond[69]), ('water', 'air'))
        island = columns[(25, 25)]
        self.assertNotIn('water', set(island.values()))

    def test_sea_level_datum_frame_builds_in_the_full_range_with_ocean_fill(self):
        import nbtlib
        from metric_world import build
        from verify_metric_world import verify
        frame = FRAME | {'vertical_offset_m': 0, 'dimension_min_y': -2032, 'dimension_height': 4064,
                         'unbuilt_fill': atlas_water.OCEAN_FILL}
        with mock.patch.object(atlas_water, 'lake_surface', return_value=5.5), \
                mock.patch.object(atlas_water, 'zoom_samples', self.coarse):
            atlas_water.apply(self.source, self.ways, frame, self.tmp.name)
        (self.source / 'osm-ways.json').write_text('[]')
        (self.source / 'cook-buildings-2022.json').write_text('{"features": []}')
        world = Path(self.tmp.name) / 'world'
        build(self.source, world, world_frame=frame)
        verify(world)
        report = json.loads((world / 'earthcraft.json').read_text())
        self.assertEqual((report['dimension_min_y'], report['dimension_height']), (-2032, 4064))
        self.assertEqual(report['unbuilt_fill'], 'ocean-v1')
        generator = nbtlib.load(world / 'level.dat')['Data']['WorldGenSettings']['dimensions'][
            'minecraft:overworld']['generator']['settings']
        layers = [(str(l['block']), int(l['height'])) for l in generator['layers']]
        self.assertEqual(layers[-1], ('minecraft:water', 40))
        self.assertEqual(sum(h for _, h in layers), 2032 + 1)      # top layer ends at y 0: sea level
        self.assertEqual(str(generator['biome']), 'minecraft:ocean')

    def test_overture_footprints_build_building_cells_with_their_heights(self):
        # Issue #147: an atlas tile whose way index holds Overture buildings must build them.
        from metric_world import build
        from municipal_generate import presentation_ways
        from regional_generate import building_provenance
        from region_expansion import sha
        from verify_metric_world import verify
        drawn, _, _, _ = self.run_apply()
        drawn += [way('tower', {'building': 'office', 'height': '40'}, square(6, 57, 20, 61)),
                  way('shed', {'building': 'yes'}, square(22, 40, 26, 43))]
        ways, estimates = presentation_ways(drawn)
        (self.source / 'osm-ways.json').write_text(json.dumps(ways))
        (self.source / 'presentation-estimates.json').write_text(json.dumps(estimates))
        (self.source / 'cook-buildings-2022.json').write_text('{"features": []}')
        identity = {'source_file': 'overture:2026-11-18.0', 'source_stat': {'release': '2026-11-18.0'}}
        meta = json.loads((self.source / 'sources.json').read_text())
        meta.update(buildings_available=True, building_source_kind='osm-presentation',
                    osm_subset_sha256=sha(self.source / 'osm-ways.json'),
                    presentation_estimates_sha256=sha(self.source / 'presentation-estimates.json'),
                    estimated_attribute_ways=len(estimates), unclassified_ground_block='grass_block',
                    unclassified_ground_policy='Grass display fallback; cover not measured',
                    **building_provenance(ways, estimates, [identity]))
        (self.source / 'sources.json').write_text(json.dumps(meta))
        world = Path(self.tmp.name) / 'world'
        build(self.source, world, world_frame=FRAME)
        checks = verify(world)
        self.assertGreaterEqual(checks['mapped_building_cells'], 14 * 4 + 4 * 3)
        report = json.loads((world / 'earthcraft.json').read_text())
        heights = {b['osm_way']: b['height_m'] for b in report['buildings']}
        self.assertEqual(heights['tower'], 40)                # Overture's measured height, not an estimate
        self.assertEqual(report['building_footprints']['building_ways'], 2)
        self.assertEqual(report['building_footprints']['measured_height_building_ways'], 1)
        self.assertIn('Overture', report['building_geometry'])

    def test_an_all_sea_tile_spawns_on_the_surface_and_verifies(self):
        from metric_world import build
        from verify_metric_world import verify
        self.ways = []                                        # no land polygon: open sea everywhere
        self.run_apply()
        (self.source / 'osm-ways.json').write_text('[]')
        (self.source / 'cook-buildings-2022.json').write_text('{"features": []}')
        world = Path(self.tmp.name) / 'world'
        build(self.source, world, world_frame=FRAME)
        verify(world)
        report = json.loads((world / 'earthcraft.json').read_text())
        self.assertFalse(report['preview_spawn_safe'])
        self.assertEqual(report['spawn'][1], 63)              # standing on the y 62 water surface


if __name__ == '__main__':
    unittest.main()


class CoverMissingTileTests(unittest.TestCase):
    """Only WorldCover's own 404 skips a tile; a blocked host must fail the page."""

    def check(self, effect):
        from unittest import mock
        with mock.patch('urllib.request.urlopen', side_effect=effect):
            return atlas_cover.missing('https://example.invalid/t.tif')

    def test_404_is_ocean(self):
        import urllib.error
        self.assertTrue(self.check(urllib.error.HTTPError('u', 404, 'Not Found', {}, None)))

    def test_blocked_or_offline_is_not(self):
        import urllib.error
        self.assertFalse(self.check(urllib.error.HTTPError('u', 403, 'Forbidden', {}, None)))
        self.assertFalse(self.check(urllib.error.URLError('proxy refused')))
