"""One terrain reader for an atlas page, chosen by the plan's `terrain_source` (issue #158 step 5).

The planner (atlas_page.sample_tiles: each tile's min and max elevation) and the tile build
(regional_generate.make_source, used by the runner and by browser_build) must read the same terrain,
or a browser build would not reproduce the runner's chunks. Both go through this module.

`terrain_source` defaults to 'terrarium' (Mapzen Terrain Tiles on AWS) and is left out of plan.json
when it is the default, so no published plan changes. Only 'terrarium' is accepted for now: a plan
naming any other source fails loudly instead of being built from Terrarium. Copernicus GLO-30
(atlas_glo30.py) joins SOURCES behind this switch in its own change, with a TERRAIN_VERSION bump.
"""
from pathlib import Path

import numpy as np

TERRARIUM = 'terrarium'
DEFAULT = TERRARIUM
SOURCES = (TERRARIUM,)
LABELS = {TERRARIUM: 'Mapzen Terrain Tiles on AWS (Terrarium)'}
FIELD = 'terrain_source'


def check(source):
    """The source name, or ValueError for one this build cannot read."""
    if source not in SOURCES:
        raise ValueError(f'Unknown terrain source {source!r}; this build reads {", ".join(SOURCES)}')
    return source


def source_of(plan):
    """The terrain source a plan (or tile context) names; a plan without the field is Terrarium."""
    value = (plan or {}).get(FIELD)
    return check(DEFAULT if value is None else value)


def with_source(plan, source):
    """plan with `terrain_source` set, or removed when it is the default (published plans stay unchanged)."""
    check(source)
    plan = {key: value for key, value in plan.items() if key != FIELD}
    if source != DEFAULT:
        plan[FIELD] = source
    return plan


def sample(lon, lat, zoom, cache, source=DEFAULT):
    """Elevations (m) at lon/lat points from the source, NaN where it has no value. At most 256 source tiles."""
    check(source)
    from PIL import Image
    import aws_terrain
    px, py = aws_terrain.tile_pixels(lon, lat, zoom)
    values = np.full(np.shape(lon), np.nan)
    pairs = np.unique(np.column_stack((px // 256, py // 256)), axis=0)
    if len(pairs) > 256:
        raise ValueError('Terrain sample exceeds 256 source tiles')
    for x, y in pairs:
        path, _ = aws_terrain.fetch_tile(Path(cache), zoom, int(x), int(y))
        with Image.open(path) as image:
            grid = aws_terrain.decode(np.asarray(image.convert('RGB')))
        mask = (px // 256 == x) & (py // 256 == y)
        values[mask] = grid[py[mask] % 256, px[mask] % 256]
    return values


def prepare(lon, lat, size, destination, *, cache, chart_meta=None, fallback_zooms=(), source=DEFAULT):
    """Write a tile's terrain sources (elevation grid and receipt) into destination from the source."""
    check(source)
    import aws_terrain
    return aws_terrain.prepare(lon, lat, size, destination, cache=cache, chart_meta=chart_meta,
                               fallback_zooms=fallback_zooms)
