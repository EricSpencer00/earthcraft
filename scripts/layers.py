"""Dataset roots, one name each. Every reader and writer uses these names.

dashboard/layers.mjs holds the same values; tests/test_layers.py fails if they differ.
Published paths never move, so a root keeps its version number for good.
"""
CHICAGO = 'tiles/v2'           # Chicago: 512 m tiles <tx>_<tz> in the Chicago frame (configs/world-frame.json)
EARTH = 'tiles/atlas/v3/ec1'   # Earth: atlas pages bBBBB/cCCCC, tiles <tx>_<tz> in each page's frame
EARTH_LEDGER = f'{EARTH}/ledger.json'
EARTH_BREADTH = f'{EARTH}/breadth-ledger.json'  # pages GitHub's runners built ahead of the runner (atlas_page.py breadth)
EARTH_V4 = 'tiles/atlas/v4/ec1'  # Earth batch archives bBBBB/cCCCC/part-NNNNN.zip + index.json (issue #157); readers try it first
LAKE = 'lake/v1'               # Lake: Lake Michigan bathymetry, built in the browser
LEGACY = 'tiles/v1'            # Legacy: frozen tar packages; read by the installer only

NAMES = {CHICAGO: 'Chicago', EARTH: 'Earth', LAKE: 'Lake', LEGACY: 'Legacy'}


def commit_label(root, tiles):
    """Tile commit title: 'Generate <root>: <n> tile(s) <first six ids>[ ...]'. Readers parse it."""
    return f'Generate {root}: {len(tiles)} tile(s) ' + ', '.join(tiles[:6]) + (' ...' if len(tiles) > 6 else '')
