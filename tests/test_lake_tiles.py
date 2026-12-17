"""Lake water tiles: bed from the bathymetry crop, deterministic chunks, index digests."""
import copy
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import lake_tiles as lt  # noqa: E402
from contributions import chunk_digest  # noqa: E402
from inspect_world import chunks  # noqa: E402

FRAME = {'crs': '+proj=tmerc +lat_0=41.8972 +lon_0=-87.62443 +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m',
         'west': -32, 'north': 33}
FIXTURE = Path(__file__).resolve().parent / 'fixtures/anvil/water-tower-r.0.0.region'


def crop(folder, depth_m):
    grid = np.full((4, 4), int(depth_m * 10), '<i2')
    (Path(folder) / 'bathymetry.bin.gz').write_bytes(gzip.compress(grid.tobytes()))
    (Path(folder) / 'bathymetry.json').write_text(json.dumps(
        {'width': 4, 'height': 4, 'west': -87.64443, 'north': 41.9172, 'step_deg': 0.01, 'scale': 0.1}))


class LakeTileTests(unittest.TestCase):
    def test_bed_follows_depth_and_clamps_at_the_world_floor(self):
        with tempfile.TemporaryDirectory() as folder:
            crop(folder, -50)
            bed, clamped = lt.Bathymetry(folder, FRAME).bed(0, 0)
            self.assertTrue((bed == 10).all())
            self.assertEqual(clamped, 0)
            crop(folder, -300)
            bed, clamped = lt.Bathymetry(folder, FRAME).bed(0, 0)
            self.assertTrue((bed == lt.MIN_Y + lt.BED_DEPTH - 1).all())
            self.assertEqual(clamped, lt.TILE * lt.TILE)

    def test_chunk_holds_sand_bed_water_and_air(self):
        _, sample, _ = next(chunks(FIXTURE))
        tag = lt.chunk_tag(copy.deepcopy(sample), 3, 4, np.full((16, 16), 10))
        self.assertEqual((int(tag['xPos']), int(tag['zPos'])), (3, 4))
        palettes = {int(s['Y']): [str(p['Name']) for p in s['block_states']['palette']] for s in tag['sections']}
        self.assertEqual(palettes[1], ['minecraft:water'])
        self.assertEqual(palettes[0], ['minecraft:air', 'minecraft:sand', 'minecraft:water'])
        self.assertEqual(palettes[3], ['minecraft:air', 'minecraft:water'])
        self.assertNotIn(-1, palettes)

    def test_rebuilding_a_tile_gives_the_same_chunks(self):
        _, sample, _ = next(chunks(FIXTURE))
        with tempfile.TemporaryDirectory() as folder:
            crop(folder, -40)
            bathy = lt.Bathymetry(folder, FRAME)
            first, bed, _ = lt.region_bytes(bathy, copy.deepcopy(sample), '0_0', folder)
            second, _, _ = lt.region_bytes(bathy, copy.deepcopy(sample), '0_0', folder)
            self.assertEqual(chunk_digest(first), chunk_digest(second))
            self.assertEqual(bed, [20, 20])

    def test_only_features_above_the_water_keep_a_tile_out(self):
        self.assertFalse(lt.submerged({'man_made': 'breakwater'}))
        self.assertFalse(lt.submerged({'man_made': 'crib', 'seamark:type': 'light_minor'}))
        self.assertFalse(lt.submerged({'source': 'bing'}))  # shoreline way
        self.assertTrue(lt.submerged({'waterway': 'fairway'}))
        self.assertTrue(lt.submerged({'seamark:type': 'cable_submarine'}))
        self.assertTrue(lt.submerged({'man_made': 'pipeline', 'location': 'underwater'}))

    def test_a_way_marks_every_tile_it_crosses(self):
        to_lonlat = lt.Transformer.from_crs(FRAME['crs'], 'EPSG:4326', always_xy=True)

        def point(x, z):
            lon, lat = to_lonlat.transform(FRAME['west'] + x, FRAME['north'] - z)
            return {'lon': lon, 'lat': lat}
        pier = {'type': 'way', 'tags': {'man_made': 'pier'}, 'geometry': [point(100, 100), point(1900, 100)]}
        cable = {'type': 'way', 'tags': {'seamark:type': 'cable_submarine'}, 'geometry': [point(100, 900), point(1900, 900)]}
        light = {'type': 'node', 'tags': {'man_made': 'lighthouse'}, **point(-300, 2000)}
        self.assertEqual(lt.touched(FRAME, [pier, cable, light]), {'0_0', '1_0', '2_0', '3_0', '-1_3'})

    def test_boundary_lines_across_the_water_do_not_keep_tiles_out(self):
        to_lonlat = lt.Transformer.from_crs(FRAME['crs'], 'EPSG:4326', always_xy=True)

        def point(x, z):
            lon, lat = to_lonlat.transform(FRAME['west'] + x, FRAME['north'] - z)
            return {'lon': lon, 'lat': lat}
        state_line = {'type': 'way', 'geometry': [point(100, 100), point(30100, 100)]}
        harbour = {'type': 'way', 'geometry': [point(100, 900), point(300, 900), point(300, 1100), point(100, 900)]}
        jetty = {'type': 'way', 'geometry': [point(x, 2000) for x in range(100, 1300, 200)]}
        self.assertEqual(lt.touched(FRAME, [state_line, harbour, jetty]), {'0_1', '0_2', '0_3', '1_3', '2_3'})


if __name__ == '__main__':
    unittest.main()
