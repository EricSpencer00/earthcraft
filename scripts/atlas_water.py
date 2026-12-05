"""Sea and lake water for atlas tiles, from open map polygons and Terrarium bathymetry.

GIS layers map onto blocks almost directly: rasterise each polygon layer onto the tile's
one-metre grid, then fill whole columns with numpy masks. This module turns three layers into a
water surface and a bed:

  sea    every cell outside the coastline land polygons (Overture base/land, class land,
         island and islet, which come from OpenStreetMap coastlines) whose observed terrain is
         below SEA_GUARD_M. The surface is mean sea level, 0 m. The bed is the Terrarium value
         (which carries ocean bathymetry), at least 1 m below the surface.
  lakes  water polygons (natural=water, water=*, riverbank-type waterways) inside the land.
         Island rings of each polygon stay dry. The surface is one level per polygon: the 10th
         percentile of Terrarium samples over the whole polygon (the same value in every tile it
         crosses). No global lake bathymetry is open, so depth is a declared presentation
         estimate that grows with distance from the shore.

`apply` rewrites rasters.npz and elevation.tif with the carved bed (the observed DEM is kept as
elevation-observed.tif) and adds `water_surface` to rasters.npz (metres, NaN where dry). metric_world.build fills water from the bed up to that surface. Tiles
without `water_surface` (all of Chicago) build exactly as before.
"""
import json
import math
from pathlib import Path

import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize
from affine import Affine
from shapely import contains_xy, distance, points
from shapely.geometry import Polygon
from shapely.validation import make_valid

VERSION = 'sea-level-v1'
LAND_TAG = 'earthcraft:land'      # coastline land polygons; consumed here, never drawn
HOLE_TAG = 'earthcraft:hole'      # island rings of a water polygon; consumed here, never drawn
SEA_LEVEL_M = 0.0
SEA_GUARD_M = 10.0                # outside the land polygons but higher than this: keep the terrain
MIN_DEPTH_M = 1.0
LAKE_SLOPE = 0.1                  # presentation estimate: 1 m deeper per 10 m from the shore
LAKE_MAX_DEPTH_M = 10.0
LAKE_SAMPLE_ZOOM = 13
LAKE_SAMPLES = 24                 # per polygon edge, before the inside test
FLOOR_MARGIN = 3                  # beds stay this many blocks above the dimension floor
DEPTH_GRID_M = 4                  # shore distance is measured on this grid, then expanded


def is_lake(tags):
    from metric_world import water_polygon
    return water_polygon(tags) and tags.get('natural') != 'wetland'


def split_ways(ways):
    """(drawable ways, land ways, hole ways): the marker polygons never reach the builder."""
    drawn, land, holes = [], [], []
    for way in ways:
        tags = way['tags']
        if LAND_TAG in tags:
            land.append(way)
        elif HOLE_TAG in tags:
            holes.append(way)
        else:
            drawn.append(way)
    return drawn, land, holes


def _local(way, project, meta):
    x, y = project.transform(*zip(*way['coordinates']))
    return list(zip(np.asarray(x) - meta['west'], meta['north'] - np.asarray(y)))


def _polygon(coords):
    if len(coords) < 4:
        return None
    shape = make_valid(Polygon(coords))
    return None if shape.is_empty else shape


def _mask(shapes, size):
    shapes = [(shape, 1) for shape in shapes if shape is not None and not shape.is_empty]
    if not shapes:
        return np.zeros((size, size), bool)
    return rasterize(shapes, out_shape=(size, size), transform=Affine.identity()).astype(bool)


