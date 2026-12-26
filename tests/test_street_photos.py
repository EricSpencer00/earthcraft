"""Measured facade colour: a synthetic panorama rendered from a voxel scene must give back the wall's colour,
the heading error it was published with, and nothing for a wall hidden behind another building."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import regional_facades as rf
import regional_tiles
import street_photos as sp

SKY, GROUND = (120, 170, 235), (90, 90, 90)
SIZE, YLO, GROUND_Y = 96, 0, 10


def scene(boxes):
    """[z, x, y] volume (0 air, 1 wall) and building labels; boxes are (label, x0, x1, z0, z1, top)."""
    vol = np.zeros((SIZE, SIZE, 40), np.int32)
    vol[:, :, :GROUND_Y + 1] = 1
    lab = np.zeros((SIZE, SIZE), np.int32)
    for label, x0, x1, z0, z1, top in boxes:
        vol[z0:z1, x0:x1, GROUND_Y + 1:top + 1] = 1
        lab[z0:z1, x0:x1] = label
    return vol, lab


def render(vol, lab, colours, cam, heading, width=720, height=360):
    """Equirectangular panorama from cam (x, y, z), heading at the centre column, by ray marching."""
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    bearing = np.radians(heading + (u / width - 0.5) * 360)
    elevation = np.radians((0.5 - v / height) * 180)
    d = np.stack([np.cos(elevation) * np.sin(bearing), np.sin(elevation), -np.cos(elevation) * np.cos(bearing)], -1)
    image = np.empty((height, width, 3), np.uint8)
    image[:] = SKY
    open_ = np.ones((height, width), bool)
    for t in np.arange(0.1, 90, 0.1):
        p = cam + d * t
        x, y, z = (np.floor(p[..., i]).astype(int) for i in range(3))
        inside = open_ & (x >= 0) & (x < SIZE) & (z >= 0) & (z < SIZE) & (y >= 0) & (y < vol.shape[2])
        hit = np.zeros_like(open_)
        hit[inside] = vol[z[inside], x[inside], y[inside]] == 1
        for label, colour in colours.items():
            image[hit & (y > GROUND_Y) & (lab[np.clip(z, 0, SIZE - 1), np.clip(x, 0, SIZE - 1)] == label)] = colour
        image[hit & (y <= GROUND_Y)] = GROUND
        open_ &= ~hit
    return image


def measure(vol, lab, photos):
    solid = np.array([False, True])
    ground = np.full((SIZE, SIZE), GROUND_Y)
    top = np.where(lab > 0, (vol == 1).sum(axis=2) - 1, GROUND_Y)
    cells = rf.exposed(lab, ground, vol, solid, YLO)

    def solid_at(x, y, z):
        ok = (x >= 0) & (x < SIZE) & (z >= 0) & (z < SIZE) & (y >= 0) & (y < vol.shape[2])
        out = np.zeros(len(x), bool)
        out[ok] = vol[z[ok], x[ok], y[ok]] == 1
        return out
    return sp.measure(photos, cells, ground, top, solid_at)


class MeasureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # 1: a yellow house facing the street; 2: a red house hidden behind it; 3, 4: buildings that give the
        # skyline structure on other bearings.
        self.boxes = [(1, 40, 56, 30, 42, 24), (2, 42, 54, 18, 29, 22), (3, 10, 24, 56, 70, 30), (4, 70, 84, 50, 66, 34)]
        self.colours = {1: (225, 195, 120), 2: (170, 40, 40), 3: (200, 200, 200), 4: (140, 110, 90)}
        self.vol, self.lab = scene(self.boxes)
        self.cam = np.array([48.0, GROUND_Y + 1 + sp.CAMERA_M, 52.0])

    def tearDown(self):
        self.tmp.cleanup()

    def photo(self, true_heading, published_heading):
        path = Path(self.tmp.name) / f'{true_heading}.jpg'
        Image.fromarray(render(self.vol, self.lab, self.colours, self.cam, true_heading)).save(path, quality=95)
        return {'source': 'Panoramax', 'id': f'p{true_heading}', 'x': self.cam[0], 'z': self.cam[2],
                'heading': published_heading, 'fov': 360.0, 'path': str(path)}

    def test_colour_and_heading_come_back_and_hidden_walls_stay_unmeasured(self):
        samples, records = measure(self.vol, self.lab, [self.photo(20, 27)])
        self.assertNotIn('rejected', records[0])
        self.assertEqual(records[0]['heading_correction_deg'], -7)
        self.assertIn(1, samples)
        self.assertNotIn(2, samples)  # behind house 1
        rgb, _ = sp.wall_colour(samples[1])
        self.assertLess(np.abs(np.subtract(rgb, self.colours[1])).max(), 12)

    def test_photo_whose_skyline_disagrees_is_rejected(self):
        photo = self.photo(20, 20)
        image = np.asarray(Image.open(photo['path'])).copy()
        image[: image.shape[0] // 2] = np.roll(image[: image.shape[0] // 2], image.shape[0] // 6, axis=0)
        Image.fromarray(image).save(photo['path'])
        samples, records = measure(self.vol, self.lab, [photo])
        self.assertIn('rejected', records[0])
        self.assertEqual(samples, {})

    def test_measured_colour_maps_to_a_wall_block(self):
        colours = {'minecraft:yellow_terracotta': np.array([186, 133, 35]),
                   'minecraft:white_concrete': np.array([207, 213, 214])}
        self.assertEqual(sp.nearest_block((230, 228, 220), colours)[0], 'minecraft:white_concrete')


class MountTests(unittest.TestCase):
    def test_a_sideways_rig_is_found_from_the_sequence_and_a_lone_photo_sets_nothing(self):
        coarse = [('s', 88), ('s', 84), ('s', 92), ('s', -90), ('s', 95), ('lone', 40), ('s', None)]
        offsets = sp.mount_offsets(coarse)
        self.assertAlmostEqual(offsets['s'], 90, delta=2)
        self.assertNotIn('lone', offsets)


class PixelTests(unittest.TestCase):
    def test_equirectangular_centre_and_edges(self):
        u, v = sp.to_pixels(np.array([90.0, 270.0]), np.array([0.0, 45.0]), 90, 360, 3600, 1800)
        self.assertEqual(u.tolist(), [1800.0, 0.0])
        self.assertEqual(v.tolist(), [900.0, 450.0])

    def test_perspective_outside_the_field_is_nan(self):
        u, _ = sp.to_pixels(np.array([0.0, 50.0]), np.array([0.0, 0.0]), 0, 60, 1000, 750)
        self.assertEqual(u[0], 500.0)
        self.assertTrue(np.isnan(u[1]))


class SearchTests(unittest.TestCase):
    def test_panoramax_keeps_photos_with_stated_geometry(self):
        def item(i, fov, azimuth=10):
            return {'id': f'id{i}', 'geometry': {'coordinates': [-122.4, 37.7]},
                    'properties': {'view:azimuth': azimuth, 'pers:interior_orientation': {'field_of_view': fov},
                                   'license': 'CC-BY-SA-4.0', 'geovisio:producer': 'someone', 'datetime': '2026-07-17'},
                    'assets': {'sd': {'href': f'https://example.org/{i}.jpg'}}}
        pages = {'first': {'features': [item(1, 360), item(2, None), item(3, 360, None)],
                           'links': [{'rel': 'next', 'href': 'second'}]},
                 'second': {'features': [item(4, 70)], 'links': []}}
        got = sp.panoramax((0, 0, 1, 1), get=lambda url, **_: json.dumps(pages['second' if url == 'second' else 'first']))
        self.assertEqual([p['id'] for p in got], ['id1', 'id4'])
        self.assertEqual(got[0]['author'], 'someone')

    def test_thin_keeps_one_photo_per_cell_newest_first(self):
        photos = [{'captured': '2019'}, {'captured': '2026'}, {'captured': '2020'}]
        self.assertEqual(sp.thin(photos, [(1, 1), (2, 2), (30, 30)]), [1, 2])


class AttributionTests(unittest.TestCase):
    def test_photo_sources_are_credited_only_when_a_measured_wall_used_them(self):
        old = regional_tiles.PREFIX
        try:
            regional_tiles.PREFIX = 'tiles/atlas/v3/ec2/x-1134/z-605'
            unused = json.dumps({'street_photos': {'searched': {'panoramax': 12}, 'photos': [{'source': 'Panoramax'}]}})
            used = json.dumps({'measured_walls': {'osm/1': {'photos': [{'photo_source': 'Panoramax', 'id': 'a'}]}}})
            names = lambda text: [e['source'].split()[0] for e in regional_tiles.attribution(text)]
            self.assertNotIn('Panoramax', names(unused))
            self.assertIn('Panoramax', names(used))
            self.assertNotIn('Mapillary', names(used))
        finally:
            regional_tiles.PREFIX = old


if __name__ == '__main__':
    unittest.main()
