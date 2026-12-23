"""Shared analysis grid for detail layers: canonical world surface + aligned sources.

Everything is expressed on the block grid of one tile (1 block = 1 m, X east,
Z south) using the inherited frame: ``X = E - frame.west``, ``Z = frame.north - N``.
The canonical save decides where the ground is (``ground_y``) and which
columns already hold structure (``built``); sources only decide *what* goes
on that surface. Nothing here writes to a world.
"""

import numpy as np
from affine import Affine
from pyproj import Transformer
from rasterio.features import rasterize
from scipy import ndimage
from shapely.geometry import shape
from shapely.ops import transform as shapely_transform


GROUND_BLOCKS = {'minecraft:grass_block', 'minecraft:dirt', 'minecraft:coarse_dirt', 'minecraft:podzol',
                 'minecraft:sand', 'minecraft:gravel', 'minecraft:moss_block', 'minecraft:rooted_dirt'}
NATURAL_GROUND = {'minecraft:grass_block', 'minecraft:dirt', 'minecraft:coarse_dirt', 'minecraft:podzol',
                  'minecraft:moss_block', 'minecraft:rooted_dirt'}
WATER = {'minecraft:water'}


class Tile:
    """A square block window [x0, x0+size) x [z0, z0+size)."""

    def __init__(self, frame, x0, z0, size):
        self.frame, self.x0, self.z0, self.size = frame, int(x0), int(z0), int(size)
        self.to_frame = Transformer.from_crs(4326, frame['crs'], always_xy=True)
        self.from_frame = Transformer.from_crs(frame['crs'], 4326, always_xy=True)
        self.transform = Affine(1, 0, self.x0, 0, 1, self.z0)

    def lonlat_to_block(self, lon, lat):
        e, n = self.to_frame.transform(np.asarray(lon, float), np.asarray(lat, float))
        return np.asarray(e) - self.frame['west'], self.frame['north'] - np.asarray(n)

    def block_to_lonlat(self, x, z):
        return self.from_frame.transform(np.asarray(x, float) + self.frame['west'], self.frame['north'] - np.asarray(z, float))

    def geometry(self, geojson_geometry):
        """GeoJSON (lon/lat) geometry -> shapely geometry in continuous block coordinates."""
        def project(lon, lat, *_):
            return self.lonlat_to_block(lon, lat)
        return shapely_transform(project, shape(geojson_geometry))

    def raster(self, shapes, fill=0, dtype='uint8', all_touched=False):
        shapes = [(g, v) for g, v in shapes if g is not None and not g.is_empty]
        if not shapes:
            return np.full((self.size, self.size), fill, dtype)
        return rasterize(shapes, out_shape=(self.size, self.size), transform=self.transform, fill=fill,
                         dtype=dtype, all_touched=all_touched)

    def inside(self, x, z):
        return (x >= self.x0) & (x < self.x0 + self.size) & (z >= self.z0) & (z < self.z0 + self.size)


def lidar_rasters(points, tile, cell=1.0, chm_max=32.0):
    """DTM, intensity, relief and above-ground class rasters on the tile grid.

    ``points`` is (xyz in frame metres, cls, intensity). Vegetation classes 3/4/5
    in this survey are height bands (all single returns), so the CHM here is
    an *above-ground non-building* surface; tree admission happens later.
    """
    xyz, cls, intensity = points
    frame = tile.frame
    bx = xyz[:, 0] - frame['west']
    bz = frame['north'] - xyz[:, 1]
    r = int(round(1 / cell))
    n = tile.size * r
    col = np.floor((bx - tile.x0) * r).astype(np.int64)
    row = np.floor((bz - tile.z0) * r).astype(np.int64)
    ok = (col >= 0) & (col < n) & (row >= 0) & (row < n)
    out = {'cell': cell}
    g = ok & (cls == 2)
    flat = row[g] * n + col[g]
    count = np.bincount(flat, minlength=n * n).reshape(n, n)
    zsum = np.bincount(flat, weights=xyz[g, 2], minlength=n * n).reshape(n, n)
    isum = np.bincount(flat, weights=intensity[g].astype(float), minlength=n * n).reshape(n, n)
    valid = count > 0
    dtm = np.where(valid, zsum / np.maximum(count, 1), np.nan)
    idx = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    dtm_filled = dtm[tuple(idx)]
    out.update(ground_count=count.astype(np.uint16), dtm=dtm.astype(np.float32), dtm_filled=dtm_filled.astype(np.float32),
               intensity=np.where(valid, isum / np.maximum(count, 1), np.nan).astype(np.float32))
    out['relief'] = (dtm_filled - ndimage.median_filter(dtm_filled, size=int(9 * r) | 1)).astype(np.float32)
    # Height above the (filled) DTM for every point in the tile.
    rows, cols = np.clip(row, 0, n - 1), np.clip(col, 0, n - 1)
    hag = xyz[:, 2] - dtm_filled[rows, cols]
    above = ok & np.isin(cls, (1, 3, 4, 5)) & (hag > 0.5) & (hag < chm_max)
    flat = row[above] * n + col[above]
    chm = np.zeros(n * n, np.float32)
    np.maximum.at(chm, flat, hag[above].astype(np.float32))
    out['chm'] = chm.reshape(n, n)
    out['above_count'] = np.bincount(flat, minlength=n * n).reshape(n, n).astype(np.uint16)
    b = ok & (cls == 6)
    out['building_count'] = np.bincount(row[b] * n + col[b], minlength=n * n).reshape(n, n).astype(np.uint16)
    tall = ok & np.isin(cls, (1, 5)) & (hag >= chm_max)
    out['tall_count'] = np.bincount(row[tall] * n + col[tall], minlength=n * n).reshape(n, n).astype(np.uint16)
    out['hag'], out['point_row'], out['point_col'], out['point_ok'], out['_cls'] = hag, row, col, ok, cls
    return out


