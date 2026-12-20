"""atlas_read.read_tile: v4 batch archive first, v3 tile folder as the fallback (issue #157)."""
import hashlib
import json
import logging
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import atlas_pack  # noqa: E402
import atlas_read  # noqa: E402

PAGE = 'tiles/atlas/v3/ec1/b0619/c1928'
V4 = 'tiles/atlas/v4/ec1/b0619/c1928'
TILE = '3_7'


class FakeDataset:
    """A dataset of {path: bytes}; read() raises FileNotFoundError like hf_store.DatasetReader."""

    def __init__(self, files):
        self.files, self.reads = dict(files), []

    def read(self, path, *, limit):
        self.reads.append(path)
        if path not in self.files:
            raise FileNotFoundError(path)
        if len(self.files[path]) > limit:
            raise ValueError('over the read bound')
        return self.files[path]


def tile_files(tile, region=b'region bytes', meta=b'{"tile": 1}'):
    base = f'{PAGE}/{tile}'
    data = {'region/r.0.0.mcp': region, 'earthcraft.json': meta}
    manifest = json.dumps({'files': [{'path': f'{base}/{name}', 'bytes': len(body),
                                      'sha256': hashlib.sha256(body).hexdigest()}
                                     for name, body in sorted(data.items())]}).encode()
    return {'tile.json': manifest, **data}


def v3_paths(tile, files):
    return {f'{PAGE}/{tile}/{name}': body for name, body in files.items()}


def v4_paths(tiles, part='part-00000.zip'):
    raw = atlas_pack.pack_tiles(tiles)
    index = atlas_pack.page_index('ec1/b0619/c1928', [{
        'name': part, 'tiles': sorted(tiles), 'members': sum(len(f) for f in tiles.values()),
        'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}])
    return {f'{V4}/{part}': raw, f'{V4}/index.json': json.dumps(index).encode()}


class V4PageRootTest(unittest.TestCase):
    def test_maps_only_v3_atlas_pages(self):
        self.assertEqual(atlas_read.v4_page_root(PAGE), V4)
        import atlas_page  # the writer and the reader agree on the v4 root
        self.assertEqual(atlas_read.V4_ROOT, atlas_page.ATLAS_V4_ROOT)
        self.assertIsNone(atlas_read.v4_page_root('tiles/v2'))
        self.assertIsNone(atlas_read.v4_page_root('tiles/atlas/v3/ec1/b0619'))
        self.assertIsNone(atlas_read.v4_page_root('tiles/atlas/v3/ec1/b0619/c1928/../x'))


class ReadTileTest(unittest.TestCase):
    def test_v4_answers_first_when_it_holds_the_tile(self):
        files = tile_files(TILE)
        dataset = FakeDataset({**v4_paths({TILE: files}), **v3_paths(TILE, files)})
        self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v4', files))
        self.assertFalse(any(path.startswith(PAGE) for path in dataset.reads))  # v3 never asked

    def test_no_v4_index_falls_back_to_v3(self):
        files = tile_files(TILE)
        dataset = FakeDataset(v3_paths(TILE, files))
        self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v3', files))

    def test_tile_not_in_index_falls_back_to_v3(self):
        files = tile_files(TILE)
        dataset = FakeDataset({**v4_paths({'4_7': tile_files('4_7')}), **v3_paths(TILE, files)})
        self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v3', files))

    def test_missing_part_falls_back_to_v3(self):
        files = tile_files(TILE)
        v4 = v4_paths({TILE: files})
        del v4[f'{V4}/part-00000.zip']
        dataset = FakeDataset({**v4, **v3_paths(TILE, files)})
        self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v3', files))

    def test_broken_v4_falls_back_to_v3(self):
        files = tile_files(TILE)
        for broken in ({f'{V4}/index.json': b'not json'},
                       {f'{V4}/index.json': json.dumps({'schema': 'other', 'parts': []}).encode()},
                       {f'{V4}/part-00000.zip': b'not a zip'},
                       v4_paths({TILE: {**files, 'earthcraft.json': b'tampered'}})):
            with self.subTest(broken=sorted(broken)):
                dataset = FakeDataset({**v4_paths({TILE: files}), **broken, **v3_paths(TILE, files)})
                logging.disable(logging.WARNING)
                try:
                    self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v3', files))
                finally:
                    logging.disable(logging.NOTSET)

    def test_unsafe_part_name_is_ignored(self):
        files = tile_files(TILE)
        v4 = v4_paths({TILE: files})
        index = json.loads(v4[f'{V4}/index.json'])
        index['parts'][0]['name'] = '../../v3/ec1/x.zip'
        dataset = FakeDataset({**v4, f'{V4}/index.json': json.dumps(index).encode(), **v3_paths(TILE, files)})
        self.assertEqual(atlas_read.read_tile(dataset, PAGE, TILE), ('v3', files))
        self.assertNotIn('tiles/atlas/v4/ec1/b0619/c1928/../../v3/ec1/x.zip', dataset.reads)

    def test_neither_layout_holds_the_tile(self):
        self.assertEqual(atlas_read.read_tile(FakeDataset({}), PAGE, TILE), (None, None))

    def test_v3_mismatch_still_raises(self):
        files = tile_files(TILE)
        paths = v3_paths(TILE, files)
        paths[f'{PAGE}/{TILE}/earthcraft.json'] = b'changed'
        with self.assertRaises(ValueError):
            atlas_read.read_tile(FakeDataset(paths), PAGE, TILE)


if __name__ == '__main__':
    unittest.main()
