"""The one Earth grid: every place on Earth has one block address in one Minecraft save.

Six conformal charts (lobes), each a plain PROJ projection, hold one landmass each and stand side by side
in the save. Lobes meet only in water: mid-ocean, the straits, and the Suez and Panama canals. Inside a
lobe there is no edge of any kind, so places adjacent on Earth are adjacent blocks.

  block   X = easting, Z = -northing of the lobe's chart (its false easting and northing place the lobe)
  tile    512 blocks: <tx>_<tz> = floor(X/512)_floor(Z/512), the same numbers as its region file r.<tx>.<tz>
  page    32 x 32 tiles: ec2/x<px>/z<pz>, a unit of work; it has no frame of its own

dashboard/atlas.mjs holds the same grid for the browser; tests/fixtures/atlas/points.json pins both.
"""
import argparse
from dataclasses import dataclass
from functools import lru_cache
import json
import math

import numpy as np
import pyproj
from pyproj import Geod, Transformer
from shapely import contains_xy, prepare
from shapely.geometry import Polygon

ATLAS_SCHEMA = 'earthcraft-grid-v2'
TILE_M = 512
PAGE_TILES = 32
PAGE_M = PAGE_TILES * TILE_M
PROJ_VERSION = pyproj.proj_version_str
_GEOD = Geod(ellps='WGS84')

# Name, projection, page of the chart's origin (its false easting and northing), and the lobe's own
# rectangle of pages: west, north, east, south, half open. Rectangles never overlap.
LOBES = {
    'north-america': ('+proj=lcc +lat_1=30 +lat_2=50 +lat_0=40 +lon_0=-97', (-1000, -600), (-1460, -1058, -585, -334)),
    'south-america': ('+proj=tmerc +lat_0=-20 +lon_0=-60 +k=1', (-1000, 200), (-1490, -28, -718, 562)),
    'africa': ('+proj=tmerc +lat_0=0 +lon_0=19 +k=1', (0, 300), (-432, -53, 455, 823)),
    'eurasia': ('+proj=lcc +lat_1=20 +lat_2=50 +lat_0=40 +lon_0=70', (100, -600), (-363, -1101, 563, -213)),
    'oceania': ('+proj=lcc +lat_1=-5 +lat_2=-35 +lat_0=-20 +lon_0=140', (1000, 300), (542, -68, 1686, 725)),
    'antarctica': ('+proj=tmerc +lat_0=-90 +lon_0=90 +k=1', (0, 1200), (-216, 994, 216, 1407)),
}

