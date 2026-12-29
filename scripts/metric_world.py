"""Populate a fresh Java world from frozen metric sources, without in-game building commands.

Uses nbtlib and the same Anvil sector layout as inspect_world, plus an existing
Arnis level/chunk metadata template. Only block states derived here are retained.
"""
import argparse
import copy
import io
import json
import math
import os
from pathlib import Path
import shutil
import zlib

import nbtlib as n
import numpy as np
from pyproj import Transformer
from rasterio.features import rasterize
from affine import Affine
from shapely.geometry import Polygon, LineString
from shapely import make_valid
from shapely.ops import transform as transform_geometry

from chunk_cells import ChunkCells
from inspect_world import chunks
from osm_json_to_kml import metres,building_tag
from material_router import APPEARANCE_BLOCKS, route
from geographic_quality import vertical_layout
from point_geometry import load_tower_points
from batch_point_geometry import load_batch_points
from world_templates import chunk_template, height_template
from point_ground_materials import load as load_ground_materials
from metric_frame import tile_layout
from world_border import bounds_for_tiles, update_world_border
from geometry_layers import TOPOLOGY_SUPPORT_DEPTH, geometry_layer_masks, support_floor
import regional_cache
import atlas_canopy
import atlas_colour
import roof_shapes

ROOT = Path(__file__).resolve().parents[1]
PALETTE = ['air', 'bedrock', 'stone', 'dirt', 'grass_block', 'sand', 'water',
           'snow_block', 'gray_concrete', 'stone_bricks', 'bricks', 'sandstone', 'clay']
PALETTE += [block for block in APPEARANCE_BLOCKS if block not in PALETTE]
PALETTE += ['moss_block', 'podzol', 'rooted_dirt']  # land cover; appended so earlier indices keep their blocks
PALETTE += list(atlas_canopy.BLOCKS)  # canopy trees; a key may carry block state properties: name[k=v,...]
BLOCK = {name: i for i, name in enumerate(PALETTE)}
LEAF_CODES = [BLOCK[key] for key in atlas_canopy.LEAVES]
OUTPUT_FREE_SPACE_RESERVE = 20 * 1024**3
# A browser build (browser_build.py) sets this to watch the tile take shape: observe(stage, **values) with the
# ground, the roads, the buildings, the trees, then the chunks written. Nothing it receives changes the world.
observe = None


def _observe(stage, **values):
    if observe is not None:
        observe(stage, **values)
# Sloped roofs from roof:shape (issue #158, step 1). On by default since TERRAIN_VERSION moved to filled-v2,
# which rebuilds the finished pages whose buildings carry a sloped roof:shape.
DEFAULT_ROOF_HEIGHT_M = 3.0  # a sloped roof:shape without roof:height: about one storey


# Wall material by building class (issue #158 step 1): every footprint without building:material was
# stone_bricks, the grey box. On by default since TERRAIN_VERSION moved to filled-v3.
CLASS_WALLS = {
    **dict.fromkeys(('house', 'detached', 'semidetached_house', 'terrace', 'residential', 'apartments',
                     'bungalow', 'dormitory', 'farm', 'cabin'), 'bricks'),
    **dict.fromkeys(('commercial', 'office', 'retail', 'hotel', 'supermarket', 'kiosk'), 'white_concrete'),
    **dict.fromkeys(('civic', 'government', 'public', 'school', 'university', 'college', 'kindergarten',
                     'hospital', 'church', 'cathedral', 'chapel', 'mosque', 'temple', 'synagogue',
                     'religious', 'museum'), 'sandstone'),
    **dict.fromkeys(('industrial', 'warehouse', 'factory', 'manufacture', 'hangar', 'garage', 'garages',
                     'shed', 'service', 'parking', 'transportation', 'train_station', 'storage_tank'),
                    'light_gray_concrete'),
}


# Wall colour from the building's own observed colour (issue #158). A building with no mapped building:material
# takes a block from its Sentinel-2 roof colour, darkened so the wall reads as a wall and not as a flat roof-coloured
# box. Wall colour was settled on the 2026-12-25 detail pass; wall shade on 2026-12-26 (tiles 24_12 and 28_20 change
# with shade on, the other six are byte-identical), so both are on by default with no switch.
def wall_block(default_block, roof_block, mapped, shaded_block=None):
    """The wall block id: the default block when a material is mapped or no roof colour was observed, else the
    darker shaded block when one is given, else the observed roof block."""
    if roof_block is None or mapped:
        return default_block
    if shaded_block is not None:
        return shaded_block
    return roof_block


def wall_material(tags):
    """The wall block name for one building: its mapped building:material, else the block for its building
    class (a class not listed keeps stone_bricks)."""
    default = CLASS_WALLS.get(tags.get('building'), 'stone_bricks')
    if 'building:material' in tags:
        default = 'stone_bricks'
    material = tags.get('building:material', default)
    material = {'brick':'bricks','concrete':'gray_concrete'}.get(material,material)
    return material if material in BLOCK else 'stone_bricks'


def shaped_roof(mask, tags, bottom, min_height, height, low, high):
    """Per-cell roof top y and shell floor y of a sloped roof, or None for a flat one.

    `height` is the total height (OSM: roof included), so the eave sits roof:height below it and
    the roof rises from the eave by roof_shapes.roof_tops. Outside the mask both grids hold `low`."""
    shape = tags.get('roof:shape')
    if shape not in roof_shapes.SHAPES or shape == 'flat':
        return None
    roof_height = metres(tags.get('roof:height', '')) if 'roof:height' in tags else DEFAULT_ROOF_HEIGHT_M
    if roof_height is None or roof_height <= 0:
        return None
    roof_height = min(roof_height, height - min_height)
    eave = bottom + height - roof_height
    tops = np.nan_to_num(roof_shapes.roof_tops(mask, shape, roof_height), nan=0.0)
    roof_y = np.clip(np.ceil(eave + tops).astype(np.int64) - 1, low, high).astype(np.int32)
    roof_y[~mask] = low
    eave_y = min(high, max(low, math.ceil(eave) - 1))
    floor = roof_shell_floor(roof_y, mask, np.full(mask.shape, eave_y - 1, np.int32)).astype(np.int32)
    floor[~mask] = low
    return roof_y, floor


def building_top(building):
    """Top y of a building per cell of its mask (a grid), or its flat roof y (an int)."""
    return building['roof_y'] if 'roof_y' in building else building['high']


def building_top_grid(building):
    """Top y per cell of the building's full grid: a sloped roof's own top where it has one, else the flat high."""
    return np.broadcast_to(building_top(building), building['mask'].shape)


NO_SHAPED_ROOF = np.iinfo(np.int32).min  # marks a column with no sloped roof (a y can be negative)


def shaped_roof_tops(local_buildings, zs, xs):
    """Roof top y per column of one chunk where a building has a sloped roof, else NO_SHAPED_ROOF."""
    tops = np.full((16, 16), NO_SHAPED_ROOF, np.int64)
    for building in local_buildings:
        if 'roof_y' in building:
            mask = building['mask'][zs,xs]
            tops[mask] = building['roof_y'][zs,xs][mask]
    return tops


def roof_cap(selected, yy, shaped_tops, flat_top):
    """Cells that take a roof appearance: each column's sloped roof top, or the flat roof top (an int)."""
    top = np.where(shaped_tops != NO_SHAPED_ROOF, shaped_tops, flat_top)
    return selected & (yy == top[None])


