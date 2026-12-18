"""Atlas canopy trees: tree tops and crowns from a canopy height grid, per-tile crops and blocks (offline)."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_canopy  # noqa: E402

SIZE = 64


def crown(chm, row, col, height, radius):
    """A round crown on a canopy grid: height at the top, falling to 0 at radius."""
    rr, cc = np.indices(chm.shape)
    d = np.hypot(rr - row, cc - col)
    np.maximum(chm, np.where(d <= radius, height * np.sqrt(np.clip(1 - (d / radius) ** 2, 0, 1)), 0), out=chm)


def trees(**columns):
    """A tile_trees() result from equal-length lists."""
    return {key: np.asarray(value, np.int64) for key, value in columns.items()}


class Detect(unittest.TestCase):
    def test_two_crowns_are_two_trees_with_their_heights_and_radii(self):
        chm = np.zeros((80, 80), np.float32)
        crown(chm, 20, 20, 12.0, 5)
        crown(chm, 50, 55, 20.0, 8)
        rows, cols, heights, radius, shape = atlas_canopy.detect(chm)
        found = sorted(zip(rows.tolist(), cols.tolist(), np.round(heights).tolist()))
        self.assertEqual(found, [(20, 20, 12.0), (50, 55, 20.0)])
        by_row = dict(zip(rows.tolist(), radius.tolist()))
        self.assertAlmostEqual(by_row[20], 4.5, delta=1.0)
        self.assertAlmostEqual(by_row[50], 7.5, delta=1.5)
        self.assertTrue(set(shape.tolist()) <= {0, 1, 2})

    def test_shrubs_and_low_canopy_are_not_trees(self):
        chm = np.zeros((40, 40), np.float32)
        crown(chm, 20, 20, 4.0, 4)    # below MIN_TOP_M
        crown(chm, 8, 8, 9.0, 1.5)    # a crown under MIN_AREA_M2
        rows, *_ = atlas_canopy.detect(chm)
        self.assertEqual(len(rows), 0)

    def test_one_tree_per_crown_radius(self):
        chm = np.zeros((40, 40), np.float32)
        crown(chm, 20, 18, 15.0, 6)
        crown(chm, 20, 21, 14.0, 6)   # a second maximum 3 m away: within max(3, 0.3 h)
        self.assertEqual(len(atlas_canopy.detect(chm)[0]), 1)


class Grid(unittest.TestCase):
    def test_quadkeys_match_the_map_tiles(self):
        self.assertEqual(atlas_canopy.quadkeys((31.2357, 30.0444, 31.2357, 30.0444)), ['122121122'])
        self.assertEqual(atlas_canopy.quadkeys((36.82, -1.41, 36.82, -1.30)), ['300110102', '300110120'])

    def page_file(self, version=atlas_canopy.VERSION):
        out = io.BytesIO()
        np.savez_compressed(out, x=np.array([40, 100, 1000], np.uint16), z=np.array([50, 70, 900], np.uint16),
                            height=np.array([9, 12, 30], np.uint8), radius_dm=np.array([30, 40, 80], np.uint8),
                            shape=np.array([0, 1, 2], np.uint8), west=np.float64(-64), north=np.float64(1088),
                            width=np.int64(1152), height_m=np.int64(1152), version=np.array(version))
        path = Path(self.tmp.name) / atlas_canopy.NAME
        path.write_bytes(out.getvalue())
        return path

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_tile_trees_are_in_tile_cells_and_include_neighbours_within_reach(self):
        got = atlas_canopy.tile_trees(self.page_file(), {'west': 0, 'north': 1024, 'size': 512})
        # page cell (x, z) is tile cell (x + page west - tile west, z - (page north - tile north))
        self.assertEqual(got['col'].tolist(), [40 - 64, 100 - 64])
        self.assertEqual(got['row'].tolist(), [50 - 64, 70 - 64])
        self.assertEqual(got['height'].tolist(), [9, 12])

    def test_a_wrong_version_or_a_tile_off_the_page_is_an_error(self):
        meta = {'west': 0, 'north': 1024, 'size': 512}
        with self.assertRaisesRegex(ValueError, 'not ' + atlas_canopy.VERSION):
            atlas_canopy.tile_trees(self.page_file('meta-old'), meta)
        with self.assertRaisesRegex(ValueError, 'outside the page canopy'):
            atlas_canopy.tile_trees(self.page_file(), {'west': 1024, 'north': 1024, 'size': 512})

    def test_crop_records_the_source_and_licence(self):
        source = Path(self.tmp.name) / 'sources'
        source.mkdir()
        (source / 'sources.json').write_text(json.dumps({'west': 0, 'north': 1024, 'size': 512}))
        receipt = atlas_canopy.crop(self.page_file(), source)
        self.assertEqual(receipt['trees_in_reach'], 2)
        meta = json.loads((source / 'sources.json').read_text())
        self.assertIn('Canopy Height Map', meta['canopy']['source'])
        self.assertIn('CC BY 4.0', meta['canopy']['license'])
        self.assertEqual(len(np.load(source / atlas_canopy.NAME)['col']), 2)


class Voxels(unittest.TestCase):
    def setUp(self):
        self.ground = np.full((SIZE, SIZE), 10, np.int64)
        self.open = np.ones((SIZE, SIZE), bool)

    def place(self, forest, trunk_ok=None, crown_ok=None):
        return atlas_canopy.voxels(forest, self.ground, self.open if trunk_ok is None else trunk_ok,
                                   self.open if crown_ok is None else crown_ok, SIZE)

    def test_a_tree_has_a_trunk_on_its_top_and_a_crown_of_its_height(self):
        xs, ys, zs, blocks, planted, rejected = self.place(trees(col=[30], row=[30], height=[12], radius_dm=[40], shape=[0]))
        self.assertEqual((planted, rejected), (1, 0))
        logs = blocks >= len(atlas_canopy.LEAVES)
        self.assertTrue(((xs[logs] == 30) & (zs[logs] == 30) | (ys[logs] > 11)).all())
        self.assertEqual(ys[(xs == 30) & (zs == 30)].min(), 11)   # trunk from the block above ground
        self.assertEqual(ys.max(), 10 + 12)                       # the top at the tree's height
        leaves = ~logs
        self.assertLessEqual(np.hypot(xs[leaves] - 30, zs[leaves] - 30).max(), 4.0)
        self.assertEqual(len(set(zip(xs.tolist(), ys.tolist(), zs.tolist()))), len(xs))

    def test_crowns_never_enter_building_columns_and_trunks_move_off_them(self):
        crown_ok = self.open.copy()
        crown_ok[:, 33:] = False
        trunk_ok = crown_ok.copy()
        trunk_ok[30, 30] = False
        xs, ys, zs, blocks, planted, _ = self.place(trees(col=[30], row=[30], height=[12], radius_dm=[40], shape=[0]),
                                                    trunk_ok, crown_ok)
        self.assertEqual(planted, 1)
        self.assertFalse((xs >= 33).any())
        trunk = (blocks == atlas_canopy.log_block(0, 'y')) & (ys == 11)
        self.assertEqual(len(xs[trunk]), 1)
        self.assertNotEqual((int(xs[trunk][0]), int(zs[trunk][0])), (30, 30))

    def test_a_tree_with_no_trunk_cell_is_not_planted(self):
        trunk_ok = np.zeros((SIZE, SIZE), bool)
        xs, _, _, _, planted, rejected = self.place(trees(col=[30], row=[30], height=[12], radius_dm=[40], shape=[0]),
                                                    trunk_ok)
        self.assertEqual((planted, rejected, len(xs)), (0, 1, 0))

    def test_a_neighbours_crown_reaches_in_without_a_trunk(self):
        xs, ys, zs, blocks, planted, _ = self.place(trees(col=[-2], row=[30], height=[12], radius_dm=[50], shape=[0]))
        self.assertEqual(planted, 0)
        self.assertTrue(len(xs) and (xs < 3).all())
        self.assertTrue((blocks < len(atlas_canopy.LEAVES)).all())

    def test_spruce_is_a_cone_with_spruce_blocks(self):
        xs, ys, zs, blocks, _, _ = self.place(trees(col=[30], row=[30], height=[20], radius_dm=[30], shape=[2]))
        self.assertIn(atlas_canopy.BLOCKS.index(atlas_canopy.LEAVES[2]), blocks.tolist())
        self.assertIn(atlas_canopy.log_block(2, 'y'), blocks.tolist())
        edge = ys[(xs == 33) & (zs == 30)]
        centre = ys[(xs == 30) & (zs == 30)]
        self.assertLess(edge.max(), centre.max())

    def test_blocks_are_the_same_on_every_run(self):
        forest = trees(col=[5, 20, 40, 60, 70], row=[5, 25, 40, 12, 50], height=[8, 15, 25, 11, 30],
                       radius_dm=[25, 50, 90, 35, 120], shape=[1, 0, 0, 2, 0])
        first, second = self.place(forest), self.place(forest)
        for a, b in zip(first[:4], second[:4]):
            np.testing.assert_array_equal(a, b)
        self.assertGreater(len(first[0]), 500)


if __name__ == '__main__':
    unittest.main()
