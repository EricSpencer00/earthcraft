"""Roof and ground colour for an atlas page: a cloud-free Sentinel-2 L2A median, found once when the page is planned.

Scenes come from the Earth Search STAC catalogue of the keyless AWS `sentinel-cogs` bucket: the clearest
MAX_SCENES within LOOKBACK_DAYS over the page. Each scene's red, green and blue bands (B04, B03, B02,
10 m) are read over the page envelope (plus HALO) onto a 10 m grid in the page's own projection; a cell
counts in a scene only where its scene classification (SCL) is clear ground, vegetation or water. The
page keeps the per-cell median reflectance of the clear scenes and how many there were, beside its way
index as indexes/sentinel-colour.npz. Runners and browser builds read that file, so every builder sees
the same colour.

At build time metric_world samples it: a building's roof cap takes the concrete block nearest the median
colour over its footprint, and built-up land cover (WorldCover 50) that is not green is paved. Observed:
reflectance at 10 m (a cell mixes a roof with its surroundings). Estimated: the block chosen for a colour.
"""
import datetime
import io
import json
import math
import warnings

import numpy as np

VERSION = 'sentinel-2-l2a-median-1'
NAME = 'sentinel-colour.npz'
RES = 10               # metres; the visible bands' own resolution
HALO = 64              # metres around the envelope, as the way crop and the land cover
STAC = 'https://earth-search.aws.element84.com/v1/search'
COLLECTION = 'sentinel-2-l2a'
BANDS = ('red', 'green', 'blue')  # B04, B03, B02
MAX_SCENES = 6
MAX_CLOUD = 20         # scene cloud cover, percent
LOOKBACK_DAYS = 730
CLEAR = (4, 5, 6, 7, 11)  # SCL: vegetation, not vegetated, water, unclassified, snow
MAX_WINDOW_PX = 4096 * 4096  # per band read; a page (~18 km) is ~1900 px, so a bigger window is a wrong grid
LICENSE = ('Contains modified Copernicus Sentinel data, free and open under the Copernicus licence '
           '(Sentinel-2 L2A, ESA; AWS Open Data sentinel-cogs via Element 84 Earth Search)')
SOURCE = f'Sentinel-2 L2A cloud-free median of B04/B03/B02 (10 m); {LICENSE}'
GAIN = 2.5             # reflectance -> display: the usual Sentinel-2 true-colour stretch
GAMMA = 1 / 1.6        # brightens mid tones towards the block textures' sRGB values
MIN_ROOF_CELLS = 4     # footprint cells with an observed colour before a roof is coloured
ROOF_BLOCKS = tuple(f'{c}_concrete' for c in ('white', 'light_gray', 'gray', 'black', 'brown', 'red', 'orange'))
PAVED_BLOCK = 'stone'       # paving, apart from the concrete roofs and the darker mapped roads
BAND = 256              # page rows composed at once
BUILT_UP = 50          # WorldCover class
GREEN_MARGIN = 6       # display units: green above both red and blue by this much reads as vegetation
LIMITATION = ('Roof and paved-ground colour: block nearest the Sentinel-2 10 m median colour (a cell mixes a '
              'roof with its surroundings); walls and roof material not observed.')