def paint_building(volume, ground, bottom, building, wall, cap, roof=None):
    """Clip estimated geometry to this slab and keep it above local terrain.

    `roof`, when given, is (top y, shell floor y) per cell of this slab for a sloped roof:
    walls rise to the roof line and the roof is a shell from its floor to its top."""
    low = max(bottom, building['low'])
    high = min(bottom + volume.shape[0] - 1, building['high'])
    if high < low:
        return
    levels = np.arange(low, high + 1)[:, None, None]
    selected = wall[None, :, :] & (levels > ground)
    slab = volume[low - bottom:high - bottom + 1]
    if roof is not None:
        top, floor = roof
        slab[selected & (levels <= top)] = building['block']
        shell = cap[None, :, :] & (levels > ground) & (levels >= floor) & (levels <= top)
        slab[shell] = building.get('roof_block', building['block'])
        return
    slab[selected] = building['block']
    roof = building['high']
    if bottom <= roof < bottom + volume.shape[0]:
        volume[roof - bottom, cap & (roof > ground)] = building.get('roof_block', building['block'])


def output_volume(destination):
    """Nearest existing ancestor whose free space backs a new destination."""
    volume = Path(destination).parent
    while not volume.exists() and volume != volume.parent:
        volume = volume.parent
    return volume


def check_output_capacity(destination, reserve=OUTPUT_FREE_SPACE_RESERVE):
    volume = output_volume(destination)
    regional_cache.require_free(volume, reserve, f'Preserve 20 GiB free-space reserve on output volume {volume}')
    return volume


def packed(values, bits):
    per_long = 64 // bits
    values = np.asarray(values, dtype=np.uint64).ravel()
    padded = np.zeros(math.ceil(len(values) / per_long) * per_long, dtype=np.uint64)
    padded[:len(values)] = values
    matrix = padded.reshape(-1, per_long)
    words = np.bitwise_or.reduce(matrix << (np.arange(per_long, dtype=np.uint64) * bits), axis=1)
    return n.LongArray(words.view(np.int64))


def block_state(key):
    """A palette key ('oak_log[axis=x]') as a section palette entry: Name, and Properties when it has them."""
    name, _, props = key.partition('[')
    entry = {'Name': n.String('minecraft:' + name)}
    if props:
        entry['Properties'] = n.Compound({k: n.String(v) for k, v in (p.split('=') for p in props.rstrip(']').split(','))})
    return n.Compound(entry)


def canopy_trees(source, meta, ground, surface, footprint_union, flooded):
    """Blocks of the page canopy trees reaching this tile (atlas_canopy), as tile-local arrays, and a receipt."""
    from scipy.ndimage import binary_dilation
    path = source/'canopy-trees.npz'
    with np.load(path) as data:
        trees = {key: data[key] for key in data.files}
    size = meta['size']
    trunk_ok = ~(binary_dilation(footprint_union, iterations=1) | flooded | (surface == BLOCK['water'])
                 | (surface == BLOCK['gray_concrete']))
    crown_ok = ~footprint_union
    xs, ys, zs, blocks, planted, rejected = atlas_canopy.voxels(trees, ground, trunk_ok, crown_ok, size)
    codes = np.array([BLOCK[key] for key in atlas_canopy.BLOCKS], np.uint8)[blocks]
    receipt = {'source': meta['canopy']['source'], 'version': meta['canopy']['version'],
               'trees_in_reach': int(len(trees['col'])), 'trees_planted': planted,
               'trees_without_trunk_cell': rejected, 'blocks': int(len(xs)),
               'observed': 'position, height and crown radius (canopy height map maxima and crowns)',
               'estimated': 'trunk, branches, crown profile and underside, leaf block from crown shape'}
    return np.stack([xs, ys, zs]).T.astype(np.int64) if len(xs) else np.zeros((0, 3), np.int64), codes, receipt


def palette_indices(values):
    """Stable small-integer unique/inverse without an argsort per section."""
    flat = np.asarray(values, dtype=np.uint8).ravel()
    ids = np.flatnonzero(np.bincount(flat, minlength=len(PALETTE)))
    lookup = np.full(len(PALETTE), -1, dtype=np.int16)
    lookup[ids] = np.arange(len(ids), dtype=np.int16)
    return ids, lookup[flat].reshape(np.asarray(values).shape)


