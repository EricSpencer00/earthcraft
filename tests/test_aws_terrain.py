import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import numpy as np
from pyproj import Transformer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import aws_terrain
from unittest import mock
from PIL import Image
from aws_terrain import decode,tile_pixels
from metric_chart import chart,geographic_centres


class AwsTerrainTests(unittest.TestCase):
    def test_a_missing_or_damaged_record_is_a_cache_miss(self):
        image = io.BytesIO()
        Image.new('RGB', (256, 256)).save(image, 'PNG')

        def urlopen(url, timeout):
            response = io.BytesIO(image.getvalue())
            response.status, response.headers = 200, {}
            return response
        with tempfile.TemporaryDirectory() as folder, mock.patch('urllib.request.urlopen', side_effect=urlopen) as web:
            cache = Path(folder)
            path, record = aws_terrain.fetch_tile(cache, 1, 0, 0)
            manifest = path.with_suffix('.json')
            for damage in (None, b'', b'{"url": ', b'{}', b'[]', b'\xff\xfe'):
                with self.subTest(damage=damage):
                    manifest.unlink() if damage is None else manifest.write_bytes(damage)
                    self.assertEqual(aws_terrain.fetch_tile(cache, 1, 0, 0)[1]['sha256'], record['sha256'])
                    self.assertEqual(json.loads(manifest.read_text())['sha256'], record['sha256'])
            self.assertEqual(web.call_count, 7)
            path.write_bytes(b'changed')   # a whole record that does not match its file is still refused
            with self.assertRaisesRegex(ValueError, 'cache mismatch'):
                aws_terrain.fetch_tile(cache, 1, 0, 0)

    def test_documented_terrarium_encoding_and_negative_elevation(self):
        result=decode(np.array([[[137,219,68],[127,255,128],[128,0,0]]],np.uint8))
        np.testing.assert_array_equal(result,[[2523.265625,-.5,0]])

    def test_dateline_wrap_without_polar_clipping(self):
        x,y=tile_pixels(np.array([-180.,180.]),np.array([0.,0.]))
        np.testing.assert_array_equal(x,[0,0])
        with self.assertRaises(ValueError):tile_pixels(0,89)
        with self.assertRaises(ValueError):tile_pixels(float('nan'),0)

    def test_chart_scale_and_roundtrip_at_different_locations(self):
        for lon,lat in [(-87.62443,41.8972),(-121.7603,46.8523),(179.999,0),(18.4,-33.9)]:
            meta=chart(lon,lat,32);lons,lats=geographic_centres(meta)
            x,y=Transformer.from_crs(4326,meta['crs'],always_xy=True).transform(lons,lats)
            rows,cols=np.mgrid[:32,:32]
            np.testing.assert_allclose(x,cols-15.5,atol=1e-7)
            np.testing.assert_allclose(y,15.5-rows,atol=1e-7)
            self.assertLess(max(abs(d-1) for d in meta['cell_ground_distances_m']),1e-5)

    def test_unbounded_area_is_rejected_before_allocation(self):
        for size in (0,17,1000000):
            with self.assertRaises(ValueError):chart(0,0,size)

    def _tiles(self,directory,height):
        def fetch(cache,zoom,x,y):
            e=(height(np.arange(256)[None,:]+x*256,np.arange(256)[:,None]+y*256)+32768).astype(np.int64)
            rgb=np.stack([e//256,e%256,(e*256)%256],-1).astype(np.uint8)
            path=Path(directory)/f'{zoom}-{x}-{y}.png';Image.fromarray(rgb).save(path)
            return path,{'url':f'{zoom}/{x}/{y}'}
        return fetch

    def test_atlas_terrain_interpolates_slopes_but_keeps_cliffs_and_corrupt_pixels(self):
        import tempfile
        lon,lat=-87.62,41.88
        meta=chart(lon,lat,64);lons,lats=geographic_centres(meta)
        px,py=tile_pixels(lons,lats)
        ramp=lambda x,y:3*(x-px.min())+0*y                      # 3 m per source pixel
        with tempfile.TemporaryDirectory() as d,mock.patch.object(aws_terrain,'fetch_tile',self._tiles(d,ramp)):
            nearest=ramp(px,py).astype(float)
            smooth,count=aws_terrain.bilinear(lons,lats,nearest,Path(d),[])
        self.assertEqual(count,64*64)
        self.assertGreater(len(np.unique(smooth[0])),len(np.unique(nearest[0]))*2)   # no terraces
        self.assertLessEqual(np.abs(np.diff(smooth,axis=1)).max(),1.0)               # about 1 m per block
        cliff=lambda x,y:np.where(x>px.min()+8,1000,0)+0*y
        with tempfile.TemporaryDirectory() as d,mock.patch.object(aws_terrain,'fetch_tile',self._tiles(d,cliff)):
            nearest=cliff(px,py).astype(float)
            smooth,count=aws_terrain.bilinear(lons,lats,nearest,Path(d),[])
        self.assertLess(count,64*64)
        np.testing.assert_allclose(smooth,nearest,atol=1e-6)                               # cliff stays a cliff

    def test_gate_rejects_terraced_atlas_terrain(self):
        aws_terrain.check_interpolated({'elevation_interpolated_cells':64*64},64)
        for cells in (None,0,64*64//2-1):
            with self.assertRaises(ValueError):aws_terrain.check_interpolated({'elevation_interpolated_cells':cells},64)


if __name__=='__main__':unittest.main()
