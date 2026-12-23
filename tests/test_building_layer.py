from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from building_layer import shell_for_chunk
from material_router import choose_with_evidence


class BuildingLayerTests(unittest.TestCase):
    def test_photo_exposure_protection_in_negative_city_coordinates(self):
        layer = dict(owner=np.ones((16, 16), int), floor=np.ones((16, 16), int),
                     top=np.full((16, 16), 10), protected_air=[[-15, 5, -30]])
        shell = shell_for_chunk(layer, 0, 0, 32, 0, (-16, -32))
        self.assertFalse(shell[5, 2, 1])
        self.assertTrue(shell[5, 2, 2])
        self.assertFalse(shell[0].any())

    def test_boundary_paint_does_not_expand_geometry(self):
        layer = dict(owner=np.ones((16,16),int), geometry_owner=np.zeros((16,16),int),
                     floor=np.ones((16,16),int), top=np.full((16,16),20), protected_air=[])
        layer['geometry_owner'][4:12,4:12] = 1
        shell = shell_for_chunk(layer,0,0,32,0)
        self.assertTrue(shell[1:21,5,5].all())
        self.assertFalse(shell[:,1,1].any())

    def test_explicit_facade_tags_win_over_derived_shell_style(self):
        palette = {
            'bricks': np.array([130., 70., 50.]),
            'red_concrete': np.array([140., 50., 45.]),
            'light_gray_concrete': np.array([180., 180., 180.]),
        }
        block, evidence = choose_with_evidence(
            {'facade:material': 'brick', 'colour': '#f00000'}, 'facade', palette)
        self.assertEqual(block, 'red_concrete')
        self.assertEqual(evidence['role'], 'tagged')
        self.assertEqual(evidence['source_key'], 'colour')
        self.assertEqual(evidence['material_key'], 'facade:material')

    def test_generic_osm_material_is_tagged_not_treated_as_observation(self):
        palette = {'iron_block': np.array([200., 200., 200.])}
        block, evidence = choose_with_evidence({'material': 'steel'}, 'facade', palette)
        self.assertEqual(block, 'iron_block')
        self.assertEqual(evidence['role'], 'tagged')
        self.assertEqual(evidence['source_key'], 'material')

    def test_unknown_surface_tags_abstain_without_style_guess(self):
        block, evidence = choose_with_evidence({'facade:material': 'stucco'}, 'facade', {})
        self.assertIsNone(block)
        self.assertEqual(evidence['role'], 'abstain')

if __name__ == '__main__':
    unittest.main()
