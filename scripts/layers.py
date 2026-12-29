"""Dataset roots, one name each. Every reader and writer uses these names.

dashboard/layers.mjs holds the same values; tests/test_layers.py fails if they differ.
Published paths never move, so a root keeps its version number for good.
"""
CHICAGO = 'tiles/v2'           # Chicago: 512 m tiles <tx>_<tz> in the Chicago frame
EARTH = 'tiles/atlas/v3/ec2'   # Earth: pages xPX/zPZ of the one grid, tiles <tx>_<tz> = region r.<tx>.<tz> of the save
EARTH_LEDGER = f'{EARTH}/ledger.json'
EARTH_BREADTH = f'{EARTH}/breadth-ledger.json'  # pages GitHub's runners built ahead of the runner (atlas_page.py breadth)
EARTH_V4 = 'tiles/atlas/v4/ec2'  # Earth batch archives xPX/zPZ/part-NNNNN.zip + index.json (issue #157); readers try it first
EARTH_PAGES = 'tiles/atlas/v3/ec1'  # an archive: tiles in per-page frames, moved into EARTH by atlas_adapt.py
LAKE = 'lake/v1'               # Lake Michigan bathymetry (an archive)

NAMES = {CHICAGO: 'Chicago', EARTH: 'Earth', LAKE: 'Lake'}


def commit_label(root, tiles):
    """Tile commit title: 'Generate <root>: <n> tile(s) <first six ids>[ ...]'. Readers parse it."""
    return f'Generate {root}: {len(tiles)} tile(s) ' + ', '.join(tiles[:6]) + (' ...' if len(tiles) > 6 else '')
