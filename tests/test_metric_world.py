import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import nbtlib as n
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import metric_world
from metric_world import check_output_capacity, packed, region_write, select_spawn_cell, paint_building
from verify_metric_world import mapped_building_cells, point_provenance_matches, preview_spawn_safe
from inspect_world import chunks
from osm_json_to_kml import convert


class MetricWorldTests(unittest.TestCase):
    def test_roof_below_chunk_does_not_wrap_or_erase_ground(self):
        volume = np.zeros((64, 16, 16), np.uint8)
        ground = np.full((16, 16), 200)
        volume[8] = 2
        mask = np.ones((16, 16), bool)
        paint_building(volume, ground, 192, {'low': 0, 'high': 5, 'block': 9}, mask, mask)
        self.assertEqual(np.count_nonzero(volume == 9), 0)
        self.assertTrue((volume[8] == 2).all())
        paint_building(volume, ground, 192, {'low': 190, 'high': 210, 'block': 9}, mask, mask)
        self.assertTrue((volume[8] == 2).all())
        self.assertTrue((volume[9:19] == 9).all())

    def test_leaves_below_a_cliff_chunk_are_dropped_not_wrapped_to_its_top(self):
        trees = np.array([[1, 730, 2, 9], [1, 736, 2, 9], [3, 760, 4, 9]])
        self.assertEqual(metric_world.trees_from(trees, 736)[:, 1].tolist(), [736, 760])
        self.assertIsNone(metric_world.trees_from(trees[:1], 736))
        self.assertIsNone(metric_world.trees_from(None, 736))

    def test_capacity_check_uses_destination_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'tiles' / 'tile-1'
            with patch('metric_world.shutil.disk_usage', return_value=SimpleNamespace(free=25 * 1024**3)) as usage:
                self.assertEqual(check_output_capacity(output), Path(directory))
            usage.assert_called_once_with(Path(directory))

            with patch('metric_world.shutil.disk_usage', return_value=SimpleNamespace(free=19 * 1024**3)):
                with self.assertRaisesRegex(ValueError, 'output volume'):
                    check_output_capacity(output)

    def test_packing_across_long_boundaries(self):
        for bits in (4,5,6,9,10):
            values = np.arange(4096) % (1 << bits)
            encoded = packed(values,bits)
            decoded = []
            for word in encoded:
                unsigned = int(word) & ((1<<64)-1)
                decoded.extend((unsigned >> (i*bits)) & ((1<<bits)-1) for i in range(64//bits))
            np.testing.assert_array_equal(decoded[:4096],values)

    def test_anvil_negative_coordinates_and_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'r.-1.-1.mca'
            records=[(cx,cz,n.File({'xPos':n.Int(cx),'zPos':n.Int(cz),'marker':n.String(str((cx,cz)))}))
                     for cx,cz in [(-32,-32),(-1,-32),(-32,-1),(-1,-1)]]
            region_write(path,records)
            read=list(chunks(path))
            self.assertEqual({i for i,_,_ in read},{0,31,992,1023})
            self.assertEqual({(int(t['xPos']),int(t['zPos'])) for _,t,_ in read},
                             {(x,z) for x,z,_ in records})
            with self.assertRaises(FileExistsError):
                region_write(path,records)

    def test_floor_count_does_not_become_measured_height(self):
        nodes=[{'type':'node','id':i,'lon':x,'lat':y} for i,(x,y) in enumerate([(0,0),(1,0),(1,1)],1)]
        way={'type':'way','id':10,'nodes':[1,2,3,1],'tags':{'building':'yes','building:levels':'10'}}
        _,count=convert({'elements':nodes+[way]})
        self.assertEqual(count,0)
        way['tags']['height']='31.5 m'
        _,count=convert({'elements':nodes+[way]})
        self.assertEqual(count,1)

    def test_empty_point_provenance_requires_no_hidden_point_file(self):
        with tempfile.TemporaryDirectory() as directory:
            world=Path(directory)
            self.assertTrue(point_provenance_matches(world,None))
            np.save(world/'point-voxels.npy',np.empty((0,3),dtype=int))
            self.assertFalse(point_provenance_matches(world,None))

    def test_fully_occupied_tile_spawns_above_lowest_measured_roof(self):
        ground=np.full((4,4),70,np.int32)
        footprint=np.ones((4,4),bool)
        surface=np.zeros((4,4),np.uint8)
        west=np.zeros((4,4),bool);west[:,:2]=True
        east=~west
        buildings=[{'mask':west,'high':88},{'mask':east,'high':104}]
        z,x,top,targets=select_spawn_cell(ground,footprint,surface,9,buildings)
        self.assertTrue(west[z,x])
        self.assertEqual(top,88)
        self.assertEqual(len(targets),16)

    def test_water_bound_tile_prefers_mapped_nonwater_support(self):
        ground=np.full((4,4),70,np.int32)
        footprint=np.ones((4,4),bool)
        water=9;surface=np.full((4,4),water,np.uint8)
        surface[1,2]=3
        z,x,top,_=select_spawn_cell(ground,footprint,surface,water)
        self.assertEqual((z,x,top),(1,2,70))

    def test_all_water_preview_spawn_is_explicitly_not_safe(self):
        volume=np.zeros((5,2,2),np.uint8);ids={'air':0,'water':1}
        volume[1,0,0]=ids['water']
        self.assertFalse(preview_spawn_safe(volume,1,0,0,ids,False))
        with self.assertRaises(AssertionError):
            preview_spawn_safe(volume,1,0,0,ids,True)

    def test_mapped_footprint_above_ground_paints_building_cells(self):
        # A dense-city footprint (Overture height, ground at y=100) must produce building cells
        # between its floor and roof, with the roof capped; a footprint wholly underground must not.
        volume = np.zeros((32, 16, 16), np.uint8)
        ground = np.full((16, 16), 100)
        wall = np.zeros((16, 16), bool)
        wall[2:14, 2:14] = True
        cap = wall.copy()
        paint_building(volume, ground, 96, {'low': 103, 'high': 110, 'block': 9}, wall, cap)
        self.assertEqual(int(np.count_nonzero(volume == 9)), int(wall.sum()) * 8)  # levels 103..110, roof included
        self.assertTrue((volume[103 - 96:110 - 96 + 1][:, wall] == 9).all())
        self.assertTrue((volume[110 - 96][cap] == 9).all())
        below = np.zeros((32, 16, 16), np.uint8)
        paint_building(below, ground, 96, {'low': 40, 'high': 60, 'block': 9}, wall, cap)
        self.assertEqual(int(np.count_nonzero(below == 9)), 0)

    def test_mapped_footprints_count_as_building_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            world=Path(tmp)
            self.assertEqual(mapped_building_cells(world),0)
            mask=np.zeros((512,512),bool);mask[10:20,30:50]=True
            np.savez(world/'mapped-building-tops.npz',top_y=np.full((512,512),40,np.int32),mask=mask)
            self.assertEqual(mapped_building_cells(world),200)


if __name__=='__main__':
    unittest.main()
