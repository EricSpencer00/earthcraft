"""Atlas pages: addressing, placement, page order, planning and Overture tag mapping (offline)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_page  # noqa: E402
import global_projection as atlas  # noqa: E402
import overture_ways  # noqa: E402
import regional_tiles  # noqa: E402

SF = (-122.4194, 37.7749)


def test_parse_page_forms_agree():
    address = atlas.address_for(*SF)
    assert atlas_page.parse_page(address.id) == address
    assert atlas_page.parse_page(address.id.removeprefix('ec1/')) == address
    assert atlas_page.parse_page(f'{address.band},{address.column}') == address
    with pytest.raises(ValueError):
        atlas_page.parse_page('ec1/b9999/c0000')


def test_page_root_is_an_accepted_tile_root():
    root = atlas_page.page_root(atlas.address_for(*SF))
    assert root == 'tiles/atlas/ec1/b0865/c0309'
    try:
        assert regional_tiles.set_prefix(root) == root
        assert regional_tiles.tile_prefix('3_4') == root + '/3_4'
        with pytest.raises(ValueError):
            regional_tiles.set_prefix('tiles/other')
    finally:
        regional_tiles.set_prefix('tiles/v2')
    assert regional_tiles.tile_prefix('3_4') == 'tiles/v2/3_4'


def test_every_page_fits_the_world_border_on_a_region_grid():
    for band in (0, atlas.BAND_COUNT // 2, atlas.BAND_COUNT - 1):
        for column in (0, atlas.columns_in_band(band) - 1):
            x, z = atlas_page.save_offset(atlas.PageAddress(band, column))
            assert x % 512 == 0 and z % 512 == 0
            assert abs(x) + atlas_page.STRIDE_BLOCKS < atlas_page.WORLD_LIMIT
            assert abs(z) + atlas_page.STRIDE_BLOCKS < atlas_page.WORLD_LIMIT


def test_neighbouring_pages_never_share_a_placement():
    a = atlas.address_for(*SF)
    offsets = {tuple(atlas_page.save_offset(atlas.PageAddress(a.band + db, a.column + dc)))
               for db in (-1, 0, 1) for dc in (-1, 0, 1)}
    assert len(offsets) == 9


def test_page_order_starts_at_the_first_seed_and_never_repeats():
    seeds = [('sf', *SF), ('nyc', -74.0060, 40.7128)]
    pages = list(atlas_page.page_order(seeds, max_ring=2))
    assert pages[0] == atlas.address_for(*SF)
    assert pages[1] == atlas.address_for(-74.0060, 40.7128)
    assert len(pages) == len(set(pages)) == 2 * 25


def test_next_pages_skip_finished_ones():
    seeds = [('sf', *SF)]
    first = atlas.address_for(*SF)
    ledger = {'pages': {first.id: {'state': 'complete'}}}
    assert atlas_page.next_pages(ledger, seeds, 1)[0] != first
    ledger['pages'][first.id]['state'] = 'active'
    assert atlas_page.next_pages(ledger, seeds, 1)[0] == first


def test_plan_page_keeps_land_and_sizes_the_vertical_offset(monkeypatch, tmp_path):
    def fake_samples(address, frame, candidates, cache):
        # west half land (0..120 m), east half sea
        return {t['id']: ((0.0, 120.0) if t['tx'] < 17 else (-40.0, -5.0)) for t in candidates}
    monkeypatch.setattr(atlas_page, 'sample_tiles', fake_samples)
    address = atlas.address_for(*SF)
    plan, skip = atlas_page.plan_page(address, tmp_path, seed=SF)
    assert skip is None
    assert plan['tile_prefix'] == atlas_page.page_root(address)
    assert plan['indexes'] == {'ways': ['overture-ways'], 'footprints': None}
    assert all(tile['tx'] < 17 for tile in plan['tiles'])
    frame = plan['frame']
    assert frame['vertical_offset_m'] == atlas_page.GROUND_Y
    assert frame['west'] == plan['atlas']['envelope']['west'] and frame['north'] == plan['atlas']['envelope']['north']
    tile = plan['tiles'][0]
    assert tile['west'] == frame['west'] + tile['tx'] * 512 and tile['north'] == frame['north'] - tile['tz'] * 512
    assert plan['tiles'] == sorted(plan['tiles'], key=lambda t: (t['priority'], t['id']))


def test_plan_page_skips_open_water_and_defers_high_relief(monkeypatch, tmp_path):
    address = atlas.address_for(*SF)
    monkeypatch.setattr(atlas_page, 'sample_tiles', lambda a, f, c, cache: {t['id']: (-900.0, -50.0) for t in c})
    assert atlas_page.plan_page(address, tmp_path) == (None, {'state': 'empty', 'reason': pytest.approx(
        'open water: every tile samples below sea level')})
    monkeypatch.setattr(atlas_page, 'sample_tiles', lambda a, f, c, cache: {t['id']: (100.0, 2500.0) for t in c})
    plan, skip = atlas_page.plan_page(address, tmp_path)
    assert plan is None and skip['state'] == 'deferred'


def test_polar_pages_are_deferred(tmp_path):
    plan, skip = atlas_page.plan_page(atlas.address_for(10.0, 88.0), tmp_path)
    assert plan is None and skip['state'] == 'deferred'


def test_overture_tags_keep_osm_source_tags_and_map_classes():
    water = overture_ways.tags_for('base/type=water', {'source_tags': {'natural': 'water', 'water': 'lake'},
                                                       'class': 'lake'})
    assert water == {'natural': 'water', 'water': 'lake'}
    assert overture_ways.tags_for('base/type=water', {'class': 'river'}) == {'waterway': 'river'}
    assert overture_ways.tags_for('base/type=land_use', {'class': 'park'}) == {'leisure': 'park'}
    assert overture_ways.tags_for('base/type=land', {'class': 'land', 'subtype': 'land'}) is None
    road = overture_ways.tags_for('transportation/type=segment', {
        'subtype': 'road', 'class': 'primary', 'road_flags': [{'values': ['is_bridge'], 'between': None}]})
    assert road == {'highway': 'primary', 'bridge': 'yes'}
    assert overture_ways.tags_for('transportation/type=segment', {'subtype': 'water', 'class': 'x'}) is None
    building = overture_ways.tags_for('buildings/type=building', {
        'class': None, 'height': 31.5, 'min_height': None, 'num_floors': 8, 'facade_material': 'brick',
        'is_underground': False})
    assert building == {'building': 'yes', 'height': '31.5', 'building:levels': '8', 'building:material': 'brick'}
    assert overture_ways.tags_for('buildings/type=building', {'is_underground': True}) is None


def test_overture_parts_split_multi_geometries():
    from shapely.geometry import MultiPolygon, Polygon
    shape = MultiPolygon([Polygon([(0, 0), (1, 0), (1, 1)]), Polygon([(2, 2), (3, 2), (3, 3)])])
    parts = list(overture_ways.parts(shape))
    assert [p[0] for p in parts] == ['#0', '#1'] and all(p[2] for p in parts)
