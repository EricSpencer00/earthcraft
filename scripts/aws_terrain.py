"""Anonymous AWS terrain tiles: bounded downloads, frozen cache, local metric output.

No AWS account, credentials, compute service, or Requester Pays bucket is used.
Pixel spacing and geographic accuracy are deliberately separate metadata.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import urllib.request
import numpy as np
from PIL import Image
import rasterio
from affine import Affine
from metric_chart import chart, geographic_centres
import regional_cache

ROOT=Path(__file__).resolve().parents[1]
BUCKET='https://elevation-tiles-prod.s3.amazonaws.com'
REGISTRY='https://registry.opendata.aws/terrain-tiles/'
ATTRIBUTION='https://github.com/tilezen/joerd/blob/master/docs/attribution.md'
FORMAT='https://github.com/tilezen/joerd/blob/master/docs/formats.md'
SOURCE_DOC='https://github.com/tilezen/joerd/blob/master/docs/data-sources.md'
MIN_PREPARATION_FREE_BYTES=22*1024**3


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def preparation_free_bytes():
    """Return free bytes on the code volume checked by terrain preparation."""
    return shutil.disk_usage(ROOT).free


def require_preparation_capacity():
    """The active disk guard's floor, else the original source-preparation reserve."""
    regional_cache.require_free(ROOT,MIN_PREPARATION_FREE_BYTES,'Preserve 20 GiB free reserve plus working allowance')
    return preparation_free_bytes()


def write_rasters(path, elevation, cover, **extra):
    """Publish the ZIP only after all arrays are written, flushed and readable."""
    path = Path(path)
    temporary = path.with_name(path.name + '.writing')
    with temporary.open('wb') as stream:
        np.savez_compressed(stream, elevation=elevation, cover=cover, **extra)
        stream.flush()
        os.fsync(stream.fileno())
    with np.load(temporary, allow_pickle=False) as rasters:
        if (rasters['elevation'].shape != elevation.shape or
                not np.isfinite(rasters['elevation']).all() or
                rasters['cover'].shape != cover.shape or
                any(rasters[name].shape != value.shape for name, value in extra.items())):
            raise ValueError('Incomplete terrain rasters')
    temporary.replace(path)


def tile_pixels(lon,lat,zoom=15):
    if not 0<=zoom<=15 or not isinstance(zoom,int):raise ValueError('Unsupported zoom')
    lon,lat=np.asarray(lon),np.asarray(lat)
    if not np.isfinite(lon).all() or not np.isfinite(lat).all() or (abs(lat)>=85.05112878).any():
        raise ValueError('Web Mercator terrain excludes poles; no silent clipping')
    count=256*2**zoom
    x=np.floor((lon+180)/360*count).astype(np.int64)%count
    y=np.floor((1-np.arcsinh(np.tan(np.deg2rad(lat)))/np.pi)/2*count).astype(np.int64)
    return x,y


def decode(rgb):
    rgb=np.asarray(rgb)
    if rgb.ndim!=3 or rgb.shape[-1]!=3 or rgb.dtype!=np.uint8:
        raise ValueError('Terrarium requires uint8 RGB, not rendered map colours')
    channels=rgb.astype(np.float64)
    return channels[:,:,0]*256+channels[:,:,1]+channels[:,:,2]/256-32768


def fetch_tile(cache,zoom,x,y):
    cache.mkdir(parents=True,exist_ok=True)
    path=cache/f'{zoom}-{x}-{y}.png';manifest=path.with_suffix('.json')
    url=f'{BUCKET}/terrarium/{zoom}/{x}/{y}.png'
    if path.exists() or manifest.exists():
        try:
            record=json.loads(manifest.read_text())
            if record['url']!=url or digest(path)!=record['sha256']:
                raise ValueError('Frozen AWS tile cache mismatch')
            regional_cache.touch(path)
            return path,record
        except (FileNotFoundError,json.JSONDecodeError):
            # Another worker evicted or is still writing this unit: fetch it again.
            if regional_cache.active() is None:raise
    # Public HTTPS only; urllib does not load AWS credentials or sign requests.
    with urllib.request.urlopen(url,timeout=30) as response:
        if response.status!=200:raise ValueError('Incomplete terrain tile')
        if int(response.headers.get('Content-Length',0))>4*1024**2:
            raise ValueError('Tile exceeds 4 MiB budget')
        raw=response.read(4*1024**2+1)
        if len(raw)>4*1024**2:raise ValueError('Tile exceeds 4 MiB budget')
        headers={k:v for k,v in response.headers.items() if k.lower() in
            ('etag','last-modified','x-imagery-sources','x-amz-meta-x-imagery-sources','x-amz-meta-imagery-sources')}
    with Image.open(io.BytesIO(raw)) as image:
        if image.size!=(256,256) or image.mode!='RGB':raise ValueError('Unexpected Terrarium tile')
        image.verify()
    regional_cache.admit(path,len(raw)+8192,what=path.name)
    staging=path.with_name(f'.{path.name}.{os.getpid()}.part');staging.write_bytes(raw);staging.replace(path)
    record={'url':url,'sha256':digest(path),'bytes':len(raw),'headers':headers,
        'retrieved_utc':datetime.now(timezone.utc).isoformat(),'requester_pays':False,
        'aws_credentials_used':False,'registry':REGISTRY,'attribution_url':ATTRIBUTION,
        'capture_date':None,'capture_date_note':'Not supplied in tile response; HTTP modification date is not capture date.'}
    staging=manifest.with_name(f'.{manifest.name}.{os.getpid()}.part')
    staging.write_text(json.dumps(record,indent=2));staging.replace(manifest)
    return path,record


