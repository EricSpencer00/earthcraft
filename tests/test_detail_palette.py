"""detail_render without a Minecraft client jar: texture-palette.json means, grey for everything else."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from detail_render import block_colors, load_palette  # noqa: E402

SHIPPED = ROOT / 'dashboard/py/texture-palette.json'


class DetailPaletteTests(unittest.TestCase):
    def test_shipped_palette_loads_as_unit_colours(self):
        palette = load_palette(SHIPPED)
        self.assertIn('bricks', palette)
        raw = json.loads(SHIPPED.read_text())
        np.testing.assert_allclose(palette['bricks'], np.asarray(raw['bricks']) / 255)
        for rgb in palette.values():
            self.assertTrue(((rgb >= 0) & (rgb <= 1)).all())

    def test_listed_block_uses_palette_and_unlisted_block_is_grey(self):
        palette = load_palette(SHIPPED)
        top, side, alpha = block_colors(None, ['minecraft:bricks', 'minecraft:stone'], palette)
        np.testing.assert_allclose(top[0], palette['bricks'])
        np.testing.assert_allclose(side[0], palette['bricks'])
        np.testing.assert_allclose(top[1], (0.55, 0.55, 0.55))
        np.testing.assert_allclose(alpha, (1.0, 1.0))

    def test_slab_takes_its_base_material_from_the_palette(self):
        palette = load_palette(SHIPPED)
        top, _, _ = block_colors(None, ['minecraft:stone_brick_slab'], palette)
        np.testing.assert_allclose(top[0], palette['stone_bricks'])

    def test_air_is_transparent_with_or_without_palette(self):
        palette = load_palette(SHIPPED)
        _, _, alpha = block_colors(None, ['minecraft:air'], palette)
        self.assertEqual(alpha[0], 0)
        _, _, alpha = block_colors(None, ['minecraft:air'], None)
        self.assertEqual(alpha[0], 0)

    def test_palette_file_round_trips_through_a_temp_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'p.json'
            path.write_text(json.dumps({'stone': [255, 0, 51]}))
            palette = load_palette(path)
            np.testing.assert_allclose(palette['stone'], (1.0, 0.0, 0.2))
            top, _, _ = block_colors(None, ['minecraft:stone'], palette)
            np.testing.assert_allclose(top[0], (1.0, 0.0, 0.2))


if __name__ == '__main__':
    unittest.main()
