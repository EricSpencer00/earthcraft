import io
import unittest
import zipfile

import atlas_pack
from atlas_pack import pack_tiles, read_tile


class AtlasPackTest(unittest.TestCase):
    def fixture(self):
        return {
            '22_6': {'region/r.22.6.mcp': b'\x00region' * 50, 'tile.json': b'{"tile": "22_6"}',
                     'earthcraft.json': b'{}', 'receipts/geometry.json': b'{"g": 1}',
                     'receipts/sources.json': b'[]'},
            '22_7': {'region/r.22.7.mcp': b'\x01other', 'tile.json': b'{"tile": "22_7"}'},
        }

    def test_tile_round_trips_byte_for_byte(self):
        tiles = self.fixture()
        archive = pack_tiles(tiles)
        self.assertEqual(read_tile(io.BytesIO(archive), '22_6'), tiles['22_6'])
        self.assertEqual(read_tile(io.BytesIO(archive), '22_7'), tiles['22_7'])

    def test_members_are_stored_uncompressed(self):
        with zipfile.ZipFile(io.BytesIO(pack_tiles(self.fixture()))) as zf:
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in zf.infolist()))

    def test_packing_is_deterministic(self):
        self.assertEqual(pack_tiles(self.fixture()), pack_tiles(self.fixture()))

    def test_missing_tile_is_empty(self):
        self.assertEqual(read_tile(io.BytesIO(pack_tiles(self.fixture())), '99_9'), {})

    def test_tile_prefix_does_not_match_a_longer_tile_name(self):
        tiles = {'2_1': {'tile.json': b'a'}, '22_1': {'tile.json': b'b'}}
        self.assertEqual(read_tile(io.BytesIO(pack_tiles(tiles)), '2_1'), {'tile.json': b'a'})


class AtlasBatchTest(unittest.TestCase):
    """A page is packed as batch archives of a few tiles, so only one small batch is staged at a time."""

    def page(self, count=45, size=1000):
        return [(f'{x}_7', {'region/r.mcp': bytes([x % 251]) * size, 'tile.json': b'{"t": %d}' % x})
                for x in sorted(range(count), key=str)]

    def test_batches_hold_at_most_the_set_number_of_tiles_in_order(self):
        tiles = self.page()
        batches = list(atlas_pack.batches(iter(tiles), max_tiles=20, cap=2**30))
        self.assertEqual([len(b) for b in batches], [20, 20, 5])
        self.assertEqual([t for b in batches for t in b], tiles)

    def test_the_default_batch_is_about_twenty_tiles_and_64_mib(self):
        self.assertEqual(atlas_pack.BATCH_TILES, 20)
        self.assertEqual(atlas_pack.BATCH_CAP, 64 * 2**20)

    def test_the_byte_cap_splits_batches_and_each_packs_within_it(self):
        tiles = self.page(count=12, size=1000)
        cap = atlas_pack.archive_bound(tiles[:3]) + 10  # room for three tiles, not four
        batches = list(atlas_pack.batches(tiles, max_tiles=20, cap=cap))
        self.assertEqual([len(b) for b in batches], [3, 3, 3, 3])
        for batch in batches:
            self.assertLessEqual(len(pack_tiles(dict(batch))), cap)

    def test_the_size_bound_is_exact_for_stored_archives(self):
        tiles = self.page(count=5)
        self.assertEqual(atlas_pack.archive_bound(tiles), len(pack_tiles(dict(tiles))))

    def test_a_tile_larger_than_the_cap_is_refused(self):
        with self.assertRaises(ValueError):
            list(atlas_pack.batches(self.page(count=1, size=5000), cap=4000))
        with self.assertRaises(ValueError):
            list(atlas_pack.batches(self.page(count=1), max_tiles=0))

    def test_batching_is_deterministic(self):
        def packed():
            return [pack_tiles(dict(b)) for b in atlas_pack.batches(self.page(), max_tiles=20, cap=2**30)]
        self.assertEqual(packed(), packed())

    def test_the_index_lists_each_batch_and_a_tile_round_trips_through_it(self):
        parts, blobs = [], {}
        for number, batch in enumerate(atlas_pack.batches(self.page(), max_tiles=20, cap=2**30)):
            name, blob = atlas_pack.batch_name(number), pack_tiles(dict(batch))
            blobs[name] = blob
            parts.append({'name': name, 'tiles': [t for t, _ in batch], 'members': 2 * len(batch),
                          'bytes': len(blob), 'sha256': 'x', 'extra': 'dropped'})
        index = atlas_pack.page_index('ec1/b0001/c0002', parts)
        self.assertEqual(index['schema'], atlas_pack.INDEX_SCHEMA)
        self.assertEqual(index['tiles'], 45)
        self.assertEqual(index['bytes'], sum(len(b) for b in blobs.values()))
        self.assertEqual([p['name'] for p in index['parts']], ['part-00000.zip', 'part-00001.zip', 'part-00002.zip'])
        self.assertNotIn('extra', index['parts'][0])
        name = atlas_pack.find_part(index, '38_7')
        self.assertEqual(read_tile(io.BytesIO(blobs[name]), '38_7'), dict(self.page())['38_7'])
        self.assertIsNone(atlas_pack.find_part(index, '99_7'))
        self.assertEqual(index, atlas_pack.page_index('ec1/b0001/c0002', parts))

    def test_the_index_refuses_a_tile_in_two_batches(self):
        part = {'name': 'part-00000.zip', 'tiles': ['1_1'], 'members': 1, 'bytes': 1, 'sha256': 'x'}
        with self.assertRaises(ValueError):
            atlas_pack.page_index('p', [part, {**part, 'name': 'part-00001.zip'}])


if __name__ == '__main__':
    unittest.main()
