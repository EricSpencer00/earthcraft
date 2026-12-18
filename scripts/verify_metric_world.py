"""Independently read generated Anvil blocks and compare terrain, heightmaps and spawn."""
import argparse
import json
import math
import hashlib
from pathlib import Path
import numpy as np
from PIL import Image
from chunk_cells import ChunkCells
from inspect_world import chunks
from material_router import texture_colors


def unpack(words, bits, count):
    data = np.asarray(words,dtype=np.int64).view(np.uint64)
    indices=np.arange(count)
    return ((data[indices//(64//bits)] >> ((indices%(64//bits))*bits).astype(np.uint64)) & ((1<<bits)-1)).astype(int)


def point_provenance_matches(world, declared_hash):
    """Verify measured point lineage, including an explicit absent-point case."""
    path=Path(world)/'point-voxels.npy'
    if declared_hash is None:
        return not path.exists()
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==declared_hash


def mapped_building_cells(world):
    """Footprint cells of the mapped building tops layer (0 when the tile has none).

    Atlas tiles from OSM/Overture footprints write this layer and no styled
    building-layer.json, so the styled-shell counter stays 0 for them.
    """
    path = Path(world)/'mapped-building-tops.npz'
    if not path.is_file():
        return 0
    with np.load(path) as mapped:
        return int(mapped['mask'].sum())


def preview_spawn_safe(volume, support_index, z, x, ids, declared_safe):
    """Verify the explicit preview-spawn contract for an isolated tile.

    A water-only tile can be valid city geography but has no standalone dry
    preview spawn.  It remains non-playable on its own; the assembled city
    supplies the player spawn.  Never silently call that water position safe.
    """
    support = volume[support_index,z,x]
    if declared_safe:
        assert support not in (ids['air'],ids['water'])
        assert np.all(volume[support_index+1:support_index+3,z,x] == ids['air'])
        return True
    assert support == ids['water']
    return False


def verify(world):
    report=json.loads((world/'earthcraft.json').read_text())
    size=report['source']['size']; h=report['dimension_height']; bottom=report['dimension_min_y']
    ox,oz=report.get('world_offset_xz',[0,0])
    import rasterio
    with rasterio.open(report['dem_path']) as dem:
        expected=np.floor(dem.read(1)+report['vertical_offset_m']).astype(int)
    tops=np.zeros((size,size),int)
    colors=np.zeros((size,size,3),np.uint8)
    water_mask=np.zeros((size,size),bool)
    seen=set(); ground_checks=0; heightmap_checks=0; spawn_checks=False
    declared_preview_spawn_safe=bool(report.get('preview_spawn_safe',True))
    point_cells=np.load(world/'point-voxels.npy') if (world/'point-voxels.npy').exists() else None
    point_checks=0
    combined_roof = None
    fallback_cells = None
    if report.get('combined_scan_profile') == 'classified-points-and-measured-roofs-v1':
        with np.load(world/'roof-observations.npz') as roof:
            combined_roof = {key: roof[key].copy() for key in ('mask','floor_y','observed_top_y')}
        fallback_cells = np.load(world/'missing-scan-fallback-voxels.npy')
        if len(fallback_cells) != report['missing_scan_fallback_voxels']:
            raise ValueError('Missing-scan fallback voxel count differs from receipt')
    points_by_chunk=ChunkCells(point_cells) if point_cells is not None else None
    fallback_by_chunk=ChunkCells(fallback_cells) if fallback_cells is not None else None
    derived_checks=0
    building_layer=None
    building_baseline=None
    if (world/'building-layer.json').exists():
        from building_layer import shell_for_chunk
        style=json.loads((world/'building-layer.json').read_text())
        model=world/'building-layer.npz'
        if (style.get('schema')!='styled-shell-v1' or style.get('llm_used') is not False or
            hashlib.sha256(model.read_bytes()).hexdigest()!=style['model_sha256'] or
            not point_provenance_matches(world,style.get('source_points_sha256'))):
            raise ValueError('Building layer provenance mismatch')
        with np.load(model,allow_pickle=False) as data:
            building_layer={key:data[key] for key in data.files}
        if any(building_layer[k].shape!=(size,size) for k in ('owner','floor','top','base')):
            raise ValueError('Building layer grid mismatch')
        if any(building_layer[k].shape!=(size,size) for k in ('geometry_owner','paint_top') if k in building_layer):
            raise ValueError('Building layer appearance/geometry grid mismatch')
        # Deferred city tiles have no point-voxel observation.  Their styled
        # candidate is still verifiable: compare the candidate against the
        # immutable base world recorded by the building-layer receipt.
        if point_cells is None:
            building_baseline=Path(style['source_world'])
            if not (building_baseline/'earthcraft.json').is_file():
                raise ValueError('Building baseline world is unavailable')
    road_mask=np.load(world/'classified-road-mask.npy') if (world/'classified-road-mask.npy').exists() else None
    road_checks=0
    paint=json.loads((world/'ground-appearance.json').read_text()) if (world/'ground-appearance.json').exists() else None
    painted=np.load(world/'ground-appearance-blocks.npy') if paint else None
    if painted is not None and painted.shape!=(size,size):raise ValueError('Ground appearance grid mismatch')
    rgb={'air':(10,10,10),'stone':(115,115,115),'grass_block':(85,133,57),
         'sand':(210,198,146),'water':(52,103,164),'snow_block':(240,245,250),
         'gray_concrete':(92,96,99),'stone_bricks':(146,146,142),'bricks':(153,91,75),
         'sandstone':(209,188,142),'dirt':(132,99,65),'clay':(150,155,165),'bedrock':(60,60,60),
         'moss_block':(89,109,45),'podzol':(91,63,24),'rooted_dirt':(144,103,76),
         'oak_leaves':(64,112,34),'birch_leaves':(96,132,62),'spruce_leaves':(54,88,54),
         'oak_log':(109,85,50),'spruce_log':(58,37,16)}
    rgb.update({block:tuple(map(int,color)) for block,color in texture_colors().items()})
    names=list(rgb); ids={name:i for i,name in enumerate(names)}
    color_table=np.array([rgb[name] for name in names],np.uint8)
    for region in (world/'region').glob('r.*.*.mca'):
        baseline_tags={}
        if building_baseline is not None:
            from city_save_update import read_region
            baseline_tags=read_region(building_baseline/'region'/region.name)
        for _,tag,_ in chunks(region):
            cx,cz=int(tag['xPos'])-ox//16,int(tag['zPos'])-oz//16
            assert 0<=cx<size//16 and 0<=cz<size//16, 'Chunk outside declared tile'
            assert (cx,cz) not in seen
            seen.add((cx,cz))
            # Decode only the stored sections: everything outside them is air. A tall dimension
            # (atlas: y -2032..2031) is ~99% air, and scanning it all dominated verification.
            # Styled building layers compare a whole baseline column, so they keep the full range.
            stored=[int(section['Y'])*16 for section in tag['sections']]
            cb,ct=((min(stored),max(stored)+16) if stored and building_layer is None and point_cells is None
                   and combined_roof is None else (bottom,bottom+h))
            volume=np.zeros((ct-cb,16,16),np.uint8)
            for section in tag['sections']:
                sy=int(section['Y'])*16-cb
                palette=section['block_states']['palette']
                mapping=np.array([ids[str(p['Name']).removeprefix('minecraft:')] for p in palette],np.uint8)
                if len(palette)==1:values=np.full(4096,mapping[0],np.uint8)
                else:values=mapping[unpack(section['block_states']['data'],max(4,(len(palette)-1).bit_length()),4096)]
                volume[sy:sy+16]=values.reshape(16,16,16)
            zs,xs=slice(cz*16,cz*16+16),slice(cx*16,cx*16+16)
            yy=expected[zs,xs]-cb; zz,xx=np.mgrid[:16,:16]
            assert yy.min()>=0 and yy.max()<ct-cb, 'Missing source ground support'
            assert np.all(volume[yy,zz,xx]!=ids['air']), 'Missing source ground support'
            if road_mask is not None:
                roads=road_mask[zs,xs]
                target=(np.array([ids[b] for b in paint['palette']])[painted[zs,xs]] if paint else np.full((16,16),ids['gray_concrete']))
                assert np.all(volume[yy,zz,xx][roads]==target[roads]), 'Observed pavement material differs'
                road_checks+=int(roads.sum())
            ground_checks+=256
            above_ground=np.arange(cb,ct)[:,None,None]>expected[zs,xs]
            if point_cells is not None:
                local=points_by_chunk.get(cx,cz)
                expected_structure=np.zeros_like(volume,dtype=bool)
                expected_structure[local[:,1]-bottom,local[:,2]%16,local[:,0]%16]=True
                if combined_roof is not None:
                    absolute_y = np.arange(bottom,bottom+h)[:,None,None]
                    expected_structure |= (combined_roof['mask'][zs,xs] &
                        (absolute_y >= combined_roof['floor_y'][zs,xs]) &
                        (absolute_y <= combined_roof['observed_top_y'][zs,xs]))
                    local_fallback = fallback_by_chunk.get(cx,cz)
                    expected_structure[local_fallback[:,1]-bottom,local_fallback[:,2]%16,local_fallback[:,0]%16] = True
                if building_layer is not None:
                    shell=shell_for_chunk(building_layer,cx,cz,h,bottom,(ox,oz))
                    derived_checks+=int((shell & ~expected_structure).sum())
                    expected_structure|=shell
                # Fallback shells can overlap the measured ground on sloped
                # footprints. Those cells belong to topology, not to this
                # independently checked above-ground structure volume.
                expected_structure &= above_ground
                # Standing water (atlas sea and lakes) is topology, not structure.
                solid=(volume!=ids['air'])&(volume!=ids['water'])
                np.testing.assert_array_equal(solid&above_ground,expected_structure)
                point_checks+=len(local)
            elif building_layer is not None:
                # Decode the corresponding base chunk so this check counts
                # only newly occupied cells and proves that styling did not
                # remove or invent anything outside the admitted shell.
                source_tag=baseline_tags.get((int(tag['xPos']),int(tag['zPos'])))
                if source_tag is None:
                    raise ValueError('Building baseline chunk is missing')
                baseline=np.zeros_like(volume)
                for section in source_tag['sections']:
                    state=section['block_states'];palette=state['palette']
                    mapping=np.array([ids[str(p['Name']).removeprefix('minecraft:')] for p in palette],np.uint8)
                    values=np.full(4096,mapping[0],np.uint8) if len(palette)==1 else mapping[unpack(state['data'],max(4,(len(palette)-1).bit_length()),4096)]
                    sy=int(section['Y'])*16-bottom
                    baseline[sy:sy+16]=values.reshape(16,16,16)
                shell=shell_for_chunk(building_layer,cx,cz,h,bottom,(ox,oz))
                before=(baseline!=ids['air'])&above_ground
                after=(volume!=ids['air'])&above_ground
                np.testing.assert_array_equal(before & ~after,np.zeros_like(before))
                expected_added=shell & ~before
                np.testing.assert_array_equal(after & ~before,expected_added)
                derived_checks+=int(expected_added.sum())
            top=(ct-bottom)-np.argmax((volume!=ids['air'])[::-1],axis=0)
            packed=unpack(tag['Heightmaps']['WORLD_SURFACE'],h.bit_length(),256).reshape(16,16)
            np.testing.assert_array_equal(top,packed)
            heightmap_checks+=256
            tops[zs,xs]=top+bottom-1
            colors[zs,xs]=color_table[volume[top-1-(cb-bottom),zz,xx]]
            water_mask[zs,xs]=volume[top-1-(cb-bottom),zz,xx]==ids['water']
            sx,sy,sz=map(math.floor,report['spawn'])
            sx-=ox;sz-=oz
            if sx//16==cx and sz//16==cz:
                preview_spawn_safe(volume,sy-cb-1,sz%16,sx%16,ids,
                                   declared_preview_spawn_safe)
                spawn_checks=True
    assert len(seen)==(size//16)**2 and spawn_checks
    if building_layer is not None and derived_checks!=style['derived_added_cells']:
        raise ValueError('Derived building occupancy differs from its receipt')
    roof_checks = 0
    if (world/'mapped-building-tops.npz').exists():
        mapped=np.load(world/'mapped-building-tops.npz')
        np.testing.assert_array_equal(tops[mapped['mask']],mapped['top_y'][mapped['mask']])
    if (world/'roof-observations.npz').exists():
        roof = np.load(world/'roof-observations.npz')
        np.testing.assert_array_equal(tops[roof['mask']], roof['top_y'][roof['mask']])
        roof_checks = int(roof['mask'].sum())
    Image.fromarray(colors).save(world/'block-overview.png')
    np.save(world/'top-heights.npy',tops)
    np.savez(world/'water-observations.npz',mask=water_mask,top_y=tops)
    result={'native_chunks':len(seen),'ground_support_cells':ground_checks,
        'heightmap_cells':heightmap_checks,'safe_spawn':declared_preview_spawn_safe and spawn_checks,
        'sampled_roof_cells':roof_checks,
        'observed_3d_voxels':point_checks,
        'derived_building_cells':derived_checks,
        'mapped_building_cells':mapped_building_cells(world),
        'classified_road_ground_cells':road_checks,
        'top_y_range':[int(tops.min()),int(tops.max())],
        'game_load_verified':False,'appearance_verified':False}
    if 'sentinel_colour' in report:  # atlas pages: the roof and ground colour layer this world used
        result['colour_source']=report['sentinel_colour']['source']
    (world/'block-verification.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('world',type=Path)
    verify(parser.parse_args().world)
