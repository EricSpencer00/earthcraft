"""Every function in scripts/ is reached from something that runs. Code nothing calls does not land."""
import ast
from collections import defaultdict
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
# What starts a script: workflows, the host scripts, the site's tile worker, or a person following the docs.
ENTRIES = ('atlas_page', 'browser_build', 'client_jar', 'contribution_build', 'cook_assessor_index',
           'hf_install', 'hf_store', 'monitor',
           'public_tree_check', 'regional_generate', 'regional_supervisor', 'site_cache', 'world_templates',
           'clean_templates', 'detail_apply', 'detail_points', 'detail_render', 'osm_json_to_kml', 'overture_ways',
           'photo_layer')
# Known gaps, each a row in docs/LEDGER.md. Remove a name when its gap closes; never add one to land dead code.
KNOWN = {'atlas_layers', 'atlas_glo30.read_points', 'atlas_pack.find_part', 'atlas_pack.pack_tiles',
         'global_projection.main', 'global_projection.atlas_summary', 'global_projection.geographic_coordinates',
         'global_projection.rebase_coordinates', 'global_projection.transpose_position'}


def unreached():
    trees = {path.stem: ast.parse(path.read_text()) for path in SCRIPTS.glob('*.py')}
    defs = {name: {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            for name, tree in trees.items()}
    by_name = defaultdict(set)
    for module, names in defs.items():
        for name in set(names) - {'main'}:
            by_name[name].add((module, name))

    def uses(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Import):
                yield from ((a.name, '') for a in n.names if a.name in trees)
            elif isinstance(n, ast.ImportFrom) and n.module in trees:
                yield n.module, ''
                yield from ((n.module, a.name) for a in n.names if a.asname)
            elif isinstance(n, (ast.Name, ast.Attribute)):  # any function so named: loose, so never a false alarm
                yield from by_name[n.id if isinstance(n, ast.Name) else n.attr]
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.endswith('.py'):
                yield Path(n.value).stem, 'main'

    seen, queue = set(), [(name, '') for name in ENTRIES]
    queue += [(name, f) for name in ENTRIES for f in defs[name] if name in ('browser_build', 'regional_supervisor')]
    queue += [(name, 'main') for name in ENTRIES]
    while queue:
        module, name = key = queue.pop()
        if key in seen or module not in trees or (name and name not in defs[module]):
            continue
        seen.add(key)
        if name:
            queue += [(module, ''), *uses(defs[module][name])]
        else:
            for n in trees[module].body:
                if not isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    queue += uses(n)
    loaded = {module for module, _ in seen}
    return ({m for m in trees if m not in loaded} |
            {f'{m}.{f}' for m in loaded for f in defs[m] if (m, f) not in seen})


class ReachTests(unittest.TestCase):
    def test_every_function_is_reached(self):
        self.maxDiff = None
        self.assertEqual(sorted(unreached() - KNOWN), [])

    def test_known_gaps_are_still_gaps(self):
        self.maxDiff = None
        self.assertEqual(sorted(KNOWN - unreached()), [])


if __name__ == '__main__':
    unittest.main()