def search(lon_lat_box, today=None, opener=None):
    """STAC items over a (west, south, east, north) box: the clearest MAX_SCENES of the last LOOKBACK_DAYS."""
    import urllib.request
    today = today or datetime.date.today()
    start = today - datetime.timedelta(days=LOOKBACK_DAYS)
    body = {'collections': [COLLECTION], 'bbox': [round(v, 6) for v in lon_lat_box],
            'datetime': f'{start.isoformat()}T00:00:00Z/{today.isoformat()}T00:00:00Z',
            'query': {'eo:cloud_cover': {'lt': MAX_CLOUD}}, 'limit': MAX_SCENES,
            'sortby': [{'field': 'properties.eo:cloud_cover', 'direction': 'asc'}]}
    request = urllib.request.Request(STAC, data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', 'Accept': 'application/geo+json'})
    with (opener or urllib.request.urlopen)(request, timeout=60) as response:
        items = json.loads(response.read())['features']
    # Read only scenes whose needed assets are https URLs: /vsicurl/ cannot open an s3:// href (some
    # older scenes list s3:// requester-pays paths) and fails with "Missing url parameter".
    items = [item for item in items if all(str(((item.get('assets') or {}).get(name) or {}).get('href') or '')
                                           .startswith('https://') for name in ('scl',) + BANDS)]
    items.sort(key=lambda item: (item['properties'].get('eo:cloud_cover', 100), item['id']))
    return items[:MAX_SCENES]


def scale_offset(asset, properties=None):
    """(scale, offset) turning an asset's digital numbers into reflectance (Earth Search raster:bands).

    Earth Search marks scenes whose pixels already carry the processing-baseline 04.00 offset with
    `earthsearch:boa_offset_applied`; their raster:bands still list the -0.1 offset, which would then be
    taken twice (São Paulo, Aug 2026: blue would read below zero)."""
    band = (asset.get('raster:bands') or [{}])[0]
    offset = 0.0 if (properties or {}).get('earthsearch:boa_offset_applied') else float(band.get('offset', 0.0))
    return float(band.get('scale', 1e-4)), offset


def page_grid(plan):
    """(crs, west, north, width, height) of the page's 10 m grid: the envelope plus HALO."""
    env = plan['atlas']['envelope']
    west, north = env['west'] - HALO, env['north'] + HALO
    return (plan['frame']['crs'], west, north, int(math.ceil((env['east'] + HALO - west) / RES)),
            int(math.ceil((north - (env['south'] - HALO)) / RES)))


def read_asset(href, crs, west, north, width, height, resampling):
    """One asset's digital numbers on the page grid (float32; NaN off the scene or at nodata)."""
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject, transform_bounds
    from rasterio.windows import Window, from_bounds
    out = np.full((height, width), np.nan, np.float32)
    with rasterio.open('/vsicurl/' + href) as source:
        bounds = transform_bounds(crs, source.crs, west, north - height * RES, west + width * RES, north,
                                  densify_pts=21)
        window = from_bounds(*bounds, transform=source.transform).round_offsets().round_lengths()
        window = Window(window.col_off - 2, window.row_off - 2, window.width + 4, window.height + 4)
        window = window.intersection(Window(0, 0, source.width, source.height))
        if window.width * window.height > MAX_WINDOW_PX:
            raise ValueError(f'{href}: a {window.width}x{window.height} window is larger than a page')
        array = source.read(1, window=window).astype(np.float32)
        nodata = source.nodata if source.nodata is not None else 0
        array[array == nodata] = np.nan
        reproject(array, out, src_transform=source.window_transform(window), src_crs=source.crs,
                  dst_transform=from_origin(west, north, RES, RES), dst_crs=crs,
                  resampling=getattr(Resampling, resampling), src_nodata=np.nan, dst_nodata=np.nan)
    return out


def read_scene(item, crs, west, north, width, height):
    """(3, height, width) reflectance of one scene on the page grid; NaN where not clear."""
    scl = read_asset(item['assets']['scl']['href'], crs, west, north, width, height, 'nearest')
    clear = np.isin(np.nan_to_num(scl, nan=0).astype(np.int64), CLEAR)
    bands = []
    for name in BANDS:
        asset = item['assets'][name]
        scale, offset = scale_offset(asset, item.get('properties'))
        values = read_asset(asset['href'], crs, west, north, width, height, 'bilinear') * scale + offset
        bands.append(np.where(clear, values, np.nan))
    return np.stack(bands)


def compose(scenes, shape):
    """(median reflectance x 10000 as uint16 (3, h, w), clear scene count uint8 (h, w)) of a scene stack."""
    if not scenes:
        return np.zeros((3, *shape), np.uint16), np.zeros(shape, np.uint8)
    stack = np.stack(scenes)  # (n, 3, h, w)
    valid = np.isfinite(stack).all(axis=1)
    stack = np.where(valid[:, None], stack, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)  # all-NaN cells: never clear
        median = np.nanmedian(stack, axis=0)
    median = np.clip(np.round(np.nan_to_num(median, nan=0.0) * 10000), 0, 65535).astype(np.uint16)
    return median, valid.sum(axis=0).astype(np.uint8)


def build(plan, items=None, reader=read_scene):
    """npz bytes of the page's Sentinel-2 median colour over the envelope (plus HALO), in its projection."""
    from pyproj import Transformer
    crs, west, north, width, height = page_grid(plan)
    if items is None:
        inverse = Transformer.from_crs(crs, 4326, always_xy=True)
        lon, lat = inverse.transform(*np.meshgrid(np.linspace(west, west + width * RES, 17),
                                                  np.linspace(north - height * RES, north, 17)))
        items = search((float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())))
    # Each scene is kept as reflectance x 10000 (0 = not clear) and the median taken in row bands: a whole
    # page in float is ~40 MB a band a scene.
    scenes = []
    for item in items:
        values = reader(item, crs, west, north, width, height)
        clear = np.isfinite(values).all(axis=0)
        scenes.append(np.where(clear, np.clip(np.round(np.nan_to_num(values) * 10000), 1, 65535), 0).astype(np.uint16))
    reflectance, count = np.zeros((3, height, width), np.uint16), np.zeros((height, width), np.uint8)
    for row0 in range(0, height, BAND):
        part = [np.where(scene[:, row0:row0 + BAND] > 0, scene[:, row0:row0 + BAND] / 10000, np.nan) for scene in scenes]
        reflectance[:, row0:row0 + BAND], count[row0:row0 + BAND] = compose(part, (min(BAND, height - row0), width))
    out = io.BytesIO()
    np.savez_compressed(out, reflectance=reflectance, count=count, west=np.float64(west), north=np.float64(north),
                        res=np.float64(RES), scenes=np.array(sorted(item['id'] for item in items), dtype=str),
                        version=np.array(VERSION))
    return out.getvalue()


