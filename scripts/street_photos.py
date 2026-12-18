"""Measured facade colour from open street-level photos (Panoramax; Mapillary when MAPILLARY_TOKEN is set).

For one tile: find photos within reach of its walls, register each photo's heading against the tile's own
skyline, project exposed wall cells into the photo through the voxel world (occluded cells are skipped),
and take each building's lit-wall colour from the pixels. Only 360-degree panoramas and perspective photos
with a published field of view are used: a photo whose geometry is not stated is not guessed.

Photos are CC BY-SA 4.0 (Panoramax and Mapillary); every used photo's id, author and licence goes into the
facade receipt. Never Google Street View or Google tiles (AGENTS.md).
"""
import io
import json
import math
import os
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import Transformer

PANORAMAX = 'https://api.panoramax.xyz/api/search'
MAPILLARY = 'https://graph.mapillary.com/images'
REACH_M = 30.0          # farthest wall sampled from a photo
SKYLINE_M = 120.0       # farthest structure the skyline check models
KNOWN_M = 40.0          # a bearing is compared only if the tile covers its first KNOWN_M metres
CAMERA_M = 2.0          # lens above the ground under the photo (car roof or helmet rig)
MAX_PHOTOS = 300        # per tile, spatially thinned
THIN_M = 6.0            # at most one photo per THIN_M x THIN_M cell
HEADING_SEARCH = 15     # degrees either side of the sequence's mount-corrected heading
MOUNT_AGREE = 3         # photos of a sequence that must agree on a mount offset before it is used
SKYLINE_TOLERANCE = 3.0  # median skyline error (degrees) a registered photo may have
MIN_SAMPLES, MIN_CELLS = 40, 8
USER_AGENT = 'earthcraft-facades/1 (+https://github.com/EricSpencer00/earthcraft)'
LICENCE = 'CC BY-SA 4.0'
# Wall blocks a measured colour may become: plain, flat-faced materials.
FACADE_BLOCKS = ([f'{c}_concrete' for c in ('white', 'light_gray', 'gray', 'black', 'brown', 'red', 'orange', 'yellow',
                                            'lime', 'green', 'cyan', 'light_blue', 'blue', 'purple', 'magenta', 'pink')] +
                 [f'{c}_terracotta' for c in ('white', 'light_gray', 'gray', 'black', 'brown', 'red', 'orange', 'yellow',
                                              'lime', 'green', 'cyan', 'light_blue', 'blue', 'purple', 'magenta', 'pink')] +
                 ['terracotta', 'bricks', 'smooth_sandstone', 'smooth_stone', 'calcite', 'quartz_block', 'stone_bricks',
                  'polished_andesite', 'mud_bricks', 'birch_planks', 'oak_planks', 'spruce_planks', 'dark_oak_planks'])


def _get(url, headers=None, limit=64 * 2**20):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'{urllib.parse.urlsplit(url).netloc}: response over {limit} bytes')
    return data


def panoramax(bbox, cap=MAX_PHOTOS * 8, get=_get):
    """Photo records in bbox (lon0, lat0, lon1, lat1) from the Panoramax federation (keyless)."""
    url, out = f'{PANORAMAX}?bbox={",".join(f"{v:.6f}" for v in bbox)}&limit=500', []
    while url and len(out) < cap:
        page = json.loads(get(url))
        for item in page.get('features', []):
            p = item['properties']
            fov = (p.get('pers:interior_orientation') or {}).get('field_of_view')
            href = (item.get('assets', {}).get('sd') or {}).get('href')
            if p.get('view:azimuth') is None or not fov or not href:
                continue
            producer = p.get('geovisio:producer') or next((v['name'] for v in item.get('providers', [])
                                                          if 'producer' in v.get('roles', [])), None)
            out.append({'source': 'Panoramax', 'id': item['id'], 'sequence': item.get('collection'),
                        'lonlat': item['geometry']['coordinates'],
                        'heading': float(p['view:azimuth']), 'fov': float(fov), 'url': href,
                        'captured': p.get('datetime'), 'author': producer, 'licence': p.get('license')})
        url = next((link['href'] for link in page.get('links', []) if link.get('rel') == 'next'), None)
    return out


