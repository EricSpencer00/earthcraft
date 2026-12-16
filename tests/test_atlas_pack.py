import io
import unittest
import zipfile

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


if __name__ == '__main__':
    unittest.main()
