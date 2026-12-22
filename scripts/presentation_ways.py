"""Display estimates for mapped buildings and roads that carry no measured height or width."""
import math

from osm_json_to_kml import building_tag, metres


def presentation_ways(ways):
    """Keep observations untouched; annotate deterministic display estimates."""
    result, estimates = [], []
    widths = {'motorway': 12, 'trunk': 10, 'primary': 9, 'secondary': 8,
              'tertiary': 7, 'residential': 6, 'unclassified': 6,
              'service': 4, 'living_street': 4, 'footway': 2,
              'pedestrian': 3, 'path': 2, 'cycleway': 2, 'steps': 2, 'track': 3}
    for original in ways:
        way = dict(original, tags=dict(original['tags']))
        tags, derived = way['tags'], {}
        if building_tag(tags) and not metres(tags.get('height', '')):
            try:
                levels = float(tags.get('building:levels', ''))
            except ValueError:
                levels = None
            if levels is not None and math.isfinite(levels) and 0 < levels <= 100:
                height, reason = levels*3, 'mapped levels times presentation assumption of 3 m per level'
            else:
                height = 3 if tags.get('building') in ('garage', 'garages', 'shed') else 6
                reason = 'deterministic presentation height; no measured height available'
            tags['height'] = str(height)
            derived['height'] = {'metres': height, 'reason': reason, 'measured': False}
        road = tags.get('highway')
        if road in widths and not metres(tags.get('width', '')):
            tags['width'] = str(widths[road])
            derived['width'] = {'metres': widths[road], 'reason': 'road-class presentation width', 'measured': False}
        if derived:
            estimates.append({'osm_way': way['id'], 'derived_attributes': derived})
        result.append(way)
    return result, estimates
