"""Trees for an atlas page from the Meta/WRI global 1 m canopy height map, found once when the page is planned.

The canopy height map (Meta and WRI 2024, v6; heights in whole metres modelled from Maxar imagery) is read
over the page envelope (plus HALO) onto the page's 1 m grid. A tree is a local maximum of the smoothed
canopy at least MIN_TOP_M tall, one per crown radius (as detail_trees does for LiDAR); its crown is the
marker-watershed region around it. The page keeps the trees, not the raster: indexes/canopy-trees.npz holds
each tree's position, height, crown radius and crown shape (7 bytes a tree), where the raster itself is
2-8 MB a page. Runners and browser builds read that file, so every builder plants the same trees.

At build time metric_world turns each tree into blocks (voxels): a crown of the tree's radius and height
shaped by its crown class, and a trunk. Observed: position, height and crown footprint. Estimated: trunk,
crown underside and the leaf block (oak, birch or spruce from crown shape, never a species claim).
"""
import io
import math

import numpy as np

VERSION = 'meta-wri-chm-v6-trees-1'
NAME = 'canopy-trees.npz'
HALO = 64              # metres around the envelope, as the way crop and the land cover
ZOOM = 9               # the map's tiles are zoom-9 Web Mercator quadkeys, 65536 px square
CHM = ('https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float/chm/{quadkey}.tif')
LICENSE = ('CC BY 4.0, Meta and World Resources Institute (WRI) 2024, High Resolution Canopy Height Maps; '
           'source imagery (c) 2016 Maxar')
SOURCE = f'Meta/WRI High Resolution Canopy Height Map v6 (1 m); {LICENSE}'
MIN_CANOPY_M = 2.0     # canopy below this is ground cover, not crown
MIN_TOP_M = 5.0        # a tree top: smaller maxima are shrubs, crops and model noise
MIN_AREA_M2 = 12.0     # a crown: at least ~2 m across
BAND = 512             # rows of the page grid detected at once
OVERLAP = 64           # rows read beyond a band: the widest crown (0.4 h + 2 m) and suppression radius fit
SHAPES = ('oak', 'birch', 'spruce')
LIMITATION = ('Trees: position, height and crown radius from the Meta/WRI canopy height map (modelled from '
              'satellite imagery, not measured); trunk, branches, crown profile and leaf block estimated.')
REACH = 32             # metres beyond a tile a crown can reach into it from (radius <= 25.5 m)


def quadkeys(lon_lat_box, zoom=ZOOM):
    """Quadkeys of the zoom-level Web Mercator tiles covering a (west, south, east, north) WGS84 box."""
    west, south, east, north = lon_lat_box

    def xy(lon, lat):
        n, lr = 2 ** zoom, math.radians(lat)
        return (min(n - 1, int((lon + 180) / 360 * n)),
                min(n - 1, int((1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n)))
    x0, y0 = xy(west, north)
    x1, y1 = xy(east, south)
    return [''.join(str(((x >> b) & 1) + 2 * ((y >> b) & 1)) for b in range(zoom - 1, -1, -1))
            for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


def missing(url):
    """True only when the bucket itself answers 403/404 for a tile (S3 answers 403 for a missing key)."""
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(url, method='HEAD'), timeout=30).close()
    except urllib.error.HTTPError as error:
        return error.code in (403, 404)
    except OSError:
        return False
    return False


def page_grid(plan):
    """(crs, west, north, width, height) of the page's 1 m grid: the envelope plus HALO."""
    env = plan['atlas']['envelope']
    west, north = env['west'] - HALO, env['north'] + HALO
    return (plan['frame']['crs'], west, north,
            int(math.ceil(env['east'] + HALO - west)), int(math.ceil(north - (env['south'] - HALO))))


def read_sources(crs, west, north, width, height):
    """[(array, transform, crs)] of the canopy map windows covering the page grid (uint8 metres)."""
    import rasterio
    from rasterio.errors import RasterioIOError
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds
    box = transform_bounds(crs, 'EPSG:4326', west, north - height, west + width, north, densify_pts=21)
    sources = []
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_MULTIRANGE='YES', GDAL_CACHEMAX=64,
                      GDAL_HTTP_MAX_RETRY='5', GDAL_HTTP_RETRY_DELAY='2'):
        for key in quadkeys(box):
            url = CHM.format(quadkey=key)
            try:
                source = rasterio.open('/vsicurl/' + url)
            except RasterioIOError:
                if missing(url):
                    continue  # no land canopy mapped there (open ocean, ice)
                raise  # a blocked host or a network error fails the page; it never publishes treeless
            with source:
                bounds = transform_bounds(crs, source.crs, west, north - height, west + width, north, densify_pts=21)
                window = from_bounds(*bounds, transform=source.transform).round_offsets().round_lengths()
                window = Window(window.col_off - 2, window.row_off - 2, window.width + 4, window.height + 4)
                window = window.intersection(Window(0, 0, source.width, source.height))
                sources.append((source.read(1, window=window), source.window_transform(window), source.crs))
    return sources


