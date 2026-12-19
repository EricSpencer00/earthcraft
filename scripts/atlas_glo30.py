"""Copernicus GLO-30 surface elevation (30 m) read from the keyless AWS bucket `copernicus-dem-30m`.

Each 1 x 1 degree tile is one Cloud-Optimized GeoTIFF named by its south-west corner, for example
Copernicus_DSM_COG_10_S24_00_W047_00_DEM/Copernicus_DSM_COG_10_S24_00_W047_00_DEM.tif. A point reads the
nearest pixel of its tile through a ranged GET (GDAL /vsicurl). Nothing is downloaded whole.

This module is not called by the atlas pipeline yet (#158 step 5). It is the reader that a terrain switch
would use, and it returns NaN for a point whose tile is missing, so a caller must check for NaN before
it trusts a sample. Licence: Copernicus DEM, free and open under the Copernicus licence; attribution
'(c) DLR e.V. 2010-2014 and (c) Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved' must travel with any derived layer.
"""
import math

import numpy as np

BUCKET = 'https://copernicus-dem-30m.s3.amazonaws.com'
LICENSE = 'Copernicus DEM, free and open under the Copernicus licence'
ATTRIBUTION = '(c) DLR e.V. 2010-2014 and (c) Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved'


def tile_key(lat, lon):
    """Tile name for the 1 x 1 degree cell that contains (lat, lon). The cell is named by its south-west corner."""
    south = math.floor(lat)
    west = math.floor(lon)
    lat_part = f"{'N' if south >= 0 else 'S'}{abs(south):02d}_00"
    lon_part = f"{'E' if west >= 0 else 'W'}{abs(west):03d}_00"
    name = f'Copernicus_DSM_COG_10_{lat_part}_{lon_part}_DEM'
    return name, f'{BUCKET}/{name}/{name}.tif'


def read_points(source, lon, lat):
    """Elevation in metres at each (lon, lat) from one open raster. `source` is a path or a /vsicurl URL.

    Points outside the raster, or on a nodata pixel, are NaN.
    """
    import rasterio
    from rasterio.windows import Window
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    out = np.full(lon.shape, np.nan)
    with rasterio.open(source) as ds:
        # One pixel per ranged read: reading the whole 1 x 1 degree band would download ~50 MB per call.
        for index in np.ndindex(lon.shape):
            row, col = ds.index(lon[index], lat[index])
            if 0 <= row < ds.height and 0 <= col < ds.width:
                value = ds.read(1, window=Window(col, row, 1, 1), masked=True)[0, 0]
                if not np.ma.is_masked(value) and math.isfinite(float(value)):
                    out[index] = float(value)
    return out


def read_block(source, lon, lat):
    """Same values as read_points, from one window read that covers every point.

    A page tile is a few hundred points per 1 x 1 degree raster, so the window is the points' bounding box
    (about 17 x 17 pixels for a 512 m block). Read this way, a tile costs one ranged read per raster.
    """
    import rasterio
    from rasterio.windows import Window
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    out = np.full(lon.shape, np.nan)
    if lon.size == 0:
        return out
    with rasterio.open(source) as ds:
        pixels = [ds.index(x, y) for x, y in zip(lon.reshape(-1), lat.reshape(-1))]
        rows = np.array([p[0] for p in pixels], dtype=np.int64)
        cols = np.array([p[1] for p in pixels], dtype=np.int64)
        inside = (rows >= 0) & (rows < ds.height) & (cols >= 0) & (cols < ds.width)
        if not inside.any():
            return out
        r0, r1 = int(rows[inside].min()), int(rows[inside].max())
        c0, c1 = int(cols[inside].min()), int(cols[inside].max())
        block = ds.read(1, window=Window(c0, r0, c1 - c0 + 1, r1 - r0 + 1), masked=True)
    flat = np.full(lon.size, np.nan)
    for i in np.flatnonzero(inside):
        value = block[rows[i] - r0, cols[i] - c0]
        if not np.ma.is_masked(value) and math.isfinite(float(value)):
            flat[i] = float(value)
    return flat.reshape(lon.shape)


def sample(lon, lat, opener=read_points):
    """Elevations for many points, opening each 1 x 1 degree tile once. Points whose tile cannot be read are NaN."""
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    result = np.full(lon.shape, np.nan)
    groups = {}
    for index in np.ndindex(lon.shape):
        name, url = tile_key(lat[index], lon[index])
        groups.setdefault(url, []).append(index)
    for url, indexes in groups.items():
        rows = tuple(indexes)
        lons = np.array([lon[i] for i in rows])
        lats = np.array([lat[i] for i in rows])
        try:
            values = opener(f'/vsicurl/{url}', lons, lats)
        except Exception:  # a missing or unreadable tile: NaN, the caller decides
            continue
        for i, value in zip(rows, values):
            result[i] = value
    return result