def lake_surface(way, meta, cache):
    """One surface level (m) for a whole lake polygon, the same in every tile it touches."""
    from PIL import Image
    import aws_terrain
    lon, lat = np.asarray(way['coordinates'], float).T
    shape = make_valid(Polygon(zip(lon, lat)))
    west, south, east, north = shape.bounds
    gx, gy = np.meshgrid(np.linspace(west, east, LAKE_SAMPLES + 2)[1:-1],
                         np.linspace(south, north, LAKE_SAMPLES + 2)[1:-1])
    inside = contains_xy(shape, gx.ravel(), gy.ravel())
    sx, sy = gx.ravel()[inside], gy.ravel()[inside]
    if not len(sx):
        sx, sy = np.array([shape.representative_point().x]), np.array([shape.representative_point().y])
    px, py = aws_terrain.tile_pixels(sx, sy, LAKE_SAMPLE_ZOOM)
    values = np.full(sx.shape, np.nan)
    for x, y in np.unique(np.column_stack((px // 256, py // 256)), axis=0):
        path, _ = aws_terrain.fetch_tile(Path(cache), LAKE_SAMPLE_ZOOM, int(x), int(y))
        with Image.open(path) as image:
            grid = aws_terrain.decode(np.asarray(image.convert('RGB')))
        chosen = (px // 256 == x) & (py // 256 == y)
        values[chosen] = grid[py[chosen] % 256, px[chosen] % 256]
    return round(float(np.percentile(values[np.isfinite(values)], 10)), 1)


def shore_depth(shape, cells, size):
    """Presentation depth for lake cells: grows with distance to the polygon's shore and islands."""
    step = DEPTH_GRID_M
    coarse = np.arange(step / 2, size, step)
    cx, cz = np.meshgrid(coarse, coarse)
    near = distance(points(cx.ravel(), cz.ravel()), shape.boundary).reshape(cx.shape)
    near = np.repeat(np.repeat(near, step, 0), step, 1)[:size, :size]
    return np.where(cells, np.clip(near * LAKE_SLOPE, MIN_DEPTH_M, LAKE_MAX_DEPTH_M), 0.0)


def apply(source, ways, frame, cache):
    """Carve sea and lake beds into source/rasters.npz; returns (drawable ways, receipt)."""
    import aws_terrain
    source = Path(source)
    meta = json.loads((source / 'sources.json').read_text())
    size = meta['size']
    drawn, land_ways, hole_ways = split_ways(ways)
    with np.load(source / 'rasters.npz') as data:
        elevation, cover = data['elevation'].astype(np.float64), data['cover']
    observed = elevation.copy()
    project = Transformer.from_crs(4326, meta['crs'], always_xy=True)
    land = _mask([_polygon(_local(w, project, meta)) for w in land_ways if w['closed']], size)
    surface = np.full((size, size), np.nan)
    sea = ~land & (observed < SEA_GUARD_M)
    surface[sea] = SEA_LEVEL_M
    elevation[sea] = np.minimum(observed[sea], SEA_LEVEL_M - MIN_DEPTH_M)
    holes = {}
    for way in hole_ways:
        holes.setdefault(way['id'].split('~hole')[0], []).append(_polygon(_local(way, project, meta)))
    lakes = []
    for way in drawn:
        if not (way['closed'] and is_lake(way['tags'])):
            continue
        shape = _polygon(_local(way, project, meta))
        if shape is None:
            continue
        for hole in holes.get(way['id'], ()):
            if hole is not None:
                shape = shape.difference(hole)
        cells = _mask([shape], size) & land & np.isnan(surface)
        if not cells.any():
            continue
        level = lake_surface(way, meta, cache)
        bed = level - shore_depth(shape, cells, size)
        surface[cells] = level
        elevation[cells] = np.minimum(observed[cells], bed[cells])
        lakes.append({'id': way['id'], 'surface_m': level, 'cells': int(cells.sum())})
    floor = frame['dimension_min_y'] + FLOOR_MARGIN - frame['vertical_offset_m']
    clamped = np.isfinite(surface) & (elevation < floor)
    elevation[clamped] = floor
    wet = np.isfinite(surface)
    aws_terrain.write_rasters(source / 'rasters.npz', elevation.astype(np.float32), cover,
                              water_surface=surface.astype(np.float32))
    # The verifier reads ground from the elevation raster: it gets the bed; the observation is kept.
    observed_name, raster = 'elevation-observed.tif', source / meta['elevation_raster']
    raster.rename(source / observed_name)
    with rasterio.open(source / observed_name) as observed_tif:
        profile = observed_tif.profile
    with rasterio.open(raster, 'w', **profile) as target:
        target.write(elevation.astype(np.float32), 1)
    receipt = {
        'version': VERSION, 'sea_cells': int(sea.sum()), 'lake_cells': int((wet & ~sea).sum()),
        'land_polygons': len(land_ways), 'lakes': lakes,
        'sea_level_m': SEA_LEVEL_M, 'sea_guard_m': SEA_GUARD_M,
        'deepest_bed_m': float(elevation[wet].min()) if wet.any() else None,
        'bed_clamped_cells': int(clamped.sum()),
        'bed_clamped_below_m': float(observed[clamped].min()) if clamped.any() else None,
        'policy': ('Sea: outside OpenStreetMap coastline land polygons (via Overture base/land) and '
                   f'below {SEA_GUARD_M:g} m observed terrain; surface 0 m; bed from Terrarium '
                   f'bathymetry, at least {MIN_DEPTH_M:g} m deep, held {FLOOR_MARGIN} blocks above the '
                   'dimension floor. Lakes: mapped water polygons inside the land, one level per polygon '
                   f'(10th percentile of zoom-{LAKE_SAMPLE_ZOOM} Terrarium samples); depth is a '
                   f'presentation estimate ({LAKE_SLOPE:g} m per m from shore, '
                   f'{MIN_DEPTH_M:g}-{LAKE_MAX_DEPTH_M:g} m), not measured bathymetry.'),
        'bathymetry_source': 'Mapzen Terrain Tiles on AWS (Terrarium; ETOPO1/GEBCO/NOAA where water)',
        'coastline_source': 'OpenStreetMap coastline land polygons via Overture Maps base/land (ODbL 1.0)',
        'inference_used': False,
    }
    meta.update(rasters_sha256=aws_terrain.digest(source / 'rasters.npz'), water=receipt,
                elevation_sha256=aws_terrain.digest(raster), elevation_observed_raster=observed_name,
                elevation_observed_sha256=aws_terrain.digest(source / observed_name),
                missing_layers=[m for m in meta.get('missing_layers', []) if m != 'water-surface semantics']
                + ['measured lake bathymetry'])
    (source / 'sources.json').write_text(json.dumps(meta, indent=2))
    return drawn, receipt