def band_canopy(sources, crs, west, north, width, row0, rows):
    """Canopy heights (float32 metres) on rows row0..row0+rows of the page grid; 0 where unmapped."""
    from affine import Affine
    from rasterio.transform import from_origin, rowcol
    from rasterio.warp import Resampling, reproject, transform_bounds
    chm = np.zeros((rows, width), np.float32)
    for array, transform, source_crs in sources:
        # Only the source rows under this band: warping from the whole page's source each band costs GBs.
        left, bottom, right, top = transform_bounds(crs, source_crs, west, north - row0 - rows, west + width,
                                                    north - row0, densify_pts=21)
        r0, c0 = rowcol(transform, left, top, op=math.floor)
        r1, c1 = rowcol(transform, right, bottom, op=math.floor)
        r0, c0 = max(0, r0 - 2), max(0, c0 - 2)
        r1, c1 = min(array.shape[0], r1 + 3), min(array.shape[1], c1 + 3)
        if r1 <= r0 or c1 <= c0:
            continue
        part = np.zeros_like(chm)
        reproject(np.ascontiguousarray(array[r0:r1, c0:c1]), part,
                  src_transform=transform * Affine.translation(c0, r0), src_crs=source_crs,
                  dst_transform=from_origin(west, north - row0, 1, 1), dst_crs=crs,
                  resampling=Resampling.bilinear)  # no nodata: 0 is a height, and cells off the source stay 0
        np.maximum(chm, part, out=chm)
    return chm


def tops(smooth, min_height=MIN_TOP_M):
    """(rows, cols, heights) of crown tops: local maxima, one per max(3 m, 0.3 h), tallest first (detail_trees)."""
    from scipy import ndimage
    peaks = (smooth == ndimage.maximum_filter(smooth, size=5)) & (smooth >= min_height)
    rows, cols = np.nonzero(peaks)
    heights = smooth[rows, cols]
    order = np.lexsort((cols, rows, -heights))
    kept, buckets, cell = [], {}, 8
    for i in order:
        r, c, h = int(rows[i]), int(cols[i]), float(heights[i])
        limit = max(3.0, 0.3 * h)
        br, bc = r // cell, c // cell
        reach = int(math.ceil(limit / cell))
        if any((r - kr) ** 2 + (c - kc) ** 2 <= limit * limit
               for dr in range(-reach, reach + 1) for dc in range(-reach, reach + 1)
               for kr, kc in buckets.get((br + dr, bc + dc), ())):
            continue
        kept.append(i)
        buckets.setdefault((br, bc), []).append((r, c))
    kept = np.array(kept, np.int64)
    return rows[kept], cols[kept], heights[kept]


def crowns(chm, smooth, rows, cols, heights):
    """Per top: (crown area m², tallest canopy in the crown, share of the crown within 80% of that height).

    Marker watershed on the inverted smoothed canopy (detail_trees.segment), each crown kept within
    max(3 m, 0.4 h + 2 m) of its top."""
    from scipy import ndimage
    canopy = smooth >= MIN_CANOPY_M
    markers = np.zeros(smooth.shape, np.int32)
    markers[~canopy] = 1
    markers[rows, cols] = np.arange(2, len(rows) + 2)
    labels = ndimage.watershed_ift(np.clip(1000 - smooth * 30, 0, 1000).astype(np.uint16), markers)
    labels[~canopy | (labels == 1)] = 0
    rr, cc = np.nonzero(labels)
    label = labels[rr, cc] - 2
    limit = np.maximum(3.0, 0.4 * heights + 2.0)
    near = (rr - rows[label]) ** 2 + (cc - cols[label]) ** 2 <= limit[label] ** 2
    rr, cc, label = rr[near], cc[near], label[near]
    n = len(rows)
    area = np.bincount(label, minlength=n).astype(np.float64)
    top = np.zeros(n, np.float32)
    np.maximum.at(top, label, chm[rr, cc])
    high = np.bincount(label, weights=chm[rr, cc] >= 0.8 * top[label], minlength=n)
    return area, top, high / np.maximum(area, 1.0)


