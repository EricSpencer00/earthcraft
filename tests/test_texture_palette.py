"""The shipped texture palette carries every colour a tile build reads, so no build needs a local client jar."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import material_router  # noqa: E402

SHIPPED = ROOT / 'dashboard/py/texture-palette.json'


class TexturePaletteTests(unittest.TestCase):
    def setUp(self):
        material_router._palette.cache_clear()
        self.addCleanup(material_router._palette.cache_clear)

    def test_shipped_palette_has_the_appearance_blocks_and_wall_swatches(self):
        shipped = json.loads(SHIPPED.read_text())
        self.assertEqual(set(shipped), set(material_router.palette_textures()))
        self.assertTrue(set(material_router.SWATCH_BLOCKS) <= set(shipped))
        self.assertEqual(list(shipped), sorted(shipped))  # browser_build.py palette writes sorted keys

    def test_swatches_come_from_the_palette_without_a_jar(self):
        with patch.dict(os.environ, {'EARTHCRAFT_TEXTURE_PALETTE': str(SHIPPED), 'EARTHCRAFT_CLIENT_JAR': '/nonexistent'}):
            appearance = material_router.texture_colors()
            swatches = material_router.swatch_colors()
        self.assertFalse(set(material_router.SWATCH_BLOCKS) & set(appearance))
        # building_layer's old order: the appearance colours, then sandstone, bricks and stone_bricks.
        self.assertEqual(list(swatches), list(appearance) + list(material_router.SWATCH_BLOCKS))
        shipped = json.loads(SHIPPED.read_text())
        for block, colour in swatches.items():
            self.assertEqual([float(v) for v in colour], shipped[block])

    def test_a_palette_without_swatches_fails_without_naming_a_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'old.json'
            path.write_text(json.dumps({'white_concrete': [207.0, 213.0, 214.0]}))
            with patch.dict(os.environ, {'EARTHCRAFT_TEXTURE_PALETTE': str(path)}):
                self.assertEqual(list(material_router.texture_colors()), ['white_concrete'])
                with self.assertRaises(ValueError) as caught:
                    material_router.swatch_colors()
        self.assertNotIn(directory, str(caught.exception))
        self.assertIn('sandstone', str(caught.exception))

    def test_street_photo_facade_colours_come_from_the_palette(self):
        import street_photos
        with patch.dict(os.environ, {'EARTHCRAFT_TEXTURE_PALETTE': str(SHIPPED), 'EARTHCRAFT_CLIENT_JAR': '/nonexistent'}):
            colours = street_photos.block_colours()
        self.assertEqual(list(colours), [f'minecraft:{block}' for block in street_photos.FACADE_BLOCKS])
        shipped = json.loads(SHIPPED.read_text())
        self.assertEqual([float(v) for v in colours['minecraft:smooth_sandstone']], shipped['smooth_sandstone'])

    def test_browser_palette_serves_every_reader(self):
        import browser_build
        import street_photos
        saved = material_router._palette

        def restore():
            material_router._palette = saved
        self.addCleanup(restore)
        browser_build.use_palette(SHIPPED)
        self.assertIn('stone_bricks', material_router.swatch_colors())
        self.assertNotIn('stone_bricks', material_router.texture_colors())
        self.assertIn('minecraft:mud_bricks', street_photos.block_colours())
        self.assertEqual(set(browser_build.palette()), set(json.loads(SHIPPED.read_text())))

    def test_no_build_script_reads_a_hard_coded_client_jar_for_colours(self):
        for name in ('building_layer.py', 'street_photos.py'):
            source = (ROOT / 'scripts' / name).read_text()
            self.assertNotIn('Application Support', source)
            self.assertNotIn('zipfile.ZipFile(jar)', source)


if __name__ == '__main__':
    unittest.main()
