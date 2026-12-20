import os
import unittest
from unittest.mock import patch

import metric_world
from metric_world import BLOCK, CLASS_WALLS, CLASS_WALLS_ENV, class_walls_enabled, wall_material


def old_wall_material(tags):
    """The wall rule before the class switch, kept here to pin the switch-off path."""
    material = tags.get('building:material', 'stone_bricks')
    material = {'brick': 'bricks', 'concrete': 'gray_concrete'}.get(material, material)
    return material if material in BLOCK else 'stone_bricks'


CASES = [{'building': 'yes'}, {'building': 'apartments'}, {'building': 'retail'}, {'building': 'church'},
         {'building': 'warehouse'}, {'building:part': 'yes'}, {'building': 'house', 'building:material': 'brick'},
         {'building': 'office', 'building:material': 'concrete'}, {'building': 'school', 'building:material': 'wood'},
         {'building': 'apartments', 'building:material': 'sandstone'}]


class ClassWallTests(unittest.TestCase):
    def test_switch_is_off_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(class_walls_enabled())
        with patch.dict(os.environ, {CLASS_WALLS_ENV: '1'}):
            self.assertTrue(class_walls_enabled())

    def test_switch_off_keeps_the_old_rule(self):
        with patch.dict(os.environ, {}, clear=True):
            for tags in CASES:
                self.assertEqual(wall_material(tags), old_wall_material(tags), tags)

    def test_class_sets_the_wall_when_no_material_is_mapped(self):
        with patch.dict(os.environ, {CLASS_WALLS_ENV: '1'}):
            self.assertEqual(wall_material({'building': 'apartments'}), 'bricks')
            self.assertEqual(wall_material({'building': 'retail'}), 'white_concrete')
            self.assertEqual(wall_material({'building': 'church'}), 'sandstone')
            self.assertEqual(wall_material({'building': 'warehouse'}), 'light_gray_concrete')
            self.assertEqual(wall_material({'building': 'yes'}), 'stone_bricks')
            self.assertEqual(wall_material({'building:part': 'yes'}), 'stone_bricks')

    def test_mapped_material_wins_over_class(self):
        with patch.dict(os.environ, {CLASS_WALLS_ENV: '1'}):
            self.assertEqual(wall_material({'building': 'office', 'building:material': 'brick'}), 'bricks')
            # An unusable mapped material keeps the old fallback, not the class guess.
            self.assertEqual(wall_material({'building': 'house', 'building:material': 'wood'}), 'stone_bricks')

    def test_every_class_block_is_in_the_palette(self):
        for block in set(CLASS_WALLS.values()):
            self.assertIn(block, metric_world.BLOCK)


if __name__ == '__main__':
    unittest.main()


class WallColourTests(unittest.TestCase):
    def test_switch_is_off_by_default(self):
        from metric_world import WALL_COLOUR_ENV, wall_colour_enabled
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(WALL_COLOUR_ENV, None)
            self.assertFalse(wall_colour_enabled())

    def test_switch_off_keeps_the_default_wall(self):
        from metric_world import WALL_COLOUR_ENV, wall_block
        with patch.dict(os.environ, {WALL_COLOUR_ENV: '0'}):
            self.assertEqual(wall_block(1, 7, False), 1)

    def test_switch_on_takes_the_roof_block_for_unmapped_buildings(self):
        from metric_world import WALL_COLOUR_ENV, wall_block
        with patch.dict(os.environ, {WALL_COLOUR_ENV: '1'}):
            self.assertEqual(wall_block(1, 7, False), 7)

    def test_mapped_material_and_missing_roof_colour_keep_the_default(self):
        from metric_world import WALL_COLOUR_ENV, wall_block
        with patch.dict(os.environ, {WALL_COLOUR_ENV: '1'}):
            self.assertEqual(wall_block(1, 7, True), 1)
            self.assertEqual(wall_block(1, None, False), 1)