def mapillary(bbox, token, cap=MAX_PHOTOS * 8, get=_get):
    """Photo records in bbox from Mapillary (needs a client token; it is never logged or recorded)."""
    fields = 'id,computed_geometry,geometry,computed_compass_angle,compass_angle,camera_type,camera_parameters,' \
             'thumb_2048_url,captured_at,creator,width,height,sequence'
    query = urllib.parse.urlencode({'bbox': ','.join(f'{v:.6f}' for v in bbox), 'fields': fields, 'limit': min(cap, 2000)})
    page = json.loads(get(f'{MAPILLARY}?{query}', headers={'Authorization': f'OAuth {token}'}))
    out = []
    for item in page.get('data', []):
        heading = item.get('computed_compass_angle', item.get('compass_angle'))
        geometry = item.get('computed_geometry') or item.get('geometry')
        if heading is None or not geometry or not item.get('thumb_2048_url'):
            continue
        if item.get('camera_type') in ('spherical', 'equirectangular'):
            fov = 360.0
        elif item.get('camera_parameters') and item.get('width'):
            fov = math.degrees(2 * math.atan(0.5 / item['camera_parameters'][0]))  # focal is relative to width
        else:
            continue
        out.append({'source': 'Mapillary', 'id': str(item['id']), 'sequence': item.get('sequence'),
                    'lonlat': geometry['coordinates'],
                    'heading': float(heading), 'fov': fov, 'url': item['thumb_2048_url'],
                    'captured': item.get('captured_at'), 'author': (item.get('creator') or {}).get('username'),
                    'licence': 'CC-BY-SA-4.0'})
    return out


