import os
import unittest
from unittest.mock import patch

import metric_world
from metric_world import BLOCK, CLASS_WALLS, wall_material


class ClassWallTests(unittest.TestCase):
    def test_class_sets_the_wall_when_no_material_is_mapped(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_material({'building': 'apartments'}), 'bricks')
            self.assertEqual(wall_material({'building': 'retail'}), 'white_concrete')
            self.assertEqual(wall_material({'building': 'church'}), 'sandstone')
            self.assertEqual(wall_material({'building': 'warehouse'}), 'light_gray_concrete')
            self.assertEqual(wall_material({'building': 'yes'}), 'stone_bricks')
            self.assertEqual(wall_material({'building:part': 'yes'}), 'stone_bricks')

    def test_mapped_material_wins_over_class(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_material({'building': 'office', 'building:material': 'brick'}), 'bricks')
            self.assertEqual(wall_material({'building': 'school', 'building:material': 'sandstone'}), 'sandstone')
            # An unusable mapped material keeps the old fallback, not the class guess.
            self.assertEqual(wall_material({'building': 'house', 'building:material': 'wood'}), 'stone_bricks')

    def test_every_class_block_is_in_the_palette(self):
        for block in set(CLASS_WALLS.values()):
            self.assertIn(block, metric_world.BLOCK)


if __name__ == '__main__':
    unittest.main()


class WallColourTests(unittest.TestCase):
    """Wall colour is on by default (no switch): an unmapped building's wall takes its roof block."""

    def test_wall_takes_the_roof_block_for_unmapped_buildings(self):
        from metric_world import wall_block
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_block(1, 7, False), 7)

    def test_mapped_material_and_missing_roof_colour_keep_the_default(self):
        from metric_world import wall_block
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_block(1, 7, True), 1)
            self.assertEqual(wall_block(1, None, False), 1)

    def test_no_wall_colour_switch_is_left(self):
        import metric_world
        self.assertFalse(hasattr(metric_world, 'WALL_COLOUR_ENV'))
        self.assertFalse(hasattr(metric_world, 'wall_colour_enabled'))


class WallShadeTests(unittest.TestCase):
    """Issue #158 wall shading (on by default, no switch): a wall takes a darker block than its roof, so the
    wall reads as a wall."""

    def palette(self):
        import atlas_colour
        palette = {block: (255, 0, 255) for block in atlas_colour.ROOF_BLOCKS}
        palette['white_concrete'] = (200, 200, 200)
        palette['gray_concrete'] = (120, 120, 120)
        return palette

    def test_shaded_block_is_darker_than_the_roof(self):
        import atlas_colour
        palette = self.palette()
        median = [200, 200, 200]
        roof = atlas_colour.nearest_block(median, palette)
        self.assertEqual(roof, 'white_concrete')
        self.assertEqual(atlas_colour.wall_shade_block(median, palette), 'gray_concrete')

    def test_unmapped_wall_takes_the_shaded_block(self):
        from metric_world import wall_block
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_block(1, 7, False, 9), 9)
            self.assertEqual(wall_block(1, 7, True, 9), 1)   # a mapped material still wins
            self.assertEqual(wall_block(1, None, False, 9), 1)

    def test_roof_block_is_used_when_no_shade_is_given(self):
        from metric_world import wall_block
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wall_block(1, 7, False), 7)

    def test_no_wall_shade_switch_is_left(self):
        import metric_world
        self.assertFalse(hasattr(metric_world, 'WALL_SHADE_ENV'))
        self.assertFalse(hasattr(metric_world, 'wall_shade_enabled'))