SMOOTH_STEP_M=50  # corners further apart than this stay nearest: a cliff or a corrupt pixel, never blended


def tile_continuous(lon,lat,zoom=15):
    """Fractional pixel coordinates at pixel centres: integer values sit on a pixel's centre."""
    lon,lat=np.asarray(lon),np.asarray(lat)
    count=256*2**zoom
    return ((lon+180)/360*count-0.5,(1-np.arcsinh(np.tan(np.deg2rad(lat)))/np.pi)/2*count-0.5)


def bilinear(lons,lats,nearest,cache,assets,zoom=15,zooms=None):
    """Interpolate Terrarium between pixel centres so ~4 m source pixels stop showing as terraces.

    Interpolation is used only where the four corner pixels are valid and within SMOOTH_STEP_M of
    each other; everywhere else the nearest pixel stands, so a corrupt pixel never bleeds into its
    neighbours.

    `zooms`, when given, is the zoom each value was read at. A value filled from a coarser zoom is
    interpolated between that zoom's pixel centres: its zoom-15 corners hold no data, so reading them
    would leave every such cell nearest and reject the tile."""
    if zooms is None:
        return _bilinear_at(lons,lats,nearest,cache,assets,zoom)
    zooms=np.asarray(zooms);lons,lats,nearest=np.asarray(lons),np.asarray(lats),np.asarray(nearest,dtype=float)
    out=np.array(nearest,dtype=float);count=0
    for z in np.unique(zooms):
        chosen=zooms==z
        values,n=_bilinear_at(lons[chosen],lats[chosen],nearest[chosen],cache,assets,int(z))
        out[chosen]=values;count+=n
    return out,count