def thin(photos, xy, spacing=THIN_M, cap=MAX_PHOTOS):
    """One photo per spacing-metre cell, newest first, at most cap."""
    order = sorted(range(len(photos)), key=lambda i: str(photos[i].get('captured') or ''), reverse=True)
    seen, keep = set(), []
    for i in order:
        key = (int(xy[i][0] // spacing), int(xy[i][1] // spacing))
        if key not in seen:
            seen.add(key)
            keep.append(i)
        if len(keep) >= cap:
            break
    return keep


# -- geometry

def angles(cam, points):
    """(bearing from north, elevation) in degrees from cam (x east, z south, y up) to points (N x 3)."""
    d = np.asarray(points, float) - np.asarray(cam, float)
    bearing = np.degrees(np.arctan2(d[:, 0], -d[:, 2])) % 360
    elevation = np.degrees(np.arctan2(d[:, 1], np.hypot(d[:, 0], d[:, 2])))
    return bearing, elevation


def to_pixels(bearing, elevation, heading, fov, width, height):
    """Image (u, v) for directions; NaN outside the frame. 360 photos are equirectangular with the
    heading at the centre column; others are level pinhole images of horizontal field fov."""
    rel = (np.asarray(bearing) - heading + 180) % 360 - 180
    if fov >= 359:
        return (0.5 + rel / 360) * width, (0.5 - np.asarray(elevation) / 180) * height
    f = (width / 2) / math.tan(math.radians(fov) / 2)
    rr, ee = np.radians(rel), np.radians(elevation)
    with np.errstate(invalid='ignore', divide='ignore'):
        u = width / 2 + f * np.tan(rr)
        v = height / 2 - f * np.tan(ee) / np.cos(rr)
    bad = (np.abs(rel) >= fov / 2) | (u < 0) | (u >= width) | (v < 0) | (v >= height)
    return np.where(bad, np.nan, u), np.where(bad, np.nan, v)


def visible(cam, targets, solid_at, step=0.4, near=0.9):
    """Targets (N x 3 cell centres) with a clear line from cam: no solid cell on the ray before the last
    `near` metres. solid_at(x, y, z) takes integer arrays (cells beyond the tile count as open)."""
    cam, targets = np.asarray(cam, float), np.asarray(targets, float)
    d = targets - cam
    length = np.linalg.norm(d, axis=1)
    steps = np.arange(step, length.max() if len(length) else 0, step)
    clear = np.ones(len(targets), bool)
    for s in steps:
        live = clear & (s < length - near)
        if not live.any():
            break
        p = cam + d[live] * (s / length[live])[:, None]
        hit = solid_at(np.floor(p[:, 0]).astype(int), np.floor(p[:, 1]).astype(int), np.floor(p[:, 2]).astype(int))
        idx = np.flatnonzero(live)
        clear[idx[hit]] = False
    return clear


def skyline_model(cam, top_y, reach=SKYLINE_M, step=0.5):
    """Modelled skyline elevation (deg) per 1-degree bearing from cam over a [z, x] top-height grid, and
    whether the grid covers each bearing's first KNOWN_M metres (only those are compared with the photo)."""
    Z, X = top_y.shape
    bearings = np.radians(np.arange(360))
    dist = np.arange(1.0, reach, step)
    xs = cam[0] + np.sin(bearings)[:, None] * dist[None, :]
    zs = cam[2] - np.cos(bearings)[:, None] * dist[None, :]
    inside = (xs >= 0) & (xs < X) & (zs >= 0) & (zs < Z)
    tops = np.where(inside, top_y[np.clip(zs.astype(int), 0, Z - 1), np.clip(xs.astype(int), 0, X - 1)] + 1, -1e9)
    elevation = np.degrees(np.arctan2(tops - cam[1], dist[None, :])).max(axis=1)
    return elevation, inside[:, dist <= KNOWN_M].all(axis=1)


def sky_mask(rgb):
    """Sky pixels: bright and blue-leaning, or bright and grey (overcast)."""
    img = np.asarray(rgb, float)
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    lum = img.mean(axis=-1)
    blue = (b > r + 12) & (b >= g - 5) & (lum > 110)
    grey = (lum > 185) & (img.max(axis=-1) - img.min(axis=-1) < 30)
    return blue | grey


def skyline_observed(rgb, fov):
    """Observed skyline elevation (deg) per 1-degree bearing relative to the photo heading (index 0 is
    heading-180 for 360 photos); NaN where a column has no sky at its top."""
    from scipy import ndimage
    img = np.asarray(rgb)
    height, width = img.shape[:2]
    sky = sky_mask(img[: height // 2])
    # Overhead wires and thin poles cross the sky: non-sky runs thinner than ~1 degree are not the skyline.
    thick = max(3, height // 180)
    solid = ndimage.binary_opening(~sky, structure=np.ones((thick, thick), bool))
    run = np.cumprod(~solid, axis=0)       # open sky from the top row down
    edge = run.sum(axis=0).astype(float)   # first structure row per column
    edge[solid[0]] = np.nan
    rel = np.arange(360) - 180.0
    if fov >= 359:
        cols = ((0.5 + rel / 360) * width).astype(int).clip(0, width - 1)
        return 90 - edge[cols] * 180 / height
    f = (width / 2) / math.tan(math.radians(fov) / 2)
    out = np.full(360, np.nan)
    ok = np.abs(rel) < fov / 2 - 1
    u = (width / 2 + f * np.tan(np.radians(rel[ok]))).astype(int).clip(0, width - 1)
    out[ok] = np.degrees(np.arctan((height / 2 - edge[u]) * np.cos(np.radians(rel[ok])) / f))
    return out


def register(observed, modelled, comparable, heading, search=HEADING_SEARCH, step=1):
    """Heading correction (deg), camera tilt and median skyline error that best align the observed and
    modelled skylines; (None, None, None) when too few bearings show structure in both.

    A pitched or rolled camera (a car on a hill) lifts the observed skyline by about
    a*cos(rel) + b*sin(rel) at bearing rel from the heading; (a, b) is fitted for each heading."""
    rel = np.radians(np.arange(360) - 180.0)
    basis = np.stack([np.cos(rel), np.sin(rel), np.ones(360)], 1)
    best = (None,)
    for delta in range(-search, search + 1, step):
        bearings = (np.arange(360) - 180 + heading + delta).astype(int) % 360
        m, c = modelled[bearings], comparable[bearings]
        ok = c & ~np.isnan(observed) & (m > 4)
        if ok.sum() < 30:
            continue
        residual = observed[ok] - m[ok]
        keep = np.abs(residual - np.median(residual)) <= 6  # a white wall under cloud reads as sky: start without it
        for _ in range(3):  # trimmed least squares: trees and cars the model lacks are outliers
            if keep.sum() < 20:
                break
            tilt, *_ = np.linalg.lstsq(basis[ok][keep], residual[keep], rcond=None)
            tilt[2] = 0.0 if abs(tilt[2]) > 3 else tilt[2]
            error = np.abs(residual - basis[ok] @ tilt)
            keep = error <= max(2.0, np.quantile(error, 0.7))
        if keep.sum() < 20 or max(abs(tilt[0]), abs(tilt[1])) > 12:
            continue
        score = float(np.minimum(error, 10).mean())  # ties in the median are common; the clipped mean breaks them
        if best[0] is None or score < best[0]:
            best = (score, delta, (float(tilt[0]), float(tilt[1]), float(tilt[2])), float(np.median(error)))
    return best[1:] if best[0] is not None else (None, None, None)


# -- colour

def lab(rgb):
    c = np.asarray(rgb, float) / 255
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def wall_colour(samples, cells=MIN_CELLS):
    """Lit-wall colour of a building from its pixel samples: foliage and deep shade are dropped, then the median of
    the samples between the 40th and 95th lightness percentile (windows and shade below, glare above)."""
    if len(samples.get('cells', ())) < cells:
        return None
    s = np.asarray(samples['rgb'], float).reshape(-1, 3)
    c = lab(s)
    # Foliage: green-leaning (a* below -4) and not light; light sage paint stays. Deep shade and window
    # glass (L* under 22) say nothing about the paint.
    s, c = s[~((c[:, 1] < -4) & (c[:, 0] < 62)) & (c[:, 0] >= 22)], None
    if len(s) < MIN_SAMPLES:
        return None
    lightness = lab(s)[:, 0]
    lo, hi = np.quantile(lightness, [0.4, 0.95])
    lit = s[(lightness >= lo) & (lightness <= hi)]
    return [int(round(v)) for v in np.median(lit, axis=0)], int(len(s))


TEXTURES = {'smooth_sandstone': 'sandstone_top', 'quartz_block': 'quartz_block_side'}  # blocks named apart from their texture


def block_colours(jar=None):
    configured = jar or os.environ.get('EARTHCRAFT_CLIENT_JAR')
    path = (Path(configured).expanduser() if configured else
            Path.home() / 'Library/Application Support/minecraft/versions/1.21.10/1.21.10.jar')
    out = {}
    with zipfile.ZipFile(path) as archive:
        for block in FACADE_BLOCKS:
            texture = TEXTURES.get(block, block)
            image = Image.open(io.BytesIO(archive.read(f'assets/minecraft/textures/block/{texture}.png'))).convert('RGB')
            out[f'minecraft:{block}'] = np.asarray(image, float).mean(axis=(0, 1))
    return out


def nearest_block(rgb, colours):
    names = list(colours)
    distance = np.linalg.norm(lab(np.array([colours[n] for n in names])) - lab(rgb), axis=1)
    i = int(np.argmin(distance))
    return names[i], round(float(distance[i]), 1)


# -- per tile

def gather(meta, size, work, guard, token=None, get=_get, log=None):
    """Photos within reach of the tile, downloaded under work (byte-capped by guard), each with its local
    position {x, z} in tile metres. Returns (photos, search receipt)."""
    to_lonlat = Transformer.from_crs(meta['crs'], 4326, always_xy=True)
    to_local = Transformer.from_crs(4326, meta['crs'], always_xy=True)
    west, north = meta['west'], meta['north']
    corners = [to_lonlat.transform(west + dx, north - dz) for dx in (-REACH_M, size + REACH_M)
               for dz in (-REACH_M, size + REACH_M)]
    bbox = (min(c[0] for c in corners), min(c[1] for c in corners), max(c[0] for c in corners), max(c[1] for c in corners))
    receipt = {'bbox_lonlat': [round(v, 6) for v in bbox], 'searched': {}}
    found = []
    for name, search in (('Panoramax', lambda: panoramax(bbox, get=get)),
                         ('Mapillary', (lambda: mapillary(bbox, token, get=get)) if token else None)):
        if search is None:
            continue
        try:
            records = search()
            receipt['searched'][name.lower()] = len(records)
            found += records
        except Exception as error:  # noqa: BLE001 - one source down leaves the other
            receipt['searched'][name.lower()] = f'error: {type(error).__name__}'
    xy = []
    for record in found:
        e, n = to_local.transform(*record['lonlat'][:2])
        xy.append((e - west, north - n))
    near = [i for i, (x, z) in enumerate(xy) if -REACH_M <= x <= size + REACH_M and -REACH_M <= z <= size + REACH_M]
    keep = [near[i] for i in thin([found[i] for i in near], [xy[i] for i in near])]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    photos, failed = [], {}
    for i in keep:
        record = dict(found[i], x=xy[i][0], z=xy[i][1])
        path = work / f"{record['source'].lower()}-{record['id']}.jpg"
        try:
            data = get(record['url'], limit=8 * 2**20)
            guard.write_bytes(path, data)
        except Exception as error:  # noqa: BLE001 - an unreachable photo is skipped and counted
            host = urllib.parse.urlsplit(record['url']).netloc
            failed[host] = failed.get(host, 0) + 1
            continue
        record['path'] = str(path)
        record.pop('url', None)
        photos.append(record)
    receipt.update(near=len(near), thinned=len(keep), downloaded=len(photos))
    if failed:
        receipt['download_failed_by_host'] = failed
    return photos, receipt


def mount_offsets(coarse):
    """{sequence: degrees from the published heading to the photo centre}. A 360 camera can be mounted
    sideways to the direction of travel the heading records; one rig keeps one offset, so the offset is the
    one most photos of the sequence agree on (a street canyon alone matches itself turned 180 degrees)."""
    by = {}
    for sequence, delta in coarse:
        if sequence is not None and delta is not None:
            by.setdefault(sequence, []).append(delta)
    out = {}
    for sequence, deltas in by.items():
        deltas = np.asarray(deltas, float)
        votes = [np.sum(np.abs((deltas - centre + 180) % 360 - 180) <= 15) for centre in range(0, 360, 5)]
        centre = int(np.argmax(votes)) * 5
        if votes[centre // 5] >= MOUNT_AGREE and votes[centre // 5] * 2 > len(deltas):
            near = deltas[np.abs((deltas - centre + 180) % 360 - 180) <= 15]
            out[sequence] = int(round(centre + np.mean((near - centre + 180) % 360 - 180))) % 360
    return out


def measure(photos, cells, ground, top_y, solid_at):
    """{building label: {'rgb': [samples], 'cells': {cell}, 'photos': {photo id}}} and per-photo records.

    cells: exposed wall cells (z, x, y, dx, dz, building) as regional_facades.exposed returns them.
    ground/top_y: [z, x] ground and top heights. solid_at(x, y, z): occupancy over the tile."""
    Z, X = ground.shape
    centres = np.stack([cells['x'] + 0.5 + cells['dx'] * 0.5, cells['y'] + 0.5, cells['z'] + 0.5 + cells['dz'] * 0.5], 1)
    lit = cells['y'] >= ground[cells['z'], cells['x']] + 3   # above parked cars and fences
    samples, records, views = {}, [], []
    for photo in photos:  # pass 1: skylines, and a full-circle heading fit for the mount offset
        cx, cz = photo['x'], photo['z']
        col, row = int(np.clip(cx, 0, X - 1)), int(np.clip(cz, 0, Z - 1))
        cam = np.array([cx, ground[row, col] + 1 + CAMERA_M, cz])
        record = {'source': photo['source'], 'id': photo['id']}
        records.append(record)
        try:
            with Image.open(photo['path']) as opened:
                observed = skyline_observed(np.asarray(opened.convert('RGB')), photo['fov'])
        except Exception as error:  # noqa: BLE001
            record['rejected'] = f'unreadable: {type(error).__name__}'
            continue
        modelled, comparable = skyline_model(cam, top_y)
        coarse = register(observed, modelled, comparable, photo['heading'], search=180, step=2) \
            if photo['fov'] >= 359 else (None, None, None)
        views.append((photo, record, cam, observed, modelled, comparable, coarse))
    offsets = mount_offsets([(v[0].get('sequence'), v[6][0] if v[6][2] is not None and v[6][2] <= 2 * SKYLINE_TOLERANCE
                              else None) for v in views])
    for photo, record, cam, observed, modelled, comparable, _ in views:  # pass 2: register, project, sample
        mount = offsets.get(photo.get('sequence'), 0)
        delta, tilt, error = register(observed, modelled, comparable, photo['heading'] + mount)
        if delta is None or error > SKYLINE_TOLERANCE:
            record['rejected'] = 'skyline' if delta is not None else 'no skyline'
            record['skyline_error_deg'] = None if error is None else round(error, 1)
            continue
        delta += mount
        record.update(heading_correction_deg=delta, mount_offset_deg=mount, tilt_deg=[round(t, 1) for t in tilt],
                      skyline_error_deg=round(error, 1))
        offset = centres - cam
        distance = np.hypot(offset[:, 0], offset[:, 2])
        facing = (cells['dx'] * -offset[:, 0] + cells['dz'] * -offset[:, 2]) > 0.35 * np.maximum(distance, 1e-6)
        pick = np.flatnonzero(lit & facing & (distance <= REACH_M) & (distance >= 2))
        if not len(pick):
            record['walls'] = 0
            continue
        pick = pick[visible(cam, centres[pick], solid_at)]
        with Image.open(photo['path']) as opened:
            image = np.asarray(opened.convert('RGB'))
        height, width = image.shape[:2]
        bearing, elevation = angles(cam, centres[pick])
        rel = np.radians(bearing - photo['heading'] - delta)
        elevation = elevation + tilt[0] * np.cos(rel) + tilt[1] * np.sin(rel) + tilt[2]
        u, v = to_pixels(bearing, elevation, photo['heading'] + delta, photo['fov'], width, height)
        ok = ~np.isnan(u) & ~np.isnan(v)
        pick, u, v = pick[ok], u[ok].astype(int), v[ok].astype(int)
        patch = np.stack([image[np.clip(v + dv, 0, height - 1), np.clip(u + du, 0, width - 1)]
                          for dv in (-1, 0, 1) for du in (-1, 0, 1)], 1)
        colour = np.median(patch, axis=1)
        for k, label, rgb in zip(pick, cells['building'][pick], colour):
            entry = samples.setdefault(int(label), {'rgb': [], 'cells': set(), 'photos': set()})
            entry['rgb'].append(rgb)
            entry['cells'].add(int(k))
            entry['photos'].add(f"{photo['source']}:{photo['id']}")
        record['walls'] = int(len(pick))
    return samples, records
