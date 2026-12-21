"""One name per dataset root: the Python and browser registries agree, and nothing hard-codes a root."""
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import layers  # noqa: E402


class LayerTests(unittest.TestCase):
    def test_browser_registry_matches(self):
        js = (ROOT / 'dashboard' / 'layers.mjs').read_text()
        for name in ('CHICAGO', 'EARTH', 'EARTH_V4', 'LAKE', 'LEGACY'):
            self.assertIn(f"export const {name}='{getattr(layers, name)}';", js)

    def test_commit_title_round_trips(self):
        js = (ROOT / 'dashboard' / 'layers.mjs').read_text()
        pattern = re.search(r'export const COMMIT=/(.+)/;', js).group(1).replace('\\/', '/')
        self.assertIsNone(re.match(pattern, layers.commit_label(layers.CHICAGO, ['1_2'])), 'the site reads atlas tiles only')
        for root in (f'{layers.EARTH}/b0885/c0544',):
            tiles = [f'{i}_2' for i in range(8)]
            m = re.match(pattern, layers.commit_label(root, tiles) + ': batch 1 (40 files) [hf_store]')
            self.assertEqual((m.group(1), m.group(2)), (root, '8'))
            self.assertTrue(m.group(3).endswith(' ...'))

    def test_roots_are_named_in_one_place(self):
        """Code reads roots from scripts/layers.py or dashboard/layers.mjs, not string literals."""
        files = ['dashboard/app.js', 'dashboard/atlas.mjs', 'dashboard/atlas-lookup.mjs', 'dashboard/chunk-viewer.mjs',
                 'dashboard/pipeline.mjs', 'gateway/src/gateway.mjs', 'scripts/monitor.py', 'scripts/atlas_page.py']
        literal = re.compile(r"""['"`](tiles/v2|tiles/atlas/v3/ec1|lake/v1)[/'"`]""")
        for path in files:
            for number, line in enumerate((ROOT / path).read_text().splitlines(), 1):
                if line.lstrip().startswith(('//', '#')):
                    continue
                self.assertIsNone(literal.search(line), f'{path}:{number} hard-codes a root: {line.strip()}')


if __name__ == '__main__':
    unittest.main()