def _bilinear_at(lons,lats,nearest,cache,assets,zoom):
    fx,fy=tile_continuous(lons,lats,zoom)
    count=256*2**zoom
    x0,y0=np.floor(fx).astype(np.int64),np.floor(fy).astype(np.int64)
    wx,wy=fx-x0,fy-y0
    corners=[]
    for dy in (0,1):
        for dx in (0,1):
            cx,cy=(x0+dx)%count,np.clip(y0+dy,0,count-1)
            values=np.full(cx.shape,np.nan)
            for tx,ty in np.unique(np.column_stack(((cx//256).ravel(),(cy//256).ravel())),axis=0):
                path,record=fetch_tile(cache,zoom,int(tx),int(ty))
                with Image.open(path) as image:grid=decode(np.asarray(image))
                chosen=(cx//256==tx)&(cy//256==ty)
                values[chosen]=grid[cy[chosen]%256,cx[chosen]%256]
                if not any(a.get('url')==record['url'] for a in assets):assets.append({**record,'cache_path':str(path.resolve())})
            corners.append(values)
    c00,c10,c01,c11=corners
    stack=np.stack(corners)
    valid=np.isfinite(stack).all(0)&(stack>-11000).all(0)
    with np.errstate(invalid='ignore'):
        flat=(np.nanmax(stack,0)-np.nanmin(stack,0))<=SMOOTH_STEP_M
        smooth=(c00*(1-wx)*(1-wy)+c10*wx*(1-wy)+c01*(1-wx)*wy+c11*wx*wy)
    use=valid&flat&np.isfinite(nearest)
    return np.where(use,smooth,nearest),int(use.sum())


MIN_INTERPOLATED=0.5


def check_interpolated(meta,size):
    """Refuse an atlas tile whose terrain is still nearest-pixel terraces or mostly cliffs/corrupt pixels."""
    cells=meta.get('elevation_interpolated_cells')
    if cells is None or cells<MIN_INTERPOLATED*size*size:
        raise ValueError(f'Atlas terrain rejected: {cells} of {size*size} cells interpolated; '
                         f'need at least {MIN_INTERPOLATED:.0%} (nearest-pixel terraces are not 1 block = 1 m terrain)')


def prepare(lon,lat,size,destination,cache=None,chart_meta=None,fallback_zooms=()):
    destination=Path(destination);cache=Path(cache or ROOT/'runs/aws-terrain-cache')
    if destination.exists():raise FileExistsError(destination)
    require_preparation_capacity()
    meta=chart_meta or chart(lon,lat,size);lons,lats=geographic_centres(meta)
    px,py=tile_pixels(lons,lats)
    pairs=np.unique(np.column_stack((px.ravel()//256,py.ravel()//256)),axis=0)
    if len(pairs)>32:raise ValueError('At most 32 AWS tiles per bounded run')
    elevation=np.full((size,size),np.nan);assets=[]
    for x,y in pairs:
        path,record=fetch_tile(cache,15,int(x),int(y))
        with Image.open(path) as image:tile=decode(np.asarray(image))
        mask=(px//256==x)&(py//256==y)
        elevation[mask]=tile[py[mask]%256,px[mask]%256]
        assets.append({**record,'cache_path':str(path.resolve())})
    # Optional (atlas): a zoom-15 pixel with no data takes the same place's pixel at a coarser zoom,
    # which is also an observation. Without fallback zooms (Chicago) missing data still fails.
    filled=0;source_zoom=np.full((size,size),15)  # the zoom each cell's elevation was read at
    for zoom in fallback_zooms:
        missing=~np.isfinite(elevation)|(elevation<=-32768)
        if not missing.any():break
        zx,zy=tile_pixels(lons[missing],lats[missing],zoom)
        values=np.full(zx.shape,np.nan)
        for x,y in np.unique(np.column_stack((zx//256,zy//256)),axis=0):
            path,record=fetch_tile(cache,zoom,int(x),int(y))
            with Image.open(path) as image:grid=decode(np.asarray(image))
            chosen=(zx//256==x)&(zy//256==y)
            values[chosen]=grid[zy[chosen]%256,zx[chosen]%256]
            assets.append({**record,'cache_path':str(path.resolve())})
        good=np.isfinite(values)&(values>-32768)
        patch=elevation[missing];patch[good]=values[good];elevation[missing]=patch;filled+=int(good.sum())
        zoned=source_zoom[missing];zoned[good]=zoom;source_zoom[missing]=zoned
    if not np.isfinite(elevation).all() or (elevation<=-32768).any():
        raise ValueError('Missing terrain observations; refusing invented fill')
    smoothed=0
    if fallback_zooms:  # atlas pages: interpolate instead of nearest; Chicago keeps nearest
        elevation,smoothed=bilinear(lons,lats,elevation,cache,assets,zooms=source_zoom)
    destination.mkdir(parents=True)
    raster=destination/'elevation.tif'
    with rasterio.open(raster,'w',driver='GTiff',width=size,height=size,count=1,dtype='float32',
                       crs=meta['crs'],transform=Affine(1,0,meta['west'],0,-1,meta['north'])) as target:
        target.write(elevation.astype(np.float32),1)
    write_rasters(destination/'rasters.npz',elevation.astype(np.float32),np.zeros((size,size),np.uint8))
    # Explicitly empty acquired layers, not a claim that no buildings exist.
    (destination/'osm-ways.json').write_text('[]')
    (destination/'cook-buildings-2022.json').write_text('{"features":[]}')
    meta.update(elevation_raster='elevation.tif',elevation_sha256=digest(raster),
        rasters_sha256=digest(destination/'rasters.npz'),
        elevation_range_m=[float(elevation.min()),float(elevation.max())],
        elevation_source='Mapzen Terrain Tiles on AWS',elevation_assets=assets,
        **({'elevation_coarser_zoom_cells':filled,'elevation_fallback_zooms':list(fallback_zooms),
            'elevation_interpolated_cells':smoothed} if fallback_zooms else {}),
        elevation_resolution='Zoom-15 tile sampling; upstream varies; output sampling does not establish accuracy',
        elevation_vertical_datum='Mixed upstream sources; per-tile vertical datum unverified',
        elevation_source_pixel_spacing_m_approx=float(np.cos(np.deg2rad(lat))*2*np.pi*6378137/(256*2**15)),
        elevation_source_native_resolution_m=None,
        resampling=('Bilinear between source pixel centres where the four corners agree within %d m, else nearest; no height compression'%SMOOTH_STEP_M if fallback_zooms else 'Nearest source pixel at each metre-cell geographic centre; no smoothing or height compression'),
        cover_source='Not acquired; neutral stone presentation',cover_native_resolution_m=None,
        cover_classes={'0':size*size},buildings_available=False,inference_used=False,
        attribution_url=ATTRIBUTION,source_documentation=SOURCE_DOC,format_documentation=FORMAT,
        source_accuracy_verified=False,
        missing_layers=['building observations','ground cover','facade imagery','water-surface semantics'],
        purpose='Terrain-only source proof, not a populated or complete geographic reconstruction')
    if fallback_zooms:check_interpolated(meta,size)
    (destination/'sources.json').write_text(json.dumps(meta,indent=2))
    print(json.dumps({'source':str(destination),'tiles':len(assets),'cached_asset_bytes':sum(a['bytes'] for a in assets),
        'elevation_range_m':meta['elevation_range_m'],'sample_spacing_m_approx':meta['elevation_source_pixel_spacing_m_approx'],
        'accuracy_verified':False},indent=2))
    return destination


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lon',type=float,required=True);parser.add_argument('--lat',type=float,required=True)
    parser.add_argument('--size',type=int,default=512);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();prepare(args.lon,args.lat,args.size,args.output)