# The lines lobes meet on, all in water. Longitudes run on past 180. The canals follow their centre lines
# (OpenStreetMap, ODbL).
CUTS = {
    'america-europe': [(-10, 90), (-5, 83), (-4, 78), (-15, 72), (-27.5, 66.8), (-33, 63), (-36, 52), (-36, 36)],
    'america-africa': [(-36, 36), (-36, 12)],
    'south-atlantic': [(-36, 12), (-28, 6), (-22, 0), (-22, -60)],
    'europe-africa': [
        (-36, 36), (-14, 35), (-7, 35.95), (-5.6, 35.95), (-5, 36.02), (-4, 35.9), (-2, 36.2), (1, 37.6), (5, 38),
        (9, 37.9), (10.6, 37.8), (11.5, 37.1), (11.85, 36.2), (11.9, 34.8), (15, 34), (22, 33.9), (27, 33.4),
        (31, 32.6), (32.36, 31.9),
        (32.3263, 31.2757), (32.3043, 31.22), (32.3177, 30.8114), (32.3437, 30.7128), (32.344, 30.705),
        (32.3243, 30.62), (32.3048, 30.5809), (32.3039, 30.5656), (32.3088, 30.5496), (32.339, 30.5061),
        (32.35, 30.4522), (32.3578, 30.4352), (32.3729, 30.3606), (32.4428, 30.2827), (32.5292, 30.2532),
        (32.5654, 30.201), (32.5685, 30.1865), (32.5731, 30.0537), (32.5868, 29.9728), (32.5805, 29.9506),
        (32.5607, 29.9303),
        (32.6, 29.7), (32.85, 29.1), (33.25, 28.5), (33.75, 27.95), (34.1, 27.4), (35.5, 25.3), (37.3, 22.5),
        (38.6, 20), (39.7, 18), (41.1, 16), (42, 14.6), (42.75, 13.9), (43.05, 13.2), (43.3, 12.68), (43.4, 12.55),
        (44.5, 12), (48, 12.6), (51.5, 13.3), (56, 13.3), (60, 8), (67, 2), (67, -13)],
    'africa-oceania': [(67, -13), (80, -20), (85, -60)],
    'asia-oceania': [
        (67, -13), (85, -10), (92.5, 3), (94.6, 6.4), (97, 6), (99.2, 4.4), (100.6, 3.2), (101.6, 2.35),
        (102.6, 1.75), (103.3, 1.2), (103.55, 1.13), (103.75, 1.175), (103.9, 1.215), (104.05, 1.265),
        (104.35, 1.29), (104.6, 1.5), (105, 2.6), (105.2, 4.3), (107.2, 6.6), (109.2, 8), (110.6, 11), (112.6, 14.2),
        (117, 18.6), (120.6, 21.3), (121.6, 21.55), (123, 22.3), (135, 22.4), (150, 22.4), (166, 31)],
    'asia-america': [
        (166, 31), (168, 45), (169.5, 54), (178, 60.5), (186.2, 63.4), (187.9, 63.9), (188.8, 64.6),
        (191.02, 65.765), (191.1, 66.3), (191, 72), (191, 90)],
    'america-oceania': [(-194, 31), (-184, 31), (-184, 26), (-168, 20), (-150, 12), (-118, 4)],
    'north-south-america': [
        (-118, 4), (-96, 3), (-84, 4.8), (-80.5, 6.3), (-79.6, 7), (-79.36, 8.3), (-79.42, 8.65), (-79.5, 8.8),
        (-79.5647, 8.9429), (-79.5854, 8.9903), (-79.6125, 9.0118), (-79.6427, 9.0379), (-79.6574, 9.0568),
        (-79.6692, 9.0662), (-79.6867, 9.1001), (-79.6948, 9.1098), (-79.7078, 9.1153), (-79.7425, 9.1207),
        (-79.7535, 9.1203), (-79.7723, 9.1122), (-79.8035, 9.1214), (-79.8157, 9.1602), (-79.8214, 9.1671),
        (-79.8444, 9.1831), (-79.8619, 9.1793), (-79.8754, 9.1831), (-79.9223, 9.2092), (-79.9261, 9.2202),
        (-79.9243, 9.2638), (-79.9192, 9.3073), (-79.924, 9.3498), (-79.918, 9.4004),
        (-79.95, 9.6), (-78.5, 11.3), (-75, 13), (-70, 13.1), (-65, 12.5), (-63.2, 11.95), (-61.1, 11.75),
        (-59.5, 12.1), (-50, 12), (-36, 12)],
    'oceania-south-america': [(-118, 4), (-118, -60)],
}
# Each lobe's outline: cut names in order ('-' walks one backwards, a number shifts its longitudes) and bare corners.
OUTLINES = {
    'north-america': ['america-europe', 'america-africa', '-north-south-america', '-america-oceania',
                      ('asia-america', -360)],
    'south-america': ['north-south-america', 'south-atlantic', (-118, -60), '-oceania-south-america'],
    'africa': ['europe-africa', 'africa-oceania', (-22, -60), '-south-atlantic', '-america-africa'],
    'eurasia': ['europe-africa', 'asia-oceania', 'asia-america', 'america-europe'],
    'oceania': ['africa-oceania', (242, -60), ('-oceania-south-america', 360), ('-america-oceania', 360),
                '-asia-oceania'],
    'antarctica': [(-180, -60), (180, -60), (180, -90), (-180, -90)],
}


@lru_cache(maxsize=None)
def outline(lobe):
    """[(longitude, latitude)] around the lobe; straight in longitude and latitude between points."""
    points = []
    for part in OUTLINES[lobe]:
        if isinstance(part, tuple) and not isinstance(part[0], str):
            points.append(part)
            continue
        name, shift = part if isinstance(part, tuple) else (part, 0)
        line = CUTS[name[1:]][::-1] if name[0] == '-' else CUTS[name]
        points += [(lon + shift, lat) for lon, lat in line]
    return points


@lru_cache(maxsize=None)
def _region(lobe):
    region = Polygon(outline(lobe))
    prepare(region)
    return region


@lru_cache(maxsize=None)
def lobe_crs(lobe):
    projection, (px, pz), _ = LOBES[lobe]
    return f'{projection} +x_0={px * PAGE_M} +y_0={-pz * PAGE_M} +datum=WGS84 +units=m +no_defs'


@lru_cache(maxsize=None)
def _transformers(lobe):
    return (Transformer.from_crs(4326, lobe_crs(lobe), always_xy=True),
            Transformer.from_crs(lobe_crs(lobe), 4326, always_xy=True))


