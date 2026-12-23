"""Frozen regional Overture footprint index; footprint provenance is not LiDAR.

The 2026-09-23.1 buildings release supplements incomplete OSM outlines. The
regional crop is acquired on a compute host, stored as a metre R-tree, then
queried locally for each scan tile. Height/roof geometry still requires a valid
paired measured DSM; the ML/OSM footprints never become measured points.
"""
import json
from pathlib import Path
import sqlite3

from shapely.geometry import box,shape,mapping
from shapely import from_wkb

from region_records import atomic,sha

RELEASE='2026-09-23.1'
SOURCE='s3://overturemaps-us-west-2/release/'+RELEASE+'/theme=buildings/type=building/*'


def crop(index,grid,destination):
    index=Path(index);destination=Path(destination)
    # Frozen file verified once when configuring each worker, not for every tile.
    db=sqlite3.connect('file:'+str(index.resolve())+'?mode=ro',uri=True)
    try:
        record=json.loads(db.execute("SELECT value FROM meta WHERE key='source'").fetchone()[0])
        if record['crs']!=grid['crs']:raise ValueError('Footprint index uses another world CRS')
        west,north,size=grid['west'],grid['north'],grid['size'];extent=box(west,north-size,west+size,north)
        rows=db.execute('''SELECT b.id,b.geometry,b.source FROM buildings b JOIN bounds r ON b.rowid=r.rowid
            WHERE r.minx<=? AND r.maxx>=? AND r.miny<=? AND r.maxy>=? ORDER BY b.id''',(west+size,west,north,north-size))
        features=[]
        for identifier,wkb,sources in rows:
            geometry=from_wkb(wkb)
            if geometry.intersects(extent):features.append({'type':'Feature','id':identifier,'properties':{'sources':json.loads(sources)},'geometry':mapping(geometry)})
        if len(features)>10000:raise ValueError('Footprint tile exceeds feature budget')
        result={'type':'FeatureCollection','features':features,'source':record,
            'grid':{key:grid[key] for key in ('crs','west','north','size')},'coordinate_reference':'Existing world metre CRS'}
        atomic(destination,json.dumps(result).encode());return {'count':len(features),'sha256':sha(destination),
            'release':record['release'],'source':record['source'],'license':record['license'],'geometry_measured':False}
    finally:db.close()


SCAN=('scan-footprints.geojson','scan_footprint_receipt')
LQ=('lq-footprints.geojson','lq_footprint_receipt')  # LQ: presentation heights where OSM has no building


def load_shapes(source,grid,kind=SCAN):
    name,key=kind;source=Path(source);path=source/name
    receipt=grid.get(key)
    if receipt is None:
        if path.exists():raise ValueError('Supplemental footprints require a source receipt')
        return []
    if sha(path)!=receipt['sha256']:raise ValueError('Frozen supplemental footprints changed')
    doc=json.loads(path.read_text())
    if doc['grid']!={key:grid[key] for key in ('crs','west','north','size')} or len(doc['features'])!=receipt['count']:
        raise ValueError('Supplemental footprints use another tile grid')
    return [(feature['id'],shape(feature['geometry'])) for feature in doc['features']]