def display(reflectance):
    """uint8 display RGB from reflectance x 10000 (any shape, colour last)."""
    value = np.clip(np.asarray(reflectance, np.float64) / 10000 * GAIN, 0, 1) ** GAMMA
    return np.round(value * 255).astype(np.uint8)


def tile_colour(path, meta):
    """(display RGB uint8 (size, size, 3), observed bool (size, size)) on one tile's 1 m grid (nearest)."""
    with np.load(path) as data:
        if str(data['version']) != VERSION:
            raise ValueError(f'{path} is {data["version"]}, not {VERSION}')
        reflectance, count = data['reflectance'], data['count']
        west, north, res = float(data['west']), float(data['north']), float(data['res'])
    size = meta['size']
    cols = np.floor((meta['west'] + np.arange(size) + 0.5 - west) / res).astype(np.int64)
    rows = np.floor((north - (meta['north'] - np.arange(size) - 0.5)) / res).astype(np.int64)
    if cols.min() < 0 or rows.min() < 0 or cols.max() >= count.shape[1] or rows.max() >= count.shape[0]:
        raise ValueError('The tile lies outside the page colour')
    rgb = display(np.moveaxis(reflectance[:, rows[:, None], cols[None, :]], 0, -1))
    return rgb, count[np.ix_(rows, cols)] > 0


def crop(path, source):
    """Write the tile's colour into source/sentinel-colour.npz and record it in source/sources.json."""
    import hashlib
    from pathlib import Path
    source = Path(source)
    meta = json.loads((source / 'sources.json').read_text())
    rgb, observed = tile_colour(path, meta)
    with np.load(path) as data:
        scenes = [str(s) for s in data['scenes']]
    out = io.BytesIO()
    np.savez_compressed(out, rgb=rgb, observed=observed)
    (source / NAME).write_bytes(out.getvalue())
    meta['colour'] = {'version': VERSION, 'source': SOURCE, 'license': LICENSE, 'scenes': scenes,
                      'observed_cells': int(observed.sum()), 'sha256': hashlib.sha256(out.getvalue()).hexdigest()}
    (source / 'sources.json').write_text(json.dumps(meta, indent=2))
    return meta['colour']


def load(source):
    """(rgb, observed) cropped for a tile by crop()."""
    with np.load(source / NAME) as data:
        return data['rgb'], data['observed']


def green(rgb):
    """Cells whose colour reads as vegetation: green above red and blue by GREEN_MARGIN."""
    r, g, b = (rgb[..., i].astype(np.int64) for i in range(3))
    return (g - r >= GREEN_MARGIN) & (g - b >= GREEN_MARGIN)


def nearest_block(rgb, palette, blocks=ROOF_BLOCKS):
    """The block of `blocks` whose mean texture colour (palette) is nearest an RGB colour; ties by order."""
    colour = np.asarray(rgb, np.float64)
    return min(blocks, key=lambda block: (float(np.sum((np.asarray(palette[block], np.float64) - colour) ** 2)),
                                          blocks.index(block)))


WALL_SHADE = 0.7  # a wall takes this share of its roof colour, so it reads darker than the roof above it


def wall_shade_block(median_rgb, palette):
    """The roof block nearest a darker shade of a footprint's median colour (issue #158 wall shading)."""
    return nearest_block([channel * WALL_SHADE for channel in median_rgb], palette)


def roof_block(rgb, observed, mask, palette):
    """(block, median RGB) for a footprint, or (None, None) with fewer than MIN_ROOF_CELLS observed cells."""
    cells = mask & observed
    if int(cells.sum()) < MIN_ROOF_CELLS:
        return None, None
    colour = [int(np.median(rgb[..., i][cells])) for i in range(3)]
    return nearest_block(colour, palette), colour