def shape_of(height, radius, top_fraction):
    """Leaf block from crown shape (detail_trees.classify: a visual proxy, never a species claim)."""
    import detail_trees
    return SHAPES.index(detail_trees.classify({'height': height, 'radius': radius, 'top_fraction': top_fraction}))


def detect(chm):
    """Trees in one canopy band: (rows, cols, height m, radius m, shape index)."""
    from scipy import ndimage
    chm = np.where(chm >= MIN_CANOPY_M, chm, 0).astype(np.float32)
    smooth = ndimage.gaussian_filter(chm, 0.8)
    smooth[chm == 0] = 0
    rows, cols, heights = tops(smooth)
    if not len(rows):
        empty = np.zeros(0)
        return empty.astype(np.int64), empty.astype(np.int64), empty, empty, empty.astype(np.uint8)
    area, top, top_fraction = crowns(chm, smooth, rows, cols, heights)
    radius = np.sqrt(area / math.pi)
    keep = (area >= MIN_AREA_M2) & (top >= MIN_TOP_M)
    shape = np.array([shape_of(float(h), float(r), float(f)) for h, r, f in zip(top, radius, top_fraction)], np.uint8)
    return rows[keep], cols[keep], top[keep].astype(np.float64), radius[keep], shape[keep]


def build(plan, sources=None):
    """npz bytes of the page's trees: positions on the page grid (envelope plus HALO), height, radius, shape."""
    crs, west, north, width, height = page_grid(plan)
    sources = read_sources(crs, west, north, width, height) if sources is None else sources
    found = []
    for row0 in range(0, height, BAND):
        lo, hi = max(0, row0 - OVERLAP), min(height, row0 + BAND + OVERLAP)
        rows, cols, heights, radius, shape = detect(band_canopy(sources, crs, west, north, width, lo, hi - lo))
        rows = rows + lo
        core = (rows >= row0) & (rows < row0 + BAND)
        found.append((rows[core], cols[core], heights[core], radius[core], shape[core]))
    rows, cols, heights, radius, shape = (np.concatenate(parts) for parts in zip(*found))
    order = np.lexsort((cols, rows))
    out = io.BytesIO()
    np.savez_compressed(out, x=cols[order].astype(np.uint16), z=rows[order].astype(np.uint16),
                        height=np.clip(np.round(heights[order]), 0, 255).astype(np.uint8),
                        radius_dm=np.clip(np.round(radius[order] * 10), 0, 255).astype(np.uint8),
                        shape=shape[order], west=np.float64(west), north=np.float64(north),
                        width=np.int64(width), height_m=np.int64(height), version=np.array(VERSION))
    return out.getvalue()


def tile_trees(path, meta, reach=REACH):
    """Trees whose crowns can reach one tile, in its cell coordinates: {col, row, height, radius, shape}.

    col/row are the top's cell (0..size-1 inside the tile; outside for a neighbour's tree)."""
    with np.load(path) as data:
        if str(data['version']) != VERSION:
            raise ValueError(f'{path} is {data["version"]}, not {VERSION}')
        x, z = data['x'].astype(np.int64), data['z'].astype(np.int64)
        west, north = float(data['west']), float(data['north'])
        heights, radius, shape = data['height'], data['radius_dm'], data['shape']
        width, height = int(data['width']), int(data['height_m'])
    dx, dz = meta['west'] - west, north - meta['north']
    size = meta['size']
    if dx != round(dx) or dz != round(dz):
        raise ValueError('The tile is off the page canopy grid')
    dx, dz = int(dx), int(dz)
    if dx < 0 or dz < 0 or dx + size > width or dz + size > height:
        raise ValueError('The tile lies outside the page canopy')
    col, row = x - dx, z - dz
    keep = (col >= -reach) & (col < size + reach) & (row >= -reach) & (row < size + reach)
    return {'col': col[keep], 'row': row[keep], 'height': heights[keep].astype(np.int64),
            'radius_dm': radius[keep].astype(np.int64), 'shape': shape[keep].astype(np.int64)}


