"""Inventory public full-density 3DEP surveys intersecting a plan's tiles.

The plan is frozen Chicagoland or an atlas page: both carry a frame CRS and
tiles with west/north/size in that frame. Survey names start with a state code
(IL_..., USGS_LPC_IL...), so the listing prefixes choose the states to inspect.

This inventories acquisition candidates, never claims their points are already
downloaded. Original EPT metadata and S3 listings remain in the control plane.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET

from pyproj import Transformer

from ept_buildings import overlaps
from regional_scans import frozen_get
from region_expansion import atomic


BUCKET = 'https://usgs-lidar-public.s3.amazonaws.com/'
CHICAGO_PREFIXES = ('IL_', 'USGS_LPC_IL', 'IN_', 'USGS_LPC_IN', 'WI_', 'USGS_LPC_WI')
MAX_LISTING_PAGES = 20  # 1,000 prefixes a page; the whole bucket holds a few thousand surveys

# Generous lon/lat boxes (west, south, east, north) of the conterminous states. A box may overlap its
# neighbours: the extra listing costs a few keyless requests, and a missed state would lose surveys.
STATE_BOXES = {
    'AL': (-88.6, 30.1, -84.8, 35.1), 'AZ': (-115.0, 31.2, -109.0, 37.1), 'AR': (-94.7, 32.9, -89.6, 36.6),
    'CA': (-124.5, 32.4, -114.1, 42.1), 'CO': (-109.1, 36.9, -102.0, 41.1), 'CT': (-73.8, 40.9, -71.7, 42.1),
    'DE': (-75.8, 38.4, -75.0, 39.9), 'FL': (-87.7, 24.4, -79.9, 31.0), 'GA': (-85.7, 30.3, -80.8, 35.1),
    'ID': (-117.3, 41.9, -111.0, 49.1), 'IL': (-91.6, 36.9, -87.0, 42.6), 'IN': (-88.1, 37.7, -84.7, 41.8),
    'IA': (-96.7, 40.3, -90.1, 43.6), 'KS': (-102.1, 36.9, -94.5, 40.1), 'KY': (-89.6, 36.4, -81.9, 39.2),
    'LA': (-94.1, 28.9, -88.8, 33.1), 'ME': (-71.1, 43.0, -66.9, 47.5), 'MD': (-79.5, 37.9, -75.0, 39.8),
    'MA': (-73.6, 41.2, -69.9, 42.9), 'MI': (-90.5, 41.6, -82.1, 48.3), 'MN': (-97.3, 43.4, -89.4, 49.4),
    'MS': (-91.7, 30.1, -88.1, 35.0), 'MO': (-95.8, 36.0, -89.1, 40.6), 'MT': (-116.1, 44.3, -104.0, 49.0),
    'NE': (-104.1, 40.0, -95.3, 43.0), 'NV': (-120.1, 35.0, -114.0, 42.0), 'NH': (-72.6, 42.7, -70.6, 45.3),
    'NJ': (-75.6, 38.9, -73.9, 41.4), 'NM': (-109.1, 31.3, -103.0, 37.0), 'NY': (-79.8, 40.5, -71.8, 45.1),
    'NC': (-84.3, 33.8, -75.5, 36.6), 'ND': (-104.1, 45.9, -96.5, 49.0), 'OH': (-84.8, 38.4, -80.5, 42.0),
    'OK': (-103.0, 33.6, -94.4, 37.0), 'OR': (-124.6, 41.9, -116.4, 46.3), 'PA': (-80.6, 39.7, -74.7, 42.3),
    'RI': (-71.9, 41.1, -71.1, 42.1), 'SC': (-83.4, 32.0, -78.5, 35.2), 'SD': (-104.1, 42.5, -96.4, 45.95),
    'TN': (-90.4, 34.9, -81.6, 36.7), 'TX': (-106.7, 25.8, -93.5, 36.5), 'UT': (-114.1, 37.0, -109.0, 42.0),
    'VT': (-73.5, 42.7, -71.5, 45.0), 'VA': (-83.7, 36.5, -75.2, 39.5), 'WA': (-124.8, 45.5, -116.9, 49.0),
    'WV': (-82.7, 37.2, -77.7, 40.7), 'WI': (-92.9, 42.4, -86.8, 47.1), 'WY': (-111.1, 40.9, -104.0, 45.1),
}


def plan_query(plan):
    """[xmin, ymin, xmax, ymax] in EPSG:3857 around every tile of the plan, whatever its frame CRS."""
    projection = Transformer.from_crs(plan['frame']['crs'], 3857, always_xy=True)
    tiles = plan['tiles']
    west=min(tile['west'] for tile in tiles); east=max(tile['west']+tile['size'] for tile in tiles)
    north=max(tile['north'] for tile in tiles); south=min(tile['north']-tile['size'] for tile in tiles)
    x,y=projection.transform([west,east]*2,[north,north,south,south])
    return [min(x),min(y),max(x),max(y)]


def state_prefixes(bounds):
    """Listing prefixes (ST_ and USGS_LPC_ST) of the conterminous states whose box overlaps a page's
    lon/lat bounds ({'west','south','east','north'}). Empty outside the listed states."""
    codes = sorted(code for code, (west, south, east, north) in STATE_BOXES.items()
                   if west < bounds['east'] and east > bounds['west']
                   and south < bounds['north'] and north > bounds['south'])
    return tuple(prefix for code in codes for prefix in (code+'_', 'USGS_LPC_'+code))


def list_projects(prefixes, destination):
    """Survey names under each prefix, following S3 continuation tokens (keyless, frozen per page)."""
    destination = Path(destination)
    ns = {'s': 'http://s3.amazonaws.com/doc/2006-03-01/'}
    projects = set()
    for prefix in prefixes:
        token = None
        for page in range(MAX_LISTING_PAGES):
            url = BUCKET+'?list-type=2&delimiter=/&prefix='+prefix
            if token is not None:
                url += '&continuation-token='+urllib.parse.quote(token, safe='')
            raw = frozen_get(url, destination/(prefix+('.xml' if page == 0 else f'.{page+1}.xml')))
            tree = ET.fromstring(raw)
            projects.update(e.text.rstrip('/') for e in tree.findall('s:CommonPrefixes/s:Prefix',ns))
            truncated = tree.findtext('s:IsTruncated', namespaces=ns)
            if truncated == 'false':
                break
            token = tree.findtext('s:NextContinuationToken', namespaces=ns)
            if truncated != 'true' or not token:
                raise ValueError('Truncated point-survey inventory')
        else:
            raise ValueError('Point-survey inventory exceeds listing page budget')
    return projects


def discover(plan, destination, prefixes=CHICAGO_PREFIXES):
    destination = Path(destination)
    projects = list_projects(prefixes, destination)
    query = plan_query(plan)
    def inspect(project):
        try:
            metadata = json.loads(frozen_get(BUCKET+project+'/ept.json',
                                           destination/'projects'/(project+'.json')))
        except urllib.error.HTTPError as error:
            if error.code == 404:  # a listed folder with no EPT index is not a survey
                return None
            raise
        if metadata['srs'].get('horizontal') != '3857':
            return None
        if not overlaps(metadata.get('boundsConforming',metadata['bounds']),query):
            return None
        years = re.findall(r'(?:19|20)\d{2}',project)
        shorthand = re.search(r'[_-](?:D|B)(\d{2})(?:_|$)',project)
        # Names often end in a LAS publication year: Cook_2017_LAS_2019
        # describes a 2017 acquisition, not a newer 2019 scene.
        year = min(map(int,years)) if years else (2000+int(shorthand[1]) if shorthand else None)
        return {'project':project,'year_from_project_name':year,'bounds':metadata.get('boundsConforming',metadata['bounds']),
            'points':metadata['points'],'source_metadata':str((destination/'projects'/(project+'.json')).resolve()),
            'source_metadata_year_is_not_exact_capture_date':True,'points_acquired':False}
    with ThreadPoolExecutor(max_workers=4) as executor:
        surveys = [item for item in executor.map(inspect,sorted(projects)) if item]
    record={'schema':'earthcraft-regional-full-density-point-inventory-v1','surveys':surveys,
        'selection':'All intersecting public full-density EPT surveys; paired-DTM vertical check before use',
        'license':'US Government Public Domain','registry':'https://registry.opendata.aws/usgs-lidar/',
        'points_acquired':False,'llm_used':False}
    atomic(destination/'catalog.json',json.dumps(record,indent=2).encode())
    return record


def candidates(tile,frame,catalog):
    project=Transformer.from_crs(frame['crs'],3857,always_xy=True)
    x,y=project.transform([tile['west'],tile['west']+tile['size']]*2,
        [tile['north'],tile['north'],tile['north']-tile['size'],tile['north']-tile['size']])
    query=[min(x),min(y),max(x),max(y)]
    return sorted([survey for survey in catalog['surveys'] if overlaps(survey['bounds'],query)],
        key=lambda survey: (-(survey['year_from_project_name'] or 0),survey['project']))


def coverage(plan, catalog):
    """Upgrade lane per tile: 'lidar' where a survey's bounds cover it (newest first), else 'overture'.

    Bounds are only a candidate test: ept_surfaces.select still requires returns inside the tile,
    and a tile whose crop fails keeps its LQ build."""
    tiles = {}
    for tile in plan['tiles']:
        surveys = [survey['project'] for survey in candidates(tile, plan['frame'], catalog)]
        tiles[tile['id']] = {'lane': 'lidar' if surveys else 'overture', 'surveys': surveys}
    lidar = sum(entry['lane'] == 'lidar' for entry in tiles.values())
    return {'schema': 'earthcraft-point-survey-coverage-v1', 'tiles': tiles,
            'lidar_candidate_tiles': lidar, 'overture_tiles': len(tiles)-lidar,
            'test': 'EPSG:3857 survey bounds against the tile corners; not proof of returns in the tile',
            'points_acquired': False}


def survey_control(plan, control, bounds):
    """Atlas control plane: point-surveys/catalog.json and coverage.json under `control`, for the states
    whose boxes overlap `bounds`. Returns the summary, or None where no listed state reaches.

    Nothing here is tile output or published; the upgrade lane reads these files from the control dir."""
    prefixes = state_prefixes(bounds)
    if not prefixes:
        return None
    destination = Path(control)/'point-surveys'
    catalog = discover(plan, destination, prefixes)
    report = coverage(plan, catalog)
    atomic(destination/'coverage.json', json.dumps(report, indent=2).encode())
    return {'prefixes': list(prefixes), 'surveys': len(catalog['surveys']),
            'lidar_candidate_tiles': report['lidar_candidate_tiles'], 'overture_tiles': report['overture_tiles']}


COVERAGE_SCHEMA = 'earthcraft-point-survey-coverage-v1'
LANES = ('lidar', 'overture')


def upgrade_lanes(control):
    """Per-tile upgrade lane read back from `control`/point-surveys/coverage.json: {tile id: 'lidar' | 'overture'}.

    A missing, unreadable or foreign file gives {}, so every tile keeps its LQ build. An unknown lane is dropped."""
    try:
        report = json.loads((Path(control)/'point-surveys'/'coverage.json').read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(report, dict) or report.get('schema') != COVERAGE_SCHEMA:
        return {}
    tiles = report.get('tiles') if isinstance(report.get('tiles'), dict) else {}
    return {tile_id: entry['lane'] for tile_id, entry in tiles.items()
            if isinstance(entry, dict) and entry.get('lane') in LANES}
