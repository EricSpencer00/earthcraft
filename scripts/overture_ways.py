"""OSM-shaped way index for one atlas page, read from Overture Maps (keyless, global).

The LQ builder reads OpenStreetMap ways: tags plus WGS84 coordinates, in a frozen R-tree
(metric_way_index). Overture's buildings, transportation and base themes are themselves built
from OpenStreetMap (plus other open sources), are published as GeoParquet on a public S3 bucket,
and can be cropped to one page with bounded range reads. This module turns one page's crop
into the same SQLite layout and receipt that metric_way_index.build_index writes, so
MetricWayIndex and select_ways read it unchanged.

Tags:
  base (water, land_use, land)   the original OSM tags Overture keeps in source_tags; class
                                 and subtype fill in when a feature has none
  transportation segments        highway=<class> (rail: railway=<class>); bridge/tunnel flags
  buildings, building parts      building=<class or yes> / building:part=yes; height,
                                 min_height, building:levels and building:material when measured

A polygon becomes one closed way per exterior ring (holes are not kept); multi-geometries
become one way per part, with ids '<overture id>#<part>'.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

from pyproj import CRS, Transformer
from shapely import clip_by_rect, from_wkb

RELEASE = '2026-11-18.0'
BUCKET = 's3://overturemaps-us-west-2/release/'
LICENSE = ('ODbL-1.0 (OpenStreetMap contributors) and CDLA-Permissive-2.0 or per-source terms, '
           'as recorded per feature in Overture sources')
ATTRIBUTION_URL = 'https://docs.overturemaps.org/attribution/'
THEMES = ('base/type=water', 'base/type=land_use', 'base/type=land',
          'transportation/type=segment', 'buildings/type=building', 'buildings/type=building_part')
MAX_WAYS = 3_000_000
LAND_KEEP = {'forest': ('natural', 'wood'), 'wood': ('natural', 'wood'), 'grass': ('landuse', 'grass'),
             'grassland': ('natural', 'grassland'), 'meadow': ('landuse', 'meadow'), 'wetland': ('natural', 'wetland'),
             'marsh': ('natural', 'wetland'), 'swamp': ('natural', 'wetland'), 'bog': ('natural', 'wetland'),
             'sand': ('natural', 'sand'), 'beach': ('natural', 'beach'), 'scrub': ('natural', 'scrub'),
             'heath': ('natural', 'heath'), 'bare_rock': ('natural', 'bare_rock'), 'glacier': ('natural', 'glacier')}
COASTLINE_LAND = {'land', 'island', 'islet'}   # OSM coastline polygons: everything else is sea
LAND_TAG = 'earthcraft:land'
HOLE_TAG = 'earthcraft:hole'
LEISURE = {'park', 'garden', 'golf_course', 'pitch', 'playground', 'nature_reserve', 'dog_park'}


def connect(memory_mb=1024, threads=2):
    """DuckDB with httpfs, reading the public bucket anonymously.

    The extension comes from the duckdb-extension-httpfs wheel when one is installed (hosts that
    only reach the network through an HTTPS proxy cannot fetch extensions.duckdb.org over HTTP).
    Placeholder AWS keys in the environment would make DuckDB sign requests the public bucket
    then refuses, so this process drops them: nothing here needs AWS credentials.
    """
    import duckdb
    for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_PROFILE'):
        os.environ.pop(key, None)
    if not 256 <= memory_mb <= 8192 or not 1 <= threads <= 8:
        raise ValueError('Bounded Overture acquisition compute required')
    query = duckdb.connect()
    try:
        query.execute('LOAD httpfs')
    except duckdb.Error:
        packaged = None
        try:
            import duckdb_extension_httpfs
            packaged = next(Path(duckdb_extension_httpfs.__file__).parent.glob('extensions/*/httpfs.duckdb_extension'),
                            None)
        except ImportError:
            pass
        query.execute(f"INSTALL '{packaged}'" if packaged else 'INSTALL httpfs')
        query.execute('LOAD httpfs')
    query.execute(f"SET memory_limit='{int(memory_mb)}MB'; SET threads={int(threads)}; SET s3_region='us-west-2'")
    return query


def _flag(flags, name):
    return any(name in (entry.get('values') or []) for entry in flags or [])


def _number(value):
    return value is not None and isinstance(value, (int, float)) and math.isfinite(value)


# Roof and facade attributes of Overture buildings (columns verified on release 2026-11-18.0). They are
# off unless EARTHCRAFT_OVERTURE_ATTRIBUTES=1: turning them on changes finished pages' look, so the
# switch goes on together with the page model version bump that rebuilds those pages.
ATTRIBUTE_ENV = 'EARTHCRAFT_OVERTURE_ATTRIBUTES'
ATTRIBUTE_COLUMNS = 'roof_color, roof_material, roof_shape, roof_height, facade_color'
HEX_COLOUR = re.compile(r'^#?([0-9a-fA-F]{6})$')


def attributes_enabled():
    return os.environ.get(ATTRIBUTE_ENV) == '1'


def _attribute_tags(row):
    """OSM roof and facade tags from Overture attributes; a value that is not a known one is left out."""
    tags = {}
    for key, column in (('roof:colour', 'roof_color'), ('building:colour', 'facade_color')):
        match = HEX_COLOUR.match(str(row.get(column) or '').strip())
        if match:
            tags[key] = f'#{match.group(1).lower()}'
    for key, column in (('roof:material', 'roof_material'), ('roof:shape', 'roof_shape')):
        value = row.get(column)
        if value and str(value) != 'unknown':
            tags[key] = str(value)
    if _number(row.get('roof_height')) and row['roof_height'] > 0:
        tags['roof:height'] = f"{row['roof_height']:g}"
    return tags


def tags_for(theme, row):
    """OSM-style tags for one Overture feature (a dict of its selected columns), or None to skip it."""
    kind = theme.rsplit('=', 1)[1]
    if kind in ('water', 'land_use', 'land'):
        tags = {str(k): str(v) for k, v in (row.get('source_tags') or {}).items() if k and v is not None}
        cls, sub = row.get('class'), row.get('subtype')
        if kind == 'water' and not any(k in tags for k in ('natural', 'water', 'waterway')):
            if cls in ('river', 'stream', 'canal', 'drain', 'ditch'):
                tags['waterway'] = cls
            else:
                tags['natural'] = 'water'
                if cls:
                    tags['water'] = cls
        elif kind == 'land_use' and not any(k in tags for k in ('landuse', 'leisure', 'natural', 'amenity')):
            if cls in LEISURE:
                tags['leisure'] = cls
            elif cls:
                tags['landuse'] = cls
        elif kind == 'land' and (cls in COASTLINE_LAND or (sub == 'land' and cls is None)):
            return {LAND_TAG: cls or sub}  # the sea mask (atlas_water); never drawn
        elif kind == 'land' and not any(k in tags for k in ('natural', 'landuse')):
            key = LAND_KEEP.get(cls) or LAND_KEEP.get(sub)
            if key is None:
                return None
            tags[key[0]] = key[1]
        return tags or None
    if kind == 'segment':
        sub, cls = row.get('subtype'), row.get('class')
        if sub == 'road':
            tags = {'highway': cls if cls and cls != 'unknown' else 'road'}
            if _flag(row.get('road_flags'), 'is_bridge'):
                tags['bridge'] = 'yes'
            if _flag(row.get('road_flags'), 'is_tunnel'):
                tags['tunnel'] = 'yes'
            return tags
        if sub == 'rail':
            return {'railway': cls or 'rail'}
        return None  # water routes (ferries) are not drawn
    if row.get('is_underground'):
        return None
    tags = ({'building:part': 'yes'} if kind == 'building_part'
            else {'building': row.get('class') or 'yes'})
    if _number(row.get('height')) and row['height'] > 0:
        tags['height'] = f"{row['height']:g}"
    if _number(row.get('min_height')) and row['min_height'] > 0:
        tags['min_height'] = f"{row['min_height']:g}"
    if _number(row.get('num_floors')) and row['num_floors'] > 0:
        tags['building:levels'] = str(int(row['num_floors']))
    if row.get('facade_material'):
        tags['building:material'] = str(row['facade_material'])
    if kind == 'building' and attributes_enabled():
        tags.update(_attribute_tags(row))
    return tags


COLUMNS = {
    'water': 'id, geometry, class, subtype, source_tags',
    'land_use': 'id, geometry, class, subtype, source_tags',
    'land': 'id, geometry, class, subtype, source_tags',
    'segment': 'id, geometry, class, subtype, road_flags',
    'building': 'id, geometry, class, height, min_height, num_floors, facade_material, is_underground',
    'building_part': 'id, geometry, height, min_height, num_floors, facade_material, is_underground',
}


def columns_for(kind):
    """The SELECT list for one theme kind: attribute columns join the buildings only when switched on."""
    if kind == 'building' and attributes_enabled():
        return f'{COLUMNS[kind]}, {ATTRIBUTE_COLUMNS}'
    return COLUMNS[kind]


def holes(geometry):
    """(suffix, ring) for every interior ring (an island in a lake or river) of a polygon geometry."""
    kind = geometry.geom_type
    if kind == 'Polygon':
        for index, ring in enumerate(geometry.interiors):
            yield f'~hole{index}', list(ring.coords)
    elif kind in ('MultiPolygon', 'GeometryCollection'):
        for index, part in enumerate(geometry.geoms):
            for suffix, ring in holes(part):
                yield f'#{index}{suffix}', ring


def parts(geometry):
    """(suffix, [(lon, lat), ...], closed) for every drawable part of one geometry."""
    kind = geometry.geom_type
    if kind == 'Polygon':
        yield '', list(geometry.exterior.coords), True
    elif kind == 'LineString':
        yield '', list(geometry.coords), False
    elif kind in ('MultiPolygon', 'MultiLineString', 'GeometryCollection'):
        for index, part in enumerate(geometry.geoms):
            for suffix, coords, closed in parts(part):
                yield f'#{index}{suffix}', coords, closed


def build_index(window, destination, crs, *, release=RELEASE, query=None, max_bytes=4 * 2**30, reserve_bytes=0,
                log=print):
    """Crop every theme to window=(west, south, east, north) WGS84 and freeze it as a way index.

    Returns the receipt written beside the index, the same shape metric_way_index writes."""
    west, south, east, north = (float(v) for v in window)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError('Index window must be WGS84 west,south,east,north')
    destination = Path(destination)
    partial = destination.with_suffix('.sqlite.building')
    if destination.exists() or partial.exists():
        raise FileExistsError('Preserve existing way index or interrupted build')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destination.parent).free < reserve_bytes + max_bytes:
        raise ValueError('Way index storage reserve reached')
    crs = CRS.from_user_input(crs).to_wkt()
    project = Transformer.from_crs(4326, crs, always_xy=True)
    own = query is None
    query = query or connect()
    db = sqlite3.connect(partial)
    digest, counts, started, seq = hashlib.sha256(), {}, time.time(), 0
    try:
        db.execute('PRAGMA journal_mode=OFF')
        db.execute('PRAGMA max_page_count=' + str(max_bytes // 4096))
        db.execute('CREATE TABLE metadata (value TEXT NOT NULL)')
        db.execute('CREATE TABLE ways (seq INTEGER PRIMARY KEY,minx REAL,maxx REAL,miny REAL,maxy REAL,payload TEXT)')
        db.execute('CREATE VIRTUAL TABLE bounds USING rtree(seq,minx,maxx,miny,maxy)')
        for theme in THEMES:
            kind = theme.rsplit('=', 1)[1]
            columns = columns_for(kind)
            names = [c.strip() for c in columns.split(',')]
            query.execute(f'''SELECT {columns} FROM read_parquet(?, hive_partitioning=true)
                WHERE bbox.xmin<=? AND bbox.xmax>=? AND bbox.ymin<=? AND bbox.ymax>=? ORDER BY id''',
                          [f'{BUCKET}{release}/theme={theme}/*', east, west, north, south])
            kept = 0
            while rows := query.fetchmany(5000):
                for values in rows:
                    row = dict(zip(names, values))
                    digest.update(str(row['id']).encode())
                    digest.update(bytes(row['geometry']))
                    tags = tags_for(theme, row)
                    if tags is None:
                        continue
                    geometry = from_wkb(bytes(row['geometry']))
                    if theme.startswith('base/'):  # coastline and water polygons can span continents
                        geometry = clip_by_rect(geometry, west, south, east, north)
                    if geometry.is_empty:
                        continue
                    pieces = list(parts(geometry))
                    if kind == 'water':  # islands stay dry: keep each polygon's interior rings
                        pieces += [(suffix, ring, True) for suffix, ring in holes(geometry)]
                    for suffix, coords, closed in pieces:
                        if len(coords) < 2:
                            continue
                        coords = [(float(x), float(y)) for x, y, *_ in coords]
                        xs, ys = project.transform(*zip(*coords))
                        box = (min(xs), max(xs), min(ys), max(ys))
                        if not all(math.isfinite(v) for v in box):
                            raise ValueError('Non-finite Overture coordinate')
                        seq += 1
                        if seq > MAX_WAYS:
                            raise ValueError('Page way crop exceeds its feature budget')
                        way_tags = {HOLE_TAG: 'water'} if '~hole' in suffix else tags
                        payload = {'id': f'{row["id"]}{suffix}', 'tags': way_tags, 'coordinates': coords,
                                   'closed': closed}
                        db.execute('INSERT INTO ways VALUES (?,?,?,?,?,?)', (seq, *box, json.dumps(payload)))
                        db.execute('INSERT INTO bounds VALUES (?,?,?,?,?)', (seq, *box))
                        kept += 1
            counts[kind] = kept
            log(json.dumps({'event': 'overture_theme', 'theme': theme, 'ways': kept,
                            'seconds': round(time.time() - started, 1)}), flush=True)
        metadata = {'version': 1, 'source': f'overture:{release}', 'source_sha256': digest.hexdigest(),
                    'source_stat': {'release': release, 'themes': list(THEMES), 'window_wgs84': [west, south, east, north],
                                    'ways_by_theme': counts},
                    'crs': crs, 'ways': seq, 'inference_used': False, 'source_order_preserved': True,
                    'license': LICENSE, 'attribution_url': ATTRIBUTION_URL,
                    'tag_policy': 'base: original OSM source_tags; roads, rail and buildings mapped from Overture '
                                  'class and measured attributes; base polygons clipped to the window; '
                                  'coastline land kept as earthcraft:land and water-polygon islands as '
                                  'earthcraft:hole for atlas_water; other polygon holes dropped'}
        db.execute('INSERT INTO metadata VALUES (?)', (json.dumps(metadata),))
        db.commit()
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Invalid way index')
        if db.execute("SELECT rtreecheck('bounds')").fetchone()[0] != 'ok':
            raise ValueError('Invalid way spatial index')
    finally:
        db.close()
        if own:
            query.close()
    partial.rename(destination)
    with destination.open('rb') as stream:
        index_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    receipt = {'index_sha256': index_sha, 'metadata': metadata}
    destination.with_suffix('.json').write_text(json.dumps(receipt, indent=2))
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--window', nargs=4, type=float, required=True, metavar=('WEST', 'SOUTH', 'EAST', 'NORTH'))
    parser.add_argument('--crs', required=True, help='target metric CRS (WKT, EPSG code or PROJ string)')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--release', default=RELEASE)
    args = parser.parse_args()
    receipt = build_index(args.window, args.output, args.crs, release=args.release)
    print(json.dumps({'ways': receipt['metadata']['ways'], 'index_sha256': receipt['index_sha256']}))


if __name__ == '__main__':
    main()