# Blocks, as metric_world palette keys. Leaves are persistent: no log within reach must not make them decay.
LEAVES = tuple(f'{kind}_leaves[distance=7,persistent=true,waterlogged=false]' for kind in SHAPES)
LOGS = ('oak_log', 'oak_log', 'spruce_log')  # birch shape keeps oak bark, as detail_trees.LOGS
BLOCKS = LEAVES + tuple(f'{log}[axis={axis}]' for log in ('oak_log', 'spruce_log') for axis in 'yxz')
DIRECTIONS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))


def unit(*values):
    """Deterministic uniform [0, 1) per element from integer arrays (the same in every numpy build)."""
    h = np.uint64(1469598103934665603)
    for value in values:
        h = (h ^ np.asarray(value).astype(np.int64).astype(np.uint64)) * np.uint64(1099511628211)
        h ^= h >> np.uint64(29)
    return (h >> np.uint64(11)).astype(np.float64) / float(2 ** 53)


def log_block(shape, axis):
    return BLOCKS.index(f'{LOGS[shape]}[axis={axis}]')


def voxels(trees, ground, trunk_ok, crown_ok, size):
    """Blocks of the trees inside one tile: (x, y, z, block index into BLOCKS, planted, rejected).

    Integer and correctly rounded arithmetic only, so native and Pyodide builds place the same blocks.
    trees: tile_trees(); ground: the tile's ground block y per cell; trunk_ok / crown_ok: cells where a trunk
    may stand and a crown may grow. Each crown cell belongs to the tree it is relatively nearest (distance
    over radius). A tree whose top lies in the tile stands on its top cell, or the nearest trunk cell of its
    crown within 3 m; without one it is not planted. A neighbour's tree is only its crown here."""
    n = len(trees['col'])
    if not n:
        nothing = np.zeros(0, np.int64)
        return nothing, nothing, nothing, nothing, 0, 0
    col, row, shape = trees['col'], trees['row'], trees['shape']
    r_dm = np.maximum(trees['radius_dm'], 15)
    height = np.maximum(trees['height'], 4)
    base = np.where(shape == 2, np.maximum(1, (height * 20 + 50) // 100), np.maximum(2, (height * 35 + 50) // 100))
    gy = ground[np.clip(row, 0, size - 1), np.clip(col, 0, size - 1)].astype(np.int64)
    # Crown cells, grouped by radius so each group shares one offset grid.
    parts = []
    reach = (r_dm + 9) // 10
    for rc in np.unique(reach):
        idx = np.flatnonzero(reach == rc)
        dz, dx = np.mgrid[-rc:rc + 1, -rc:rc + 1]
        d2 = (dx * dx + dz * dz).ravel()
        t, o = np.nonzero(d2[None, :] * 100 <= (r_dm[idx] ** 2)[:, None])
        parts.append((idx[t], dx.ravel()[o], dz.ravel()[o], d2[o]))
    tree, dx, dz, d2 = (np.concatenate(p) for p in zip(*parts))
    cx, cz = col[tree] + dx, row[tree] + dz
    keep = (cx >= 0) & (cx < size) & (cz >= 0) & (cz < size)
    keep[keep] = crown_ok[cz[keep], cx[keep]]
    tree, d2, cx, cz = tree[keep], d2[keep], cx[keep], cz[keep]
    u2 = d2 * 100 / (r_dm[tree] ** 2).astype(np.float64)
    key = cz * size + cx
    order = np.lexsort((tree, u2, key))
    first = np.ones(len(order), bool)
    first[1:] = key[order][1:] != key[order][:-1]
    pick = order[first]
    tree, d2, cx, cz, u2 = tree[pick], d2[pick], cx[pick], cz[pick], u2[pick]
    # Trunks: a tree whose top is in this tile stands at its top, or the nearest trunk cell of its crown.
    home = (col >= 0) & (col < size) & (row >= 0) & (row < size)
    trunk_x, trunk_z = np.full(n, -1, np.int64), np.full(n, -1, np.int64)
    cand = np.flatnonzero(home[tree] & (d2 <= 9) & trunk_ok[cz, cx])
    if len(cand):
        cand = cand[np.lexsort((cz[cand] * size + cx[cand], d2[cand], tree[cand]))]
        firsts = np.ones(len(cand), bool)
        firsts[1:] = tree[cand][1:] != tree[cand][:-1]
        trunk_x[tree[cand[firsts]]], trunk_z[tree[cand[firsts]]] = cx[cand[firsts]], cz[cand[firsts]]
    planted = home & (trunk_x >= 0)
    keep = (~home | planted)[tree]
    tree, cx, cz, u2 = tree[keep], cx[keep], cz[keep], u2[keep]
    # Crown columns: an ellipsoid for broad crowns, a cone for spruce; ragged edges from a fixed hash.
    h, b, g, s = height[tree], base[tree], gy[tree], shape[tree]
    span = (h - b).astype(np.float64)
    root = np.sqrt(np.maximum(0.0, 1.0 - u2))
    top = np.where(s == 2, g + h - np.round(span * np.sqrt(u2)), g + b + np.round(span * (1 + root) / 2))
    bottom = np.where(s == 2, g + b, g + b + np.round(span * (1 - root) / 2))
    top, bottom = top.astype(np.int64), bottom.astype(np.int64)
    rough = unit(cx, cz, tree, 1)
    top -= (((u2 > 0.2) & (rough < 0.15)) | ((u2 > 0.6) & (rough < 0.35))).astype(np.int64)
    bottom += ((u2 > 0.6) & (unit(cx, cz, tree, 2) < 0.35)).astype(np.int64)
    bottom = np.maximum(bottom, ground[cz, cx].astype(np.int64) + 1)
    keep = top >= bottom
    top, bottom, cx, cz, s = top[keep], bottom[keep], cx[keep], cz[keep], s[keep]
    count = (top - bottom + 1).astype(np.intp)  # np.repeat takes platform ints: int32 under Pyodide (wasm32)
    starts = np.repeat(np.cumsum(count) - count, count)
    xs, zs = np.repeat(cx, count), np.repeat(cz, count)
    ys = np.repeat(bottom, count) + np.arange(int(count.sum())) - starts
    blocks = np.repeat(s, count)  # LEAVES are indexed by shape
    # Trunks and branches, after the leaves so they win a shared cell.
    lx, ly, lz, lb = [], [], [], []
    for t in np.flatnonzero(planted):
        k, x, z = int(shape[t]), int(trunk_x[t]), int(trunk_z[t])
        ground_y, h, b = int(ground[z, x]), int(height[t]), int(base[t])
        top_y = int(gy[t]) + (h - 2 if k == 2 else b + (h - b) * 2 // 5)
        for y in range(ground_y + 1, top_y + 1):
            lx.append(x); ly.append(y); lz.append(z); lb.append(log_block(k, 'y'))
        if k != 0 or r_dm[t] < 30 or top_y <= ground_y + 1:
            continue
        roll = unit(np.array([t, col[t], row[t]]), 3)
        branches = 2 + int(roll[0] * 3)
        length = 1 + min(3, int(r_dm[t]) // 20)
        start = int(roll[1] * 8)
        for i in range(branches):
            ddx, ddz = DIRECTIONS[(start + i * 8 // branches) % 8]
            axis = 'x' if ddx else 'z'
            by = top_y - int(roll[2] * 2)
            for step in range(1, length + 1):
                bx, bz = x + ddx * step, z + ddz * step
                if 0 <= bx < size and 0 <= bz < size and crown_ok[bz, bx]:
                    lx.append(bx); ly.append(by + step // 2); lz.append(bz); lb.append(log_block(k, axis))
    if lx:
        xs, ys, zs = (np.concatenate([a, np.array(v, np.int64)]) for a, v in ((xs, lx), (ys, ly), (zs, lz)))
        blocks = np.concatenate([blocks, np.array(lb, np.int64)])
    # One block a cell: the last written (a log over leaves), in a fixed order.
    cell = (ys * size + zs) * size + xs
    _, last = np.unique(cell[::-1], return_index=True)
    last = len(cell) - 1 - last
    return xs[last], ys[last], zs[last], blocks[last].astype(np.int64), int(planted.sum()), int((home & ~planted).sum())


def crop(path, source):
    """Write the trees reaching a tile into source/canopy-trees.npz and record them in source/sources.json."""
    import hashlib
    import json
    from pathlib import Path
    source = Path(source)
    meta = json.loads((source / 'sources.json').read_text())
    trees = tile_trees(path, meta)
    out = io.BytesIO()
    np.savez_compressed(out, **trees)
    (source / NAME).write_bytes(out.getvalue())
    meta['canopy'] = {'version': VERSION, 'source': SOURCE, 'license': LICENSE, 'trees_in_reach': int(len(trees['col'])),
                      'sha256': hashlib.sha256(out.getvalue()).hexdigest()}
    (source / 'sources.json').write_text(json.dumps(meta, indent=2))
    return meta['canopy']