def region_write(path, records):
    if path.exists():
        raise FileExistsError(path)
    header = bytearray(8192)
    body = bytearray()
    for cx, cz, tag in records:
        stream = io.BytesIO()
        tag.write(stream)
        raw = zlib.compress(stream.getvalue())
        sector = (len(raw)+1).to_bytes(4, 'big') + b'\x02' + raw
        sector += b'\0' * (-len(sector) % 4096)
        count = len(sector)//4096
        if count > 255:
            raise ValueError('Oversized chunk')
        slot = (cx % 32) + (cz % 32)*32
        header[slot*4:slot*4+3] = (2+len(body)//4096).to_bytes(3,'big')
        header[slot*4+3] = count
        body.extend(sector)
    path.write_bytes(header+body)


def roof_shell_floor(tops, mask, ground):
    """Lowest exposed side cell of a sampled heightfield; interiors remain empty."""
    heights = np.where(mask, tops, ground)
    padded = np.pad(heights, 1, mode='edge')
    neighbors = np.minimum.reduce([padded[:-2,1:-1], padded[2:,1:-1],
                                   padded[1:-1,:-2], padded[1:-1,2:]])
    return np.maximum(ground + 1, np.minimum(tops, neighbors + 1))


def select_spawn_cell(ground, footprint_union, surface, water_code, buildings=(), point_cells=None):
    """Choose a deterministic, non-mutating tile preview spawn.

    Fully occupied industrial/airport tiles may have no exterior raster cell.
    In that case use the lowest measured surface top instead of failing the
    geometry job; assembled and live worlds retain their own global spawn.
    """
    size = len(ground)
    free = np.argwhere(~footprint_union & (surface != water_code))
    target_cells = np.argwhere(footprint_union)
    target = target_cells.mean(axis=0) if len(target_cells) else np.array([size/2,size/2])
    viewing = free[(free[:,0]>=3)&(free[:,0]<size-3)&(free[:,1]>=3)&(free[:,1]<size-3)]
    if point_cells is not None and len(point_cells):
        occupied = np.zeros_like(footprint_union)
        occupied[point_cells[:,2],point_cells[:,0]] = True
        viewing = viewing[~occupied[viewing[:,0],viewing[:,1]]]
    candidates = viewing if len(viewing) else free
    distance = min(20.0,size/3)
    if len(candidates):
        z,x = min(candidates, key=lambda p:(abs(float(np.linalg.norm(p-target))-distance),int(p[0]),int(p[1])))
        return int(z),int(x),int(ground[z,x]),target_cells

    surface_top = np.asarray(ground,dtype=np.int32).copy()
    for building in buildings:
        mask = building['mask']
        top = building_top(building)
        surface_top[mask] = np.maximum(surface_top[mask], top[mask] if 'roof_y' in building else int(top))
    if point_cells is not None and len(point_cells):
        np.maximum.at(surface_top,(point_cells[:,2],point_cells[:,0]),point_cells[:,1])
    # County footprints can legitimately cover every dry metre of a lake-edge
    # chart even when none has a usable building height.  Those mapped
    # non-water cells are still the only safe preview support available; do
    # not fall through to a water spawn merely because they are footprints.
    dry = np.argwhere(surface != water_code)
    if len(dry):
        z,x = min(dry, key=lambda p:(abs(float(np.linalg.norm(p-target))-distance),int(p[0]),int(p[1])))
        return int(z),int(x),int(surface_top[z,x]),target_cells
    lowest = np.argwhere(surface_top == surface_top.min())
    z,x = min(lowest, key=lambda p:(abs(float(np.linalg.norm(p-target))-distance),int(p[0]),int(p[1])))
    return int(z),int(x),int(surface_top[z,x]),target_cells


def water_polygon(tags):
    """Return whether a closed mapped feature is a water surface.

    OSM represents broad water bodies both as ``natural=water``/``water=*``
    polygons and as ``waterway=riverbank`` polygons.  Keep the admission
    rule explicit: a centreline without a measured width is not silently
    widened into a river.
    """
    natural = tags.get('natural')
    water = tags.get('water')
    waterway = tags.get('waterway')
    return (natural in ('water', 'wetland') or
            water in ('yes','pond','lake','reservoir','river','canal','basin',
                      'harbour','lagoon','wastewater','stormwater','aquaculture') or
            waterway in ('riverbank','canal','basin','dock','harbour','boatyard',
                         'lock','lock_gate'))


def waterway_width(tags):
    """Return an explicitly mapped waterway width in metres, if present."""
    if tags.get('waterway') not in ('river','stream','canal','drain','ditch'):
        return None
    return metres(tags.get('width',''))


def supplemental_buildings(shapes, meta, buildings, elevation, offset):
    """LQ shells for footprints OSM lacks: [(id, metric geometry)] -> building dicts.

    A footprint mostly covered by a mapped building is that building and is dropped;
    otherwise it keeps only the cells no mapped building owns. Height is the presentation
    height of an untagged OSM building (3 m under 40 m², else 6 m), never a measurement.
    """
    size=meta['size'];owned=np.zeros((size,size),bool);result=[]
    for b in buildings:owned|=b['mask']
    def local(x,y,z=None):return np.asarray(x)-meta['west'],meta['north']-np.asarray(y)
    for identifier,geometry in shapes:
        geom=make_valid(transform_geometry(local,geometry))
        mask=rasterize([(geom,1)],out_shape=(size,size),transform=Affine.identity()).astype(bool)
        if not mask.any() or (mask&owned).sum()*3>mask.sum():continue
        mask&=~owned;owned|=mask
        height=3 if geom.area<40 else 6
        bottom=float(np.median(elevation[mask]))+offset
        inner=geom.buffer(-1)
        interior=rasterize([(inner,1)],out_shape=(size,size),transform=Affine.identity()).astype(bool) if not inner.is_empty else np.zeros_like(mask)
        result.append({'id':identifier,'mask':mask,'wall':mask&~interior,'low':math.floor(bottom),
            'high':math.ceil(bottom+height)-1,'block':BLOCK['stone_bricks'],'height':height,
            'ground_assumption':'median sampled terrain over footprint; presentation height'})
    return result


def trees_from(trees, bottom):
    """A chunk's tree cells (x, y, z, block) at or above its lowest block, or None.

    A crown reaching over a cliff has leaves below the next chunk's lowest block, inside the hill. As volume indexes
    they are negative and would land at the top of the chunk."""
    if trees is None:
        return None
    trees = trees[trees[:, 1] >= bottom]
    return trees if len(trees) else None


def build(source, destination, surface_source=None, point_source=None, world_frame=None, canopy=True):
    source = Path(source)
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    check_output_capacity(destination)
    meta = json.loads((source/'sources.json').read_text())
    data = np.load(source/'rasters.npz')
    elevation, cover = data['elevation'], data['cover']
    # Atlas tiles carry a water surface (atlas_water): sea and lake columns from bed to surface.
    water_surface = data['water_surface'] if 'water_surface' in data.files else None
    size = meta['size']
    if elevation.shape != (size,size) or cover.shape != (size,size):
        raise ValueError('Raster extent mismatch')
    # One constant vertical translation, preserving all relative elevations.
    world_offset=[0,0]
    if world_frame is None:
        offset, ground, _ = vertical_layout(elevation)
    else:
        offset,ground,_,world_offset=tile_layout(meta,elevation,world_frame)
    presentation = meta.get('building_source_kind') == 'osm-presentation'
    surface = np.full((size,size), BLOCK['grass_block'] if presentation else BLOCK['stone'], np.uint8)
    # ESA WorldCover classes. Ground blocks only: tree cover reads as dark forest floor, no trees are invented.
    # Built-up (50) spans yards as well as paving at 10 m, so it keeps the grass fallback; roads stay distinct.
    for code, material in {10:'moss_block',20:'podzol',30:'grass_block',40:'rooted_dirt',
            50:'grass_block',60:'sand',70:'snow_block',80:'water',90:'clay',95:'moss_block',100:'grass_block'}.items():
        surface[cover==code] = BLOCK[material]
    # Sentinel-2 colour (atlas pages, LQ worlds only): built-up cover that does not read green is paved.
    colour = colour_receipt = None
    if presentation and surface_source is None and point_source is None and (source/atlas_colour.NAME).exists():
        colour = atlas_colour.load(source)
        paved = (cover == atlas_colour.BUILT_UP) & colour[1] & ~atlas_colour.green(colour[0])
        surface[paved] = BLOCK[atlas_colour.PAVED_BLOCK]
        colour_receipt = {'source': meta['colour']['source'], 'version': meta['colour']['version'],
                          'license': meta['colour']['license'], 'scenes': meta['colour']['scenes'],
                          'observed_cells': int(colour[1].sum()), 'paved_ground_cells': int(paved.sum()),
                          'observed': 'median Sentinel-2 L2A reflectance of clear scenes, 10 m',
                          'estimated': 'the concrete block nearest a colour; walls and roof material'}
    transformer = Transformer.from_crs(4326, meta['crs'], always_xy=True)
    buildings, skipped = [], []
    ways = json.loads((source/'osm-ways.json').read_text())
    polygons = []
    road_kinds, road_cells = [], np.zeros((size,size), np.int32)  # which road (1-based) laid each cell, for observe
    for way in ways:
        tags = way['tags']
        x, y = transformer.transform(*zip(*way['coordinates']))
        coords = list(zip(np.asarray(x)-meta['west'], meta['north']-np.asarray(y)))
        if way['closed'] and len(coords)>=4:
            geom = make_valid(Polygon(coords))
            if geom.is_empty:
                continue
            polygons.append((way, geom))
            material = None
            if tags.get('landuse') in ('grass','meadow') or tags.get('leisure') in ('garden','park') or tags.get('natural') in ('grassland','wood'):
                material = 'grass_block'
            if water_polygon(tags):
                material = 'water'
            if material:
                mask = rasterize([(geom,1)], out_shape=(size,size), transform=Affine.identity()).astype(bool)
                surface[mask] = BLOCK[material]
        elif waterway_width(tags) and len(coords)>1:
            # Linear rivers and streams are admitted only when OSM supplies a
            # physical width.  Broad rivers normally arrive as riverbank
            # polygons or multipolygon relations handled above.
            water = LineString(coords).buffer(waterway_width(tags)/2, cap_style='flat')
            mask = rasterize([(water,1)], out_shape=(size,size), transform=Affine.identity()).astype(bool)
            surface[mask] = BLOCK['water']
        # Only mapped widths: a centreline alone supplies no measured pavement width.
        elif 'highway' in tags and tags.get('bridge') in (None,'no','false','0') and tags.get('tunnel') in (None,'no','false','0'):
            width = metres(tags.get('width',''))
            if width and len(coords)>1:
                road = LineString(coords).buffer(width/2, cap_style='flat')
                mask = rasterize([(road,1)], out_shape=(size,size), transform=Affine.identity()).astype(bool)
                surface[mask] = BLOCK['gray_concrete']
                if mask.any():
                    road_kinds.append(tags['highway'])
                    road_cells[mask] = len(road_kinds)
    parts = [geom for way,geom in polygons if building_tag({'building:part':way['tags'].get('building:part')})]
    footprint_union = np.zeros((size,size),bool)
    for way,geom in polygons:
        tags = way['tags']
        if not building_tag(tags):
            continue
        mask = rasterize([(geom,1)], out_shape=(size,size), transform=Affine.identity()).astype(bool)
        footprint_union |= mask
        reason = None
        height = metres(tags.get('height',''))
        min_height = metres(tags.get('min_height','')) if 'min_height' in tags else 0
        if height is None or height<=0:
            reason = 'no explicit height in metres'
        elif min_height is None or min_height>=height:
            reason = 'invalid explicit min_height; no substituted vertical extent'
        elif 'building:part' not in tags and any(geom.covers(p.representative_point()) for p in parts):
            reason = 'parent contains mapped parts; parent total height is not base height'
        if reason:
            skipped.append({'osm_way':way['id'],'reason':reason})
            continue
        if not mask.any():
            continue
        bottom = float(np.median(elevation[mask])) + offset
        low, high = math.floor(bottom+min_height), math.ceil(bottom+height)-1
        interior = rasterize([(geom.buffer(-1),1)], out_shape=(size,size), transform=Affine.identity()).astype(bool) if not geom.buffer(-1).is_empty else np.zeros_like(mask)
        wall = mask & ~interior
        material = wall_material(tags)
        buildings.append({'id':way['id'],'mask':mask,'wall':wall,'low':low,'high':high,'block':BLOCK[material],
                          'mapped':'building:material' in tags,
                          'height':height,'ground_assumption':'median sampled terrain over footprint'})
        # Sloped roofs only on plain extruded shells; scanned surfaces and points keep their own tops.
        if surface_source is None and point_source is None:
            shaped = shaped_roof(mask, tags, bottom, min_height, height, low, high)
            if shaped is not None:
                buildings[-1].update(roof_y=shaped[0], roof_floor=shaped[1], roof_shape=tags['roof:shape'])
    # The county's measured footprint/height source replaces the incomplete OSM
    # extrusion layer, rather than overlaying incompatible building volumes.
    county=json.loads((source/'cook-buildings-2022.json').read_text())
    county_buildings=[]; county_ground_errors=[]; county_skipped=[]
    for feature in county['features']:
        attrs=feature['attributes']; geom=None
        for ring in feature['geometry']['rings']:
            polygon=make_valid(Polygon(ring))
            geom=polygon if geom is None else geom.symmetric_difference(polygon)
        def project(lon,lat,z=None):
            x,y=transformer.transform(lon,lat)
            return np.asarray(x)-meta['west'],meta['north']-np.asarray(y)
        geom=transform_geometry(project,geom)
        mask=rasterize([(geom,1)],out_shape=(size,size),transform=Affine.identity()).astype(bool)
        if not mask.any():continue
        footprint_union |= mask
        if not attrs.get('Height') or attrs['Height']<=0:
            county_skipped.append(attrs['OBJECTID']);continue
        # Native county layer is NAD83(2011) Illinois East US-survey-feet.
        # Validate vertical attribute units independently against USGS terrain.
        feet_to_m=1200/3937
        ground_m=attrs['Ground_Z']*feet_to_m
        topology_ground_m=float(np.median(elevation[mask]))
        error=ground_m-topology_ground_m
        county_ground_errors.append(error)
        height=attrs['Height']*feet_to_m
        if abs((attrs['Max_Point']-attrs['Ground_Z'])-attrs['Height'])>.05:
            raise ValueError('County height is inconsistent with its elevations')
        # Topology and structures are independent layers. County Ground_Z and
        # USGS terrain use separately documented vertical products and can
        # disagree locally; anchor the shell to the shared topology while
        # retaining the county's directly measured building height.
        low=math.floor(topology_ground_m+offset);high=math.ceil(topology_ground_m+offset+height)-1
        inner=geom.buffer(-1)
        inside=rasterize([(inner,1)],out_shape=(size,size),transform=Affine.identity()).astype(bool) if not inner.is_empty else np.zeros_like(mask)
        county_buildings.append({'id':attrs['OBJECTID'],'mask':mask,'wall':mask & ~inside,
            'low':low,'high':high,'block':BLOCK['stone_bricks'],'height':height,
            'county_ground_m':ground_m,'topology_ground_m':topology_ground_m})
        # Measured building footprint takes precedence over a coarse water class.
        surface[mask & (surface==BLOCK['water'])]=BLOCK['gray_concrete']
    osm_geometry = meta.get('building_source_kind') in ('osm-explicit', 'osm-presentation')
    if not osm_geometry:buildings=county_buildings
    supplemental=[]
    if presentation and meta.get('lq_footprint_receipt') and surface_source is None and point_source is None:
        from regional_footprints import LQ, load_shapes
        supplemental=supplemental_buildings(load_shapes(source,meta,LQ),meta,buildings,elevation,offset)
        buildings.extend(supplemental)
        for b in supplemental:footprint_union|=b['mask']
    if meta.get('scan_footprint_receipt'):
        if surface_source is None:raise ValueError('Supplemental footprints need a measured paired surface')
        from regional_footprints import load_shapes
        with np.load(surface_source/'metric-surfaces.npz') as measured:
            def metric_local(x,y,z=None):return np.asarray(x)-meta['west'],meta['north']-np.asarray(y)
            owned=np.zeros_like(footprint_union)
            for b in buildings:owned|=b['mask']
            for identifier,geometry in load_shapes(source,meta):
                geom=transform_geometry(metric_local,geometry)
                mask=rasterize([(geom,1)],out_shape=(size,size),transform=Affine.identity()).astype(bool)
                footprint_union|=mask
                # Existing mapped geometry owns overlap. Extra roof cells need
                # measured clearance; no estimated height in a source gap.
                mask &= ~owned & measured['valid'] & (measured['dsm']>measured['dtm']+2)
                if not mask.any():continue
                owned|=mask
                low=int(np.floor(np.median(measured['dtm'][mask])+offset))
                high=int(np.ceil(measured['dsm'][mask].max()+offset)-1)
                buildings.append({'id':identifier,'mask':mask,'wall':np.zeros_like(mask),
                    'low':low,'high':high,'block':BLOCK['stone_bricks'],'height':high-low+1,
                    'ground_assumption':'Supplemental footprint; roof height from paired measured DSM/DTM'})
    # A tile with no admitted county/OSM geometry and no 3D observation is a
    # terrain-only result even when older source manifests lack the explicit
    # buildings_available flag.  This mirrors the worker's LiDAR skip policy
    # and makes the world receipt unambiguous for later appearance stages.
    terrain_only = (meta.get('buildings_available') is False or
                    (not county['features'] and not osm_geometry and point_source is None))
    regional_scan = meta.get('scan_surface_receipt')
    classified_scan = meta.get('classified_point_receipt')
    if regional_scan is not None:
        if (surface_source is None or regional_scan.get('schema') != 'earthcraft-regional-scan-surface-crop-v1'
                or json.loads((surface_source/'probe.json').read_text()) != regional_scan):
            raise ValueError('Explicit regional scan receipt does not match supplied roof observations')
        from region_records import sha
        if sha(surface_source/'metric-surfaces.npz') != regional_scan['surfaces_sha256']:
            raise ValueError('Regional scan observation arrays changed')
    if classified_scan is not None:
        if (point_source is None or classified_scan.get('schema') not in ('earthcraft-classified-ept-building-crop-v1','earthcraft-classified-las-building-crop-v1','earthcraft-associated-las-building-crop-v1')
                or json.loads((point_source/'manifest.json').read_text()) != classified_scan):
            raise ValueError('Explicit classified scan receipt differs from acquired points')
    if osm_geometry and (county_buildings or (point_source is not None and classified_scan is None) or (surface_source is not None and regional_scan is None)):
        raise ValueError('OSM geometry profile cannot silently mix county or scan geometry')
    if terrain_only and county_buildings:
        raise ValueError('Terrain-only metadata conflicts with supplied building geometry')
    point_cells = point_report = None
    if point_source is not None:
        if surface_source is not None and (regional_scan is None or classified_scan is None):
            raise ValueError('A/B experiment: choose 3D points or DSM, never blend silently')
        point_manifest=json.loads((point_source/'manifest.json').read_text())
        if classified_scan is not None:
            from ept_buildings import load as load_classified_points
            point_cells, point_report = load_classified_points(point_source, meta, ground, offset)
        elif 'coverage_geometry' in point_manifest:
            point_cells, point_report = load_batch_points(point_source, source, meta, ground, offset)
        else:
            if {b['id'] for b in buildings} != {833197}:
                raise ValueError('Legacy point crop is Water Tower only; use explicit batch acquisition coverage')
            point_cells, point_report = load_tower_points(point_source, source, meta, ground, offset)
    if colour is not None:  # roof caps take the block nearest their footprint's median colour
        from material_router import texture_colors
        palette, coloured, roof_cells = texture_colors(), 0, 0
        for b in buildings:
            block, median = atlas_colour.roof_block(colour[0], colour[1], b['mask'], palette)
            if block is not None:
                b['roof_block'] = BLOCK[block]
                shaded = BLOCK[atlas_colour.wall_shade_block(median, palette)]
                b['block'] = wall_block(b['block'], b['roof_block'], b.get('mapped', True), shaded)
                coloured += 1
                roof_cells += int(b['mask'].sum())
        colour_receipt.update(roof_coloured_buildings=coloured, roof_coloured_cells=roof_cells,
                              buildings=len(buildings))
    appearance, appearance_report = route(source, meta, elevation, offset, BLOCK, ways=ways)
    road_report=None
    if point_source is not None:
        road_mask,road_report=load_ground_materials(point_source,meta,elevation,footprint_union)
        if road_mask is not None:surface[road_mask]=BLOCK['gray_concrete']
    _observe('ground', ground=ground, surface=surface, water=None if water_surface is None else water_surface + offset)
    # A road cell a later way covered (a park, a river) is no longer road.
    _observe('roads', cells=np.where(surface==BLOCK['gray_concrete'], road_cells, 0), kinds=road_kinds)
    _observe('buildings', buildings=buildings)
    lidar_report = None
    if surface_source is not None:
        lidar_report = json.loads((surface_source/'probe.json').read_text())
        if lidar_report['grid'] != {key: meta[key] for key in ('crs','west','north','size')}:
            raise ValueError('LiDAR surface grid does not match world')
        surfaces = np.load(surface_source/'metric-surfaces.npz')
        dsm = surfaces['dsm']
        if dsm.shape != ground.shape or not np.isfinite(dsm).all():
            raise ValueError('Missing or mismatched LiDAR surface; no flat roof fallback')
        roof_top = np.ceil(dsm + offset).astype(np.int32) - 1
        roof_mask = np.zeros_like(footprint_union)
        for b in buildings:
            roof_mask |= b['mask']
        observed = surfaces['valid'].astype(bool) if 'valid' in surfaces else np.ones_like(ground, bool)
        if observed.shape != ground.shape:
            raise ValueError('Scan coverage mask differs from world')
        roof_mask &= observed & (roof_top > ground)
        roof_floor = roof_shell_floor(roof_top, roof_mask, ground)
    # Canopy trees (atlas pages, LQ worlds only): crowns fill air beside buildings, never in their columns.
    tree_cells = tree_codes = trees_receipt = None
    if canopy and surface_source is None and point_source is None and (source/'canopy-trees.npz').exists():
        if water_surface is not None:
            wet_now = np.isfinite(water_surface)
            flooded_now = wet_now & (np.floor(np.where(wet_now, water_surface, 0) + offset) > ground)
        else:
            flooded_now = np.zeros((size, size), bool)
        tree_cells, tree_codes, trees_receipt = canopy_trees(source, meta, ground, surface, footprint_union, flooded_now)
        _observe('trees', cells=tree_cells, codes=tree_codes, count=trees_receipt['trees_planted'])
    max_y = int(ground.max())
    if tree_cells is not None and len(tree_cells):
        max_y = max(max_y, int(tree_cells[:, 1].max()))
    if lidar_report is not None:
        if roof_mask.any():max_y=max(max_y,int(roof_top[roof_mask].max()))
        for building in buildings:
            if (building['mask'] & ~observed).any():max_y=max(max_y,building['high'])
    elif point_cells is None:
        max_y=max([max_y,*[building['high'] for building in buildings]])
    if point_cells is not None and len(point_cells):
        max_y = max(max_y, int(point_cells[:,1].max()))
    if world_frame is None:
        _, _, world_height = vertical_layout(elevation, max_y)
    else:
        _,_,world_height,_=tile_layout(meta,elevation,world_frame,max_y)
    min_y = world_frame['dimension_min_y'] if world_frame is not None else -64
    destination.mkdir(parents=True)
    (destination/'region').mkdir()
    template = chunk_template(ROOT)
    _, sample, _ = next(chunks(template/'region/r.0.0.mca'))
    # The sample tag is immutable after this point.  A shallow per-chunk copy
    # is sufficient because every mutable field we change below is replaced by
    # a newly allocated value; deep-copying the full template 256 times was a
    # measurable serialization hotspot.
    sample_template = copy.deepcopy(sample)
    level = n.load(template/'level.dat')
    d = level['Data']
    d['LevelName'] = n.String(destination.name)
    d['GameType'] = n.Int(1)
    d['allowCommands'] = n.Byte(1)
    d['WorldGenSettings']['generate_features'] = n.Byte(0)
    settings = d['WorldGenSettings']['dimensions']['minecraft:overworld']['generator']['settings']
    settings['layers'] = n.List[n.Compound]([n.Compound({'height':n.Int(1),'block':n.String('minecraft:air')})])
    unbuilt_fill = (world_frame or {}).get('unbuilt_fill')
    if unbuilt_fill is not None:  # atlas: sea level is y 0, so the generator colours in the ocean for free
        import atlas_water
        if unbuilt_fill != atlas_water.OCEAN_FILL:
            raise ValueError(f'Unknown unbuilt fill {unbuilt_fill!r}')
        settings['layers'] = n.List[n.Compound]([n.Compound({'height':n.Int(h),'block':n.String('minecraft:'+b)})
                                                 for b,h in atlas_water.ocean_layers(min_y)])
        settings['biome'] = n.String('minecraft:ocean')
    settings['structure_overrides'] = n.List[n.String]([])
    water_top = None
    spawn_surface = surface
    if water_surface is not None:
        if water_surface.shape != (size,size):
            raise ValueError('Water surface extent mismatch')
        wet = np.isfinite(water_surface)
        water_top = np.where(wet, np.floor(np.where(wet, water_surface, 0) + offset), -2**31).astype(np.int64)
        flooded = wet & (water_top > ground) & ~footprint_union  # mapped buildings keep their own tops
        if (water_top[flooded] >= min_y + world_height - 2).any():
            raise ValueError('Water surface exceeds common city height')
        # The bed under standing water is sand; nobody spawns on it.
        surface[flooded] = BLOCK['sand']
        spawn_surface = surface.copy()
        spawn_surface[flooded] = BLOCK['water']
        water_top = np.where(flooded, water_top, -2**31)
    spawn_z,spawn_x,spawn_top,target_cells = select_spawn_cell(
        ground,footprint_union,spawn_surface,BLOCK['water'],buildings,point_cells)
    preview_spawn_safe = bool(spawn_surface[spawn_z,spawn_x] != BLOCK['water'])
    if water_top is not None and water_top[spawn_z,spawn_x] > spawn_top:
        spawn_top = int(water_top[spawn_z,spawn_x])  # an all-water tile: float on the surface, not the bed
    spawn = [spawn_x+.5,spawn_top+1,spawn_z+.5]
    trees_by_chunk = None
    if tree_cells is not None:
        clear = (np.abs(tree_cells[:, 0] - spawn_x) > 1) | (np.abs(tree_cells[:, 2] - spawn_z) > 1)
        tree_cells, tree_codes = tree_cells[clear], tree_codes[clear]
        trees_by_chunk = ChunkCells(np.column_stack([tree_cells, tree_codes.astype(np.int64)]))
        trees_receipt['blocks'] = int(len(tree_cells))
    if 'Player' not in d:
        # The published clean template has no player (sources/templates/v1). This synthetic single-player
        # stand-in only positions the spawn view in the generated level.dat, which is never published.
        d['Player'] = n.Compound({'Pos': n.List[n.Double]([0, 0, 0]), 'Rotation': n.List[n.Float]([0, 0]),
                                  'Inventory': n.List[n.Compound]([]), 'abilities': n.Compound({})})
    player = d['Player']
    # Face the observed structure from the safe terrain spawn, without moving blocks.
    yaw = 0.0
    if len(target_cells):
        target_z, target_x = target_cells.mean(axis=0) + .5
        yaw = math.degrees(math.atan2(-(target_x-spawn[0]), target_z-spawn[2]))
    spawn[0]+=world_offset[0];spawn[2]+=world_offset[1]
    player['Pos'] = n.List[n.Double](spawn)
    player['Rotation'] = n.List[n.Float]([yaw,0])
    player['Inventory'] = n.List[n.Compound]([])
    player['abilities']['flying'] = n.Byte(0)
    player['abilities']['flySpeed'] = n.Float(.2)
    player['abilities']['walkSpeed'] = n.Float(.1)
    d['SpawnX'],d['SpawnY'],d['SpawnZ'] = [n.Int(math.floor(p)) for p in spawn]
    d['BorderCenterX']=n.Double(size/2+world_offset[0]); d['BorderCenterZ']=n.Double(size/2+world_offset[1])
    # Coverage is represented by the actual data edge, not an intrusive blue wall.
    # The surrounding generator remains void: no geography is invented here.
    d['BorderSize']=n.Double(size+2048); d['BorderSizeLerpTarget']=n.Double(size+2048)
    d['BorderSizeLerpTime']=n.Long(0)
    tall = destination/'datapacks/earthcraft_height'
    types = tall/'data/minecraft/dimension_type'
    types.mkdir(parents=True)
    old = height_template(ROOT)
    shutil.copy2(old/'pack.mcmeta',tall/'pack.mcmeta')
    # Preserve upstream version overlays, with one consistent dimension envelope.
    for file in old.rglob('overworld.json'):
        target=tall/file.relative_to(old); target.parent.mkdir(parents=True,exist_ok=True)
        dimension=json.loads(file.read_text()); dimension.update(min_y=min_y,height=world_height,logical_height=world_height)
        target.write_text(json.dumps(dimension))
    d['DataPacks']=n.Compound({'Enabled':n.List[n.String](['vanilla','file/earthcraft_height']), 'Disabled':n.List[n.String]([])})
    d['ScheduledEvents']=n.List[n.Compound]([])
    level.save(destination/'level.dat')
    update_world_border(destination, bounds_for_tiles([{'world_offset_xz':world_offset,'size_m':size}]))
    records = {}
    count = 0
    written_sections = 0
    omitted_air_sections = 0
    tallest_chunk_height = 0
    fallback_cells = []
    # Do not scan every admitted building for every chunk.  The raster mask is
    # still the authority, but this index turns the common urban case into a
    # local chunk lookup and keeps the writer parallel-friendly.
    buildings_by_chunk = {}
    for building_index, building in enumerate(buildings):
        rows, cols = np.where(building['mask'])
        if not len(rows):
            continue
        for cz in range(int(rows.min())//16, int(rows.max())//16+1):
            for cx in range(int(cols.min())//16, int(cols.max())//16+1):
                if building['mask'][cz*16:min(size,(cz+1)*16),cx*16:min(size,(cx+1)*16)].any():
                    buildings_by_chunk.setdefault((cx,cz),[]).append(building_index)
    points_by_chunk = ChunkCells(point_cells) if point_cells is not None else None
    trees_placed = 0
    terrain_floor = support_floor(ground)
    for cz in range(size//16):
        for cx in range(size//16):
            zs,xs = slice(cz*16,cz*16+16),slice(cx*16,cx*16+16)
            g = ground[zs,xs]
            floor = terrain_floor[zs,xs]
            local_buildings = [buildings[index] for index in buildings_by_chunk.get((cx,cz),())]
            shaped_tops = shaped_roof_tops(local_buildings, zs, xs)
            local_points = None
            if points_by_chunk is not None:
                local_points = points_by_chunk.get(cx, cz)
            column_top = g.copy()
            # Point observations are the exclusive structure source in this
            # branch below; county shells are not written alongside them.
            if local_points is None and lidar_report is None:
                for building in local_buildings:
                    # The heightmap is the roof paint_building lays: a sloped roof tops out below its flat high.
                    mask = building['mask'][zs,xs]
                    column_top[mask] = np.maximum(column_top[mask],building_top_grid(building)[zs,xs][mask])
            if lidar_report is not None:
                local_roof_mask = roof_mask[zs,xs]
                local_roof_top = roof_top[zs,xs]
                column_top[local_roof_mask] = np.maximum(column_top[local_roof_mask],local_roof_top[local_roof_mask])
                # Explicit fallback only where the scan has no observations.
                # Estimated building maxima must not inflate scanned heightmaps.
                for building in local_buildings:
                    fallback = building['mask'][zs,xs] & ~observed[zs,xs]
                    column_top[fallback] = np.maximum(column_top[fallback], building['high'])
            if local_points is not None and len(local_points):
                np.maximum.at(column_top,(local_points[:,2]%16,local_points[:,0]%16),local_points[:,1])
            local_water = water_top[zs,xs] if water_top is not None else None
            if local_water is not None:
                column_top = np.maximum(column_top, local_water)
            local_trees = trees_by_chunk.get(cx, cz) if trees_by_chunk is not None else None
            if local_trees is not None and not len(local_trees):
                local_trees = None
            # Empty space above the highest observed surface does not need a
            # serialized section. Terrain is a compact, measured topology slab;
            # structures remain sparse cells above the local ground.
            chunk_bottom = max(min_y, math.floor(int(floor.min())/16)*16)
            chunk_top = math.ceil((max(int(column_top.max()), int(local_trees[:,1].max()) if local_trees is not None else -2**31)+1)/16)*16
            chunk_height = max(16, chunk_top-chunk_bottom)
            local_trees = trees_from(local_trees, chunk_bottom)
            if chunk_top > min_y+world_height:
                raise ValueError('Chunk surface exceeds declared world height')
            tallest_chunk_height = max(tallest_chunk_height,chunk_top-min_y)
            volume = np.full((chunk_height,16,16), BLOCK['air'], np.uint8)
            yy = np.arange(chunk_bottom,chunk_bottom+chunk_height)[:,None,None]
            floor = np.maximum(floor, chunk_bottom)
            topology, _ = geometry_layer_masks(g, chunk_bottom, chunk_height, floor=floor)
            volume[topology] = BLOCK['stone']
            volume[topology & (yy >= g-3) & (yy < g)] = BLOCK['dirt']  # a cliff shows three blocks of soil over stone
            zz,xx=np.mgrid[:16,:16]
            volume[g-chunk_bottom,zz,xx] = surface[zs,xs]
            if local_water is not None:
                volume[(yy > g) & (yy <= local_water)] = BLOCK['water']
            if lidar_report is not None:
                for b in local_buildings:
                    fallback = ~observed[zs,xs]
                    wall = b['wall'][zs,xs] & fallback
                    cap = b['mask'][zs,xs] & fallback
                    paint_building(volume, g, chunk_bottom, b, wall, cap)
                    if classified_scan is not None:
                        for z,x in np.argwhere(wall):
                            fallback_cells.extend((cx*16+int(x),y,cz*16+int(z))
                                for y in range(max(b['low'],chunk_bottom,int(g[z,x])+1),min(b['high'],chunk_top-1)+1))
                        fallback_cells.extend((cx*16+int(x),b['high'],cz*16+int(z))
                                              for z,x in np.argwhere(cap)
                                              if chunk_bottom <= b['high'] < chunk_top and b['high'] > g[z,x])
                exposed = (roof_mask[zs,xs] & (yy >= roof_floor[zs,xs]) &
                           (yy <= roof_top[zs,xs]))
                volume[exposed] = BLOCK['stone_bricks']
            elif local_points is None:
                for b in local_buildings:
                    mask,wall=b['mask'][zs,xs],b['wall'][zs,xs]
                    if mask.any():
                        roof = (b['roof_y'][zs,xs], b['roof_floor'][zs,xs]) if 'roof_y' in b else None
                        paint_building(volume, g, chunk_bottom, b, wall, mask, roof)
            if local_points is not None:
                volume[local_points[:,1]-chunk_bottom, local_points[:,2]%16, local_points[:,0]%16] = BLOCK['stone_bricks']
            # Route appearance only onto occupied building cells; never fill gaps.
            structure = ((volume != BLOCK['air']) & (volume != BLOCK['water']) & (yy > g)) if osm_geometry else volume == BLOCK['stone_bricks']
            for layer in appearance:
                selected = structure & layer['mask'][zs,xs] & (yy >= layer['low'])
                if layer['high'] is not None:
                    selected &= yy <= layer['high']
                if layer['wall'] is not None:
                    volume[selected] = layer['wall']
                if lidar_report is not None and layer['roof'] is not None:
                    cap = selected & (yy == roof_top[zs,xs])
                    volume[cap] = layer['roof']
                elif osm_geometry and layer['roof'] is not None and layer['high'] is not None:
                    volume[roof_cap(selected, yy, shaped_tops, layer['high'])] = layer['roof']
            no_leaves_top = column_top
            if local_trees is not None:  # trees fill air only, after every structure and appearance layer
                ty, tz, tx = local_trees[:,1]-chunk_bottom, local_trees[:,2]%16, local_trees[:,0]%16
                placed = volume[ty,tz,tx] == BLOCK['air']
                volume[ty[placed],tz[placed],tx[placed]] = local_trees[placed,3]
                trees_placed += int(placed.sum())
                column_top = column_top.copy()
                np.maximum.at(column_top,(tz[placed],tx[placed]),local_trees[placed,1])
                no_leaves_top = no_leaves_top.copy()
                logs = placed & ~np.isin(local_trees[:,3], LEAF_CODES)
                np.maximum.at(no_leaves_top,(tz[logs],tx[logs]),local_trees[logs,1])
            tag=copy.copy(sample_template)
            for name in ('entities','block_entities','block_ticks','fluid_ticks'):
                tag[name]=n.List[n.Compound]([])
            tag['structures']=n.Compound({'starts':n.Compound({}),'References':n.Compound({})})
            world_cx=cx+world_offset[0]//16;world_cz=cz+world_offset[1]//16
            tag['xPos']=n.Int(world_cx);tag['zPos']=n.Int(world_cz);tag['yPos']=n.Int(min_y//16)
            tag['isLightOn']=n.Byte(0)
            sections=[]
            for si in range(chunk_height//16):
                section = volume[si*16:si*16+16]
                if np.all(section == BLOCK['air']):
                    continue
                values,inverse=palette_indices(section)
                states=n.Compound({'palette':n.List[n.Compound]([block_state(PALETTE[v]) for v in values])})
                if len(values)>1:
                    states['data']=packed(inverse,max(4,(len(values)-1).bit_length()))
                sections.append(n.Compound({'Y':n.Byte(si+chunk_bottom//16),'block_states':states,
                    'biomes':n.Compound({'palette':n.List[n.String](['minecraft:plains'])})}))
            tag['sections']=n.List[n.Compound](sections)
            written_sections += len(sections)
            omitted_air_sections += world_height//16 - len(sections)
            top = column_top-min_y+1
            heightmap=packed(top,(world_height).bit_length())
            no_leaves=packed(no_leaves_top-min_y+1,(world_height).bit_length()) if no_leaves_top is not column_top else heightmap
            tag['Heightmaps']=n.Compound({name:(no_leaves if name=='MOTION_BLOCKING_NO_LEAVES' else heightmap)
                                          for name in ('WORLD_SURFACE','MOTION_BLOCKING','MOTION_BLOCKING_NO_LEAVES','OCEAN_FLOOR')})
            tag['PostProcessing']=n.List[n.List[n.Short]]([n.List[n.Short]([]) for _ in sections])
            records.setdefault((world_cx//32,world_cz//32),[]).append((world_cx,world_cz,tag))
            count += 1
        if cz%8==0:print(f'{count} chunks populated',flush=True)
        _observe('chunks', done=count, total=(size//16)**2)
    for (rx,rz),values in records.items():
        region_write(destination/'region'/f'r.{rx}.{rz}.mca',values)
    report={'status':'populated_not_game_verified','source':meta,'chunks':count,'spawn':spawn,
        'preview_spawn_safe':preview_spawn_safe,
        'storage_strategy':'Topology support slab down to the lowest neighbouring ground plus sparse admitted structures; all other subsurface and air cells omitted',
        'geometry_layers':{'topology':'measured ground surface with a support slab reaching the lowest neighbouring ground','topology_floor':'filled-v1',
            'topology_support_depth_blocks':TOPOLOGY_SUPPORT_DEPTH,
            'buildings':'sparse occupied cells above local measured ground','atomic_chunk_output':True},
        'written_sections':written_sections,'omitted_air_sections':omitted_air_sections,
        'tallest_chunk_height':tallest_chunk_height,'declared_world_height':world_height,
        'world_offset_xz':world_offset,'world_frame':world_frame,
            'observation_coordinate_frame':'tile-local X/Z, shared absolute Minecraft Y',
            'spawn_rotation':[yaw,0],
            'coverage_edge':'Unscanned surroundings are void; use Human at spawn to return.',
        'dem_path':str((source/meta.get('elevation_raster','usgs-elevation.tif')).resolve()),
        'vertical_offset_m':offset,'dimension_min_y':min_y,'dimension_height':world_height,**({'unbuilt_fill':unbuilt_fill,'unbuilt_fill_floor_y':atlas_water.OCEAN_FILL_FLOOR_Y} if unbuilt_fill else {}),
        'buildings':[{'county_objectid':b['id'],'height_m':b['height'],'base_y':b['low'],'roof_y':b['high'],
            'county_ground_m':b.get('county_ground_m'),'topology_ground_m':b.get('topology_ground_m')} for b in buildings],
        'skipped_county_buildings':county_skipped,'osm_incomplete_extrusions_replaced':len(skipped),
        'county_ground_vs_usgs_median_abs_error_m':float(np.median(np.abs(county_ground_errors))) if county_ground_errors else None,
        'county_height_units':'not used' if terrain_only else 'US survey feet; measured Height retained; shell base anchored to the independent USGS topology surface',
        'inference_used':False,'user_build_commands_required':False,
        'limitations':['Extruded shells approximate mapped buildings; roof forms and facades unverified.',
            'The two-block terrain support slab, soil depth, material palette and plains biome are gameplay representations.',
            'ESA tree cover does not supply individual tree geometry; no invented trees placed.',
            'ESA water pixels are ambiguous in this urban area and shown as neutral stone unless OSM confirms water; no invented lakes.',
            'Confirmed water uses observed terrain surface; bathymetry unknown.',
            'Roads without mapped width remain represented only by coarse land cover.',
            'Projection ground-scale error is measured in source report; no globally exact flat projection.'],
        'travel':'Creative flight initial speed 4x vanilla; double-tap jump. Configurable controls still pending.'}
    if trees_receipt is not None:
        report['canopy_trees'] = {**trees_receipt, 'blocks_placed': trees_placed}
        report['limitations'] = [atlas_canopy.LIMITATION if line.startswith('ESA tree cover') else line
                                 for line in report['limitations']]
    if colour_receipt is not None:
        report['sentinel_colour'] = colour_receipt
        report['limitations'].append(atlas_colour.LIMITATION)
    (destination/'earthcraft.json').write_text(json.dumps(report,indent=2))
    if osm_geometry:
        report['buildings']=[{'osm_way':b['id'],'height_m':b['height'],'base_y':b['low'],'roof_y':b['high'],
                              **({'roof_shape':b['roof_shape']} if 'roof_shape' in b else {})} for b in buildings]
        report['building_geometry']='Mapped explicit-height OSM shells; not scanned building surfaces'
        if presentation:
            report['building_geometry'] = 'Mapped OSM footprints with observed heights or explicitly estimated presentation heights; not scanned surfaces'
            report['presentation_estimates_sha256'] = meta['presentation_estimates_sha256']
            report['estimated_attribute_ways'] = meta['estimated_attribute_ways']
            if 'building_ways' in meta:  # footprint source and how many heights were measured, not estimated
                report['building_footprints'] = {key: meta[key] for key in (
                    'building_footprint_source', 'building_ways', 'measured_height_building_ways',
                    'overture_license', 'overture_attribution') if key in meta}
            if meta.get('building_footprint_source'):
                report['building_geometry'] = report['building_geometry'].replace(
                    'Mapped OSM footprints', 'Mapped Overture footprints (OSM and other open sources)')
            if meta.get('lq_footprint_receipt'):
                report['building_geometry'] += '; Overture footprints OSM lacks use the presentation height'
                report['supplemental_footprints'] = dict(meta['lq_footprint_receipt'], admitted=len(supplemental),
                    height_policy='6 m presentation height (3 m under 40 m²), not measured')
            report['unclassified_ground_policy'] = meta['unclassified_ground_policy']
            report['limitations'] = [line for line in report['limitations']
                                     if not line.startswith('Roads without mapped width')]
            report['limitations'].extend([
                'Missing building heights and road widths use explicitly recorded presentation estimates, not measurements.',
                'Unclassified terrain uses a grass presentation, not an observed ground-cover class.'])
        report['county_height_units']='not used'
        report['osm_skipped_buildings']=skipped
        report['osm_incomplete_extrusions_replaced']=0
        mapped_top=ground.copy();mapped_mask=np.zeros_like(ground,dtype=bool)
        for b in buildings:
            mask = (b['mask'] if lidar_report is None else b['mask'] & ~observed)
            if point_cells is not None and lidar_report is None:
                continue
            top=b['roof_y'][mask] if 'roof_y' in b else b['high']
            mapped_top[mask]=np.maximum(mapped_top[mask],top)
            mapped_mask|=mask
        if lidar_report is not None:
            mapped_top[roof_mask] = roof_top[roof_mask]
            mapped_mask |= roof_mask
        if point_cells is not None and len(point_cells):
            np.maximum.at(mapped_top, (point_cells[:,2], point_cells[:,0]), point_cells[:,1])
            mapped_mask[point_cells[:,2],point_cells[:,0]] = True
        np.savez(destination/'mapped-building-tops.npz',top_y=mapped_top,mask=mapped_mask)
        (destination/'earthcraft.json').write_text(json.dumps(report,indent=2))
    if terrain_only:
        report['building_geometry']='unavailable; terrain-only source proof'
        report['limitations']=['Terrain-only export: buildings, land cover, water semantics and facades were not acquired.',
            'Neutral stone and substrate are presentation, not observed land cover.',
            'AWS tile spacing is not upstream resolution or geographic accuracy.',
            'Vertical datum and independent source accuracy remain unverified.',
            'This is a separate bounded metric chart, not a continuous undistorted Earth.']
        (destination/'earthcraft.json').write_text(json.dumps(report,indent=2))
    (destination/'appearance-routing.json').write_text(json.dumps(appearance_report,indent=2))
    if road_report is not None:
        (destination/'ground-material-routing.json').write_text(json.dumps(road_report,indent=2))
        np.save(destination/'classified-road-mask.npy',road_mask)
    if lidar_report is not None:
        report['building_geometry'] = 'Scan DSM sampled roof surfaces within mapped footprints; derived exposed side shell'
        report['lidar_surface_source'] = lidar_report
        report['building_height_metadata_role'] = 'County maximum heights are metadata, not per-cell roof heights.'
        report['limitations'][0] = 'DSM preserves sampled roof levels but includes interpolation and possible vegetation; vertical walls are derived shells, facades and interiors unknown.'
        report['roof_source_cells'] = int(roof_mask.sum())
        report['roof_scan_missing_cells'] = int((footprint_union & ~observed).sum())
        roof_expected = roof_top.copy()
        if point_cells is not None and len(point_cells):
            np.maximum.at(roof_expected, (point_cells[:,2],point_cells[:,0]), point_cells[:,1])
        np.savez(destination/'roof-observations.npz', top_y=roof_expected, mask=roof_mask,
            observed_top_y=roof_top, floor_y=roof_floor,
            combined_classified_points=np.array(classified_scan is not None))
        (destination/'earthcraft.json').write_text(json.dumps(report,indent=2))
    if point_report is not None:
        report['building_geometry'] = 'Observed 3D point voxels; no heightfield extrusion'
        report['point_geometry_source'] = point_report
        report['building_height_metadata_role'] = 'County heights retained only as metadata; observed 3D points determine occupied cells.'
        report['limitations'][0] = 'Sparse airborne observations; unknown gaps remain empty and one-metre quantization loses fine detail.'
        if classified_scan is not None and lidar_report is not None:
            report['building_geometry'] = 'Measured DSM roofs plus full-density class-6 building voxels; derived side walls'
            report['combined_scan_profile'] = 'classified-points-and-measured-roofs-v1'
            report['limitations'][0] = 'Measured roof samples and original building returns; walls between ground and roof are derived. Facade colour and interiors are unknown.'
            fallback_array = np.unique(np.asarray(fallback_cells,dtype=np.int32).reshape(-1,3),axis=0)
            np.save(destination/'missing-scan-fallback-voxels.npy',fallback_array)
            report['missing_scan_fallback_voxels'] = len(fallback_array)
        (destination/'earthcraft.json').write_text(json.dumps(report,indent=2))
        (destination/'point-geometry.json').write_text(json.dumps(point_report,indent=2))
        np.save(destination/'point-voxels.npy',point_cells)
    print(destination,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--surface-source',type=Path)
    parser.add_argument('--point-source',type=Path)
    parser.add_argument('--world-frame',type=Path,help='Frozen shared city frame JSON')
    args=parser.parse_args()
    build(args.source,args.output,args.surface_source,args.point_source,
          json.loads(args.world_frame.read_text()) if args.world_frame else None)
