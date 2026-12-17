"""Land cover for an atlas page: ESA WorldCover 2021 classes, read once when the page is planned.

The classes are stored in the dataset beside the page's way index as indexes/worldcover.npz, on a 10 m
grid in the page's own projection (WorldCover's native resolution). Runners and browser builds read
that file, so every builder sees the same classes; the WorldCover bucket sends no CORS headers, so a
browser could not read it directly. A plan whose `cover` is VERSION requires the file: a tile never
falls back to grass because a read failed.
"""
import io

import numpy as np
from pyproj import Transformer

VERSION = 'worldcover-2021-v200'
NAME = 'worldcover.npz'
RES = 10  # metres; WorldCover's own resolution
HALO = 64  # metres around the envelope, as the way crop (atlas_page.way_window)
WORLDCOVER = ('https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/'
              'ESA_WorldCover_10m_2021_v200_{tile}_Map.tif')
LICENSE = 'CC BY 4.0, ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021)'
SOURCE = f'ESA WorldCover 2021 v200 (10 m); {LICENSE}'


def source_tiles(lon_lat_box):
    """WorldCover 3-degree tile names covering a (west, south, east, north) WGS84 box."""
    west, south, east, north = lon_lat_box
    names = []
    for la in range(int(np.floor(south / 3) * 3), int(np.floor(north / 3) * 3) + 1, 3):
        for lo in range(int(np.floor(west / 3) * 3), int(np.floor(east / 3) * 3) + 1, 3):
            names.append(f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}")
    return names


def missing(url):
    """True only when WorldCover itself answers 404 for a tile."""
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(url, method='HEAD'), timeout=30).close()
    except urllib.error.HTTPError as error:
        return error.code == 404
    except OSError:
        return False
    return False


def build(plan):
    """npz bytes of WorldCover classes over the page envelope (plus HALO), in the page's projection."""
    import rasterio
    from rasterio.errors import RasterioIOError
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject
    crs, env = plan['frame']['crs'], plan['atlas']['envelope']
    west, north = env['west'] - HALO, env['north'] + HALO
    width = int(np.ceil((env['east'] + HALO - west) / RES))
    height = int(np.ceil((north - (env['south'] - HALO)) / RES))
    inverse = Transformer.from_crs(crs, 4326, always_xy=True)
    xs = np.linspace(west, west + width * RES, 17)
    ys = np.linspace(north - height * RES, north, 17)
    lon, lat = inverse.transform(*np.meshgrid(xs, ys))
    classes = np.zeros((height, width), np.uint8)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_MAX_RETRY='5', GDAL_HTTP_RETRY_DELAY='2'):
        for name in source_tiles((lon.min(), lat.min(), lon.max(), lat.max())):
            try:
                source = rasterio.open('/vsicurl/' + WORLDCOVER.format(tile=name))
            except RasterioIOError:
                if missing(WORLDCOVER.format(tile=name)):
                    continue  # open ocean: WorldCover publishes no tile there
                raise  # a blocked host or a network error fails the page; it never publishes as grass
            with source:
                part = np.zeros_like(classes)
                reproject(rasterio.band(source, 1), part, dst_transform=from_origin(west, north, RES, RES),
                          dst_crs=crs, resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
                classes = np.where(classes == 0, part, classes)
    out = io.BytesIO()
    np.savez_compressed(out, classes=classes, west=np.float64(west), north=np.float64(north),
                        res=np.float64(RES), version=np.array(VERSION))
    return out.getvalue()


def tile_classes(path, meta):
    """The page classes on one tile's 1 m grid (nearest), from indexes/worldcover.npz."""
    with np.load(path) as data:
        if str(data['version']) != VERSION:
            raise ValueError(f'{path} is {data["version"]}, not {VERSION}')
        classes, west, north, res = data['classes'], float(data['west']), float(data['north']), float(data['res'])
    size = meta['size']
    cols = np.floor((meta['west'] + np.arange(size) + 0.5 - west) / res).astype(np.int64)
    rows = np.floor((north - (meta['north'] - np.arange(size) - 0.5)) / res).astype(np.int64)
    if cols.min() < 0 or rows.min() < 0 or cols.max() >= classes.shape[1] or rows.max() >= classes.shape[0]:
        raise ValueError('The tile lies outside the page land cover')
    return classes[np.ix_(rows, cols)]