def in_lobe(lobe, lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    region = _region(lobe)
    return (contains_xy(region, lon, lat) | contains_xy(region, lon + 360, lat)
            | contains_xy(region, lon - 360, lat))


def lobe_of(lon, lat):
    """The lobe a WGS84 point belongs to."""
    if not math.isfinite(lon) or not math.isfinite(lat):
        raise ValueError('Finite WGS84 coordinates required')
    if not -90 <= lat <= 90:
        raise ValueError('Latitude outside WGS84 range')
    lon = (lon + 180) % 360 - 180
    for lobe in LOBES:
        if in_lobe(lobe, lon, lat):
            return lobe
    # Exactly on a cut: polygons are open, so take the first lobe that touches the point.
    from shapely.geometry import Point
    return min(LOBES, key=lambda name: min(_region(name).distance(Point(lon + d, lat)) for d in (0, 360, -360)))


def block_at(lon, lat):
    """WGS84 -> global block position (X, Z)."""
    x, y = _transformers(lobe_of(lon, lat))[0].transform((lon + 180) % 360 - 180, lat)
    return x, -y


def lobe_at(x, z):
    """The lobe whose rectangle holds block (x, z), or None between lobes."""
    px, pz = x / PAGE_M, z / PAGE_M
    for lobe, (_, _, (west, north, east, south)) in LOBES.items():
        if west <= px < east and north <= pz < south:
            return lobe
    return None


def place_at(x, z):
    """Global block positions of one lobe's rectangle -> (lon, lat, owned).

    owned is False where the ground belongs to another lobe or the chart has run out; the coordinates there
    still continue the lobe's own chart, so a tile on a cut has scenery on the far side."""
    x, z = np.asarray(x, float), np.asarray(z, float)
    lobe = lobe_at(float(x.flat[0]), float(z.flat[0]))
    if lobe is None:
        nothing = np.full(x.shape, np.nan)
        return nothing, nothing, np.zeros(x.shape, bool)
    forward, inverse = _transformers(lobe)
    lon, lat = inverse.transform(x, -z)
    back_x, back_y = forward.transform(lon, lat)
    with np.errstate(invalid='ignore'):  # a chart folds over itself far outside its lobe
        same = np.hypot(np.asarray(back_x) - x, np.asarray(back_y) + z) < 1
    return np.asarray(lon), np.asarray(lat), same & in_lobe(lobe, lon, lat)


def scale_at(lon, lat):
    """Blocks per metre at a place (the charts are conformal: the same in every direction)."""
    return pyproj.Proj(lobe_crs(lobe_of(lon, lat))).get_factors(lon, lat).meridional_scale


@dataclass(frozen=True, order=True)
class PageAddress:
    x: int
    z: int

    @property
    def id(self):
        return f'ec2/x{self.x}/z{self.z}'


def address_for(lon, lat):
    x, z = block_at(lon, lat)
    return PageAddress(math.floor(x / PAGE_M), math.floor(z / PAGE_M))


def page_lobe(address):
    return lobe_at(address.x * PAGE_M, address.z * PAGE_M)


@lru_cache(maxsize=65536)
def _page_samples(address):
    steps = np.linspace(0, PAGE_M, 17)
    x, z = np.meshgrid(address.x * PAGE_M + steps, address.z * PAGE_M + steps)
    # The far edges belong to the next page and may lie past the rectangle; the first sample picks the lobe.
    return place_at(x, z)


def page_exists(address):
    """True when some of the page is ground or sea of its lobe."""
    return page_lobe(address) is not None and bool(_page_samples(address)[2].any())


def page_geographic_bounds(address):
    """Longitude and latitude the page reaches. East passes 180 on a page across the antimeridian."""
    if not page_exists(address):
        raise ValueError('Page outside the grid')
    lon, lat, _ = _page_samples(address)
    centre = float(lon[8, 8])
    lon = centre + (lon - centre + 180) % 360 - 180
    # Nine decimals (0.1 mm): the last bits of a sine differ between machines, a plan must not.
    return {key: round(float(value), 9) for key, value in {
        'west': lon.min(), 'south': lat.min(), 'east': lon.max(), 'north': lat.max(),
        'center_longitude': centre, 'center_latitude': lat[8, 8]}.items()}


def crosses_antimeridian(bounds):
    return bounds['east'] > 180 or bounds['west'] < -180


def page_generation_envelope(address):
    """The page's square in its lobe's chart."""
    return {'west': address.x * PAGE_M, 'south': -(address.z + 1) * PAGE_M,
            'east': (address.x + 1) * PAGE_M, 'north': -address.z * PAGE_M}


def page_manifest(address):
    bounds = page_geographic_bounds(address)
    lobe = page_lobe(address)
    return {'schema': ATLAS_SCHEMA, 'proj_version': PROJ_VERSION, 'page_id': address.id, 'lobe': lobe,
            'geographic_bounds': bounds,
            'projection': {'crs': lobe_crs(lobe),
                           'blocks_per_metre': round(pyproj.Proj(lobe_crs(lobe)).get_factors(
                               bounds['center_longitude'], bounds['center_latitude']).meridional_scale, 9)},
            'generation': {'tile_size_m': TILE_M, 'envelope': page_generation_envelope(address),
                           'axes': 'east +X, south +Z, elevation +Y'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--point', nargs=2, type=float, metavar=('LON', 'LAT'), required=True)
    lon, lat = parser.parse_args().point
    x, z = block_at(lon, lat)
    print(json.dumps({'block': [math.floor(x), math.floor(z)], 'tile': [math.floor(x / TILE_M), math.floor(z / TILE_M)],
                      'lobe': lobe_of(lon, lat), 'blocks_per_metre': scale_at(lon, lat),
                      **page_manifest(address_for(lon, lat))}, indent=2))


if __name__ == '__main__':
    main()
