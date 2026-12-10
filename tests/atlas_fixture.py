"""Write tests/fixtures/atlas/points.json: pyproj's answers for dashboard/atlas.mjs to match.

  PYTHONPATH=scripts python tests/atlas_fixture.py          rewrite the fixture
  tests/test_atlas_fixture.py checks the committed file still matches global_projection.py.
"""
import json
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import global_projection as atlas  # noqa: E402
from atlas_page import TILE_M, page_root  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'atlas' / 'points.json'
# Named places, then seeded random points; latitudes stop short of the polar caps (aeqd charts).
NAMED = [('San Francisco', -122.4194, 37.7749), ('Chicago', -87.6298, 41.8781), ('Paris', 2.3522, 48.8566),
         ('Tokyo', 139.6917, 35.6895), ('Sydney', 151.2093, -33.8688), ('Quito', -78.4678, -0.1807),
         ('Reykjavik', -21.9426, 64.1466), ('Antimeridian', 179.9999, -16.5), ('Antimeridian west', -179.9999, 65.0),
         ('Greenwich equator', 0.0, 0.0), ('Svalbard', 15.6356, 78.2232), ('Ushuaia', -68.3030, -54.8019)]


def point(name, lon, lat):
    address = atlas.address_for(lon, lat)
    local = atlas.page_coordinates(lon, lat, address)
    tx, tz = math.floor(local['x'] / TILE_M), math.floor(local['z'] / TILE_M)
    return {'name': name, 'lonlat': [lon, lat], 'page': address.id, 'root': page_root(address),
            'band': address.band, 'column': address.column, 'x': local['x'], 'z': local['z'], 'tile': f'{tx}_{tz}',
            'envelope': atlas.page_generation_envelope(address), 'bounds': atlas.page_geographic_bounds(address)}


def points():
    rng = random.Random(20261210)
    rows = [point(*named) for named in NAMED]
    for index in range(150):
        rows.append(point(f'random {index}', rng.uniform(-180, 180), rng.uniform(-89.5, 89.5)))
    return {'band_count': atlas.BAND_COUNT, 'proj_version': atlas.PROJ_VERSION, 'points': rows}


if __name__ == '__main__':
    FIXTURE.write_text(json.dumps(points(), sort_keys=True, separators=(',', ':')) + '\n')
    print(FIXTURE)
