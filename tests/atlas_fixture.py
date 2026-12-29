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
# Named places, then seeded random points; latitudes stop short of the poles.
NAMED = [('San Francisco', -122.4194, 37.7749), ('Chicago', -87.6298, 41.8781), ('Paris', 2.3522, 48.8566),
         ('Tokyo', 139.6917, 35.6895), ('Sydney', 151.2093, -33.8688), ('Quito', -78.4678, -0.1807),
         ('Reykjavik', -21.9426, 64.1466), ('Antimeridian', 179.9999, -16.5), ('Antimeridian west', -179.9999, 65.0),
         ('Greenwich equator', 0.0, 0.0), ('Svalbard', 15.6356, 78.2232), ('Ushuaia', -68.3030, -54.8019),
         ('Suez west bank', 32.30, 30.70), ('Suez east bank', 32.40, 30.70), ('Panama City', -79.52, 8.98),
         ('Panama canal west', -79.95, 9.10), ('Singapore', 103.8198, 1.3521), ('Batam', 104.03, 1.13),
         ('Gibraltar', -5.35, 36.14), ('Ceuta', -5.32, 35.89), ('McMurdo', 166.67, -77.85), ('Vostok', 106.8, -78.46)]


def point(name, lon, lat):
    address = atlas.address_for(lon, lat)
    x, z = atlas.block_at(lon, lat)
    tx, tz = math.floor(x / TILE_M), math.floor(z / TILE_M)
    return {'name': name, 'lonlat': [lon, lat], 'page': address.id, 'root': page_root(address),
            'lobe': atlas.lobe_of(lon, lat), 'x': x, 'z': z, 'tile': f'{tx}_{tz}'}


def points():
    rng = random.Random(20261210)
    rows = [point(*named) for named in NAMED]
    for index in range(150):
        rows.append(point(f'random {index}', rng.uniform(-180, 180), rng.uniform(-89.5, 89.5)))
    grid = {'lobes': atlas.LOBES, 'cuts': atlas.CUTS, 'outlines': {name: atlas.outline(name) for name in atlas.LOBES}}
    return {'grid': grid, 'proj_version': atlas.PROJ_VERSION, 'points': rows}


if __name__ == '__main__':
    FIXTURE.write_text(json.dumps(points(), sort_keys=True, separators=(',', ':')) + '\n')
    print(FIXTURE)
