"""Copernicus GLO-30 surface elevation (30 m) read from the keyless AWS bucket `copernicus-dem-30m`.

Each 1 x 1 degree tile is one Cloud-Optimized GeoTIFF named by its south-west corner, for example
Copernicus_DSM_COG_10_S24_00_W047_00_DEM/Copernicus_DSM_COG_10_S24_00_W047_00_DEM.tif. A point reads the
nearest pixel of its tile through a ranged GET (GDAL /vsicurl). Nothing is downloaded whole.

This module is not called by the atlas pipeline yet (#158 step 5). It is the reader that a terrain switch
would use, and it returns NaN for a point whose tile is missing, so a caller must check for NaN before
it trusts a sample. Licence: Copernicus DEM, free and open under the Copernicus licence; attribution
'(c) DLR e.V. 2010-2014 and (c) Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved' must travel with any derived layer.
"""
import json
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


def sample(lon, lat, opener=read_block):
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


SOURCE_LABEL = 'Copernicus DEM GLO-30 on AWS (copernicus-dem-30m)'
ELEVATION_FLOOR_M = -1000.0  # below any land or sea floor the DEM holds: a value this low is nodata


PIXELS_PER_DEGREE = 3600  # GLO-30 is 1 arc-second: 3600 pixels per degree, centres on a fixed grid from -180, 90
SMOOTH_STEP_M = 50  # as aws_terrain: corners further apart than this stay nearest (a cliff or a corrupt pixel)


def _pixel_frame(lon, lat):
    """The four GLO-30 pixel centres around each point, as (lon, lat) pairs in the order 00, 10, 01, 11,
    and the point's fractional offsets (wx, wy) from the 00 centre in pixel units."""
    fx = (lon + 180.0) * PIXELS_PER_DEGREE - 0.5
    fy = (90.0 - lat) * PIXELS_PER_DEGREE - 0.5
    x0, y0 = np.floor(fx), np.floor(fy)
    centres = []
    for dy in (0, 1):
        for dx in (0, 1):
            centres.append(((x0 + dx + 0.5) / PIXELS_PER_DEGREE - 180.0,
                            90.0 - (y0 + dy + 0.5) / PIXELS_PER_DEGREE))
    return centres, fx - x0, fy - y0


def bilinear(lon, lat, nearest, sampler=sample):
    """Interpolate between GLO-30 pixel centres, as aws_terrain.bilinear does for Terrarium.

    The four centres around each point are read with `sampler`. A point is blended only where all four are
    valid and agree within SMOOTH_STEP_M; everywhere else `nearest` stands, so a corrupt pixel never spreads.
    Returns (values, number of points that were interpolated).
    """
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    centres, wx, wy = _pixel_frame(lon, lat)
    corners = [np.asarray(sampler(clon, clat), dtype=float) for clon, clat in centres]
    c00, c10, c01, c11 = corners
    stack = np.stack(corners)
    valid = np.isfinite(stack).all(0) & (stack > ELEVATION_FLOOR_M).all(0)
    with np.errstate(invalid='ignore'):
        flat = (stack.max(0) - stack.min(0)) <= SMOOTH_STEP_M
        smooth = c00 * (1 - wx) * (1 - wy) + c10 * wx * (1 - wy) + c01 * (1 - wx) * wy + c11 * wx * wy
    use = valid & flat & np.isfinite(nearest)
    return np.where(use, smooth, nearest), int(use.sum())


def prepare(lon, lat, size, destination, *, chart_meta=None, fallback_zooms=(), sampler=None):
    """Write a tile's terrain sources from GLO-30, with the files and receipt fields of aws_terrain.prepare.

    The value is the nearest GLO-30 pixel at each metre-cell centre. With fallback_zooms (atlas pages) it is
    bilinear between pixel centres where the corners agree (see bilinear); the values of a call without them
    do not change. There is no coarser-zoom fill: a missing or nodata value stops the build and nothing is
    filled in. `sampler` replaces sample() in tests.
    """
    from pathlib import Path
    import rasterio
    from affine import Affine
    import aws_terrain
    from metric_chart import chart, geographic_centres

    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    aws_terrain.require_preparation_capacity()
    meta = chart_meta or chart(lon, lat, size)
    lons, lats = geographic_centres(meta)
    read = sampler or sample
    nearest = np.asarray(read(lons, lats), dtype=float)
    if nearest.shape != (size, size) or not np.isfinite(nearest).all() or (nearest <= ELEVATION_FLOOR_M).any():
        raise ValueError('Missing GLO-30 observations; refusing invented fill')
    elevation, smoothed = nearest, 0
    point_lons, point_lats = [lons.ravel()], [lats.ravel()]
    if fallback_zooms:
        elevation, smoothed = bilinear(lons, lats, nearest, sampler=read)
        aws_terrain.check_interpolated({'elevation_interpolated_cells': smoothed}, size)
        for (clon, clat) in _pixel_frame(lons, lats)[0]:  # the corner tiles are read too, so they are attributed
            point_lons.append(np.ravel(clon))
            point_lats.append(np.ravel(clat))
    tiles = sorted({tile_key(float(a), float(b))
                    for a, b in zip(np.concatenate(point_lats), np.concatenate(point_lons))})
    assets = [{'name': name, 'url': url, 'licence': LICENSE, 'attribution': ATTRIBUTION} for name, url in tiles]

    destination.mkdir(parents=True)
    raster = destination / 'elevation.tif'
    elevation32 = elevation.astype(np.float32)
    with rasterio.open(raster, 'w', driver='GTiff', width=size, height=size, count=1, dtype='float32',
                       crs=meta['crs'], transform=Affine(1, 0, meta['west'], 0, -1, meta['north'])) as target:
        target.write(elevation32, 1)
    aws_terrain.write_rasters(destination / 'rasters.npz', elevation32, np.zeros((size, size), np.uint8))
    (destination / 'osm-ways.json').write_text('[]')
    (destination / 'cook-buildings-2022.json').write_text('{"features":[]}')
    meta.update(
        elevation_raster='elevation.tif', elevation_sha256=aws_terrain.digest(raster),
        rasters_sha256=aws_terrain.digest(destination / 'rasters.npz'),
        elevation_range_m=[float(elevation.min()), float(elevation.max())],
        elevation_source=SOURCE_LABEL, elevation_assets=assets,
        elevation_licence=LICENSE, elevation_attribution=ATTRIBUTION,
        elevation_resolution='Copernicus GLO-30 nominal 30 m posting; output sampling does not establish accuracy',
        elevation_vertical_datum='Copernicus DEM heights (EGM2008 geoid per product documentation); not verified per tile',
        elevation_source_pixel_spacing_m_approx=float(np.cos(np.deg2rad(lat)) * 30.9),
        elevation_source_native_resolution_m=30.0,
        **({'elevation_interpolated_cells': smoothed} if fallback_zooms else {}),
        resampling=('Bilinear between GLO-30 pixel centres where the four corners agree within %d m, else nearest; no height compression' % SMOOTH_STEP_M
                    if fallback_zooms else 'Nearest GLO-30 pixel at each metre-cell geographic centre; no smoothing or height compression'),
        cover_source='Not acquired; neutral stone presentation', cover_native_resolution_m=None,
        cover_classes={'0': size * size}, buildings_available=False, inference_used=False,
        source_accuracy_verified=False,
        missing_layers=['building observations', 'ground cover', 'facade imagery', 'water-surface semantics'],
        purpose='Terrain-only source proof, not a populated or complete geographic reconstruction')
    (destination / 'sources.json').write_text(json.dumps(meta, indent=2))
    return destination
