"""A full dataset rolls over to a new shard; readers and the monitor find files across shards."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hf_store as hs  # noqa: E402
import monitor  # noqa: E402
from regional_fixtures import FakeHub, FakeOpener, REPO, make_ctx  # noqa: E402

SHARD2 = f'{REPO}-shard-2'
SHARD3 = f'{REPO}-shard-3'


class FullError(Exception):
    """What huggingface_hub raises when a commit would pass the Hub's file-count limit (2026-12-09)."""

    def __init__(self, existing, adding):
        super().__init__(f'422 Client Error: Unprocessable Entity. This upload would add {adding} files to a '
                         f'repository that already contains {existing} files, over the limit of 1000000 files.')


class ShardHub(FakeHub):
    """FakeHub with repo_exists/create_repo and a per-repository file limit."""

    def __init__(self, limit):
        super().__init__()
        self.limit, self.created = limit, []

    def exists(self, repo):
        return repo in self.repos

    def create(self, repo, private=False):
        self.created.append((repo, private))
        if repo not in self.repos:  # the Hub opens a repository with its default .gitattributes
            self.add_repo(repo, {'.gitattributes': b'*.zip filter=lfs diff=lfs merge=lfs -text\n'}, private=private)

    def commit(self, repo, items, message, revision=None, create_pr=False, parent_commit=None):
        files = {path for path in self.repos[repo]['files'] if path != '.gitattributes'}
        adding = sum(1 for item in items if item.path_in_repo not in files and item.path_in_repo != '.gitattributes')
        if len(files) + adding > self.limit:
            raise FullError(len(files), adding)
        return super().commit(repo, items, message, revision, parent_commit)


class ShardNamesTests(unittest.TestCase):
    def test_names_round_trip(self):
        self.assertEqual(hs.shard_repo(REPO, 1), REPO)
        self.assertEqual(hs.shard_repo(REPO, 2), SHARD2)
        self.assertEqual(hs.shard_number(REPO, REPO), 1)
        self.assertEqual(hs.shard_number(REPO, SHARD3), 3)
        for other in (f'{REPO}-minecraft-world', f'{REPO}-shard-x', f'{REPO}-shard-1', 'someone/earthcraft'):
            with self.assertRaises(ValueError):
                hs.shard_number(REPO, other)

    def test_discovery_stops_at_the_first_missing_shard(self):
        present = {REPO, SHARD2, f'{REPO}-shard-4'}
        self.assertEqual(hs.discover_shards(REPO, present.__contains__), [REPO, SHARD2])

    def test_only_the_file_limit_counts_as_full(self):
        self.assertTrue(hs.repo_full(FullError(999986, 120)))
        self.assertFalse(hs.repo_full(RuntimeError('422 Client Error: bad path')))


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.hub = ShardHub(limit=4)
        self.hub.add_repo(REPO, {f'old/{i}.txt': b'x' for i in range(3)})
        self.ctx = make_ctx(self.root / 'scratch', self.hub, batch_files=2)
        self.ctx.shards = True

    def tearDown(self):
        self.tmp.cleanup()

    def items(self, count, prefix='tiles/atlas/v3/ec2/x327/z-655'):
        result = []
        for index in range(count):
            path = self.root / 'owned' / f'{prefix.replace("/", "_")}-{index}.bin'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'\0' + bytes([index]) * 64)
            digest = hs.hash_file(path)
            result.append({'path': f'{prefix}/{index}_0/tile.json', 'local': str(path),
                           'sha256': digest.sha256, 'bytes': digest.size})
        return result

    def test_a_full_dataset_rolls_over_to_a_new_public_shard(self):
        items = self.items(3)
        result = hs.push_batch(self.ctx, items, 'Generate tiles/v2: 3 tile(s)')
        self.assertEqual(result['repo'], SHARD2)
        self.assertEqual(self.hub.created, [(SHARD2, False)], 'same visibility as the dataset')
        shard = self.hub.repos[SHARD2]['files']
        self.assertIn('README.md', shard)
        self.assertIn('*.mcp filter=lfs', shard['.gitattributes'].decode(), 'a new shard starts with the LFS rules')
        card = shard['README.md'].decode()
        self.assertIn(f'continues [{REPO}]', card)
        self.assertIn('ODbL', card)
        for item in items:
            self.assertIn(item['path'], shard)
            self.assertNotIn(item['path'], self.hub.repos[REPO]['files'])
        self.assertEqual(len(self.hub.repos[REPO]['files']), 3, 'nothing written to or deleted from the full dataset')
        rolled = [e for e in self.ctx.events if e.get('event') == 'shard_rolled']
        self.assertEqual(rolled[0]['full'], REPO)
        self.assertEqual(rolled[0]['repo'], SHARD2)
        self.assertTrue(any(e.get('event') == 'shard_created' for e in self.ctx.events))

    def test_writes_go_to_the_newest_existing_shard(self):
        self.hub.add_repo(SHARD2, {'README.md': b'card'})
        result = hs.push_batch(self.ctx, self.items(1), 'Generate tiles/v2: 1 tile(s)')
        self.assertEqual(result['repo'], SHARD2)
        self.assertEqual(self.hub.created, [])

    def test_a_full_shard_opens_the_next_one(self):
        self.hub.add_repo(SHARD2, {f's/{i}': b'y' for i in range(4)})
        result = hs.push_batch(self.ctx, self.items(1), 'x')
        self.assertEqual(result['repo'], SHARD3)
        self.assertEqual([repo for repo, _ in self.hub.created], [SHARD3])

    def test_push_files_rolls_over_too(self):
        src = self.root / 'ledger'
        src.mkdir()
        (src / 'ledger.json').write_text('{}')
        (src / 'plan.json').write_text('{}')
        self.hub.add_repo(REPO, {f'old/{i}.txt': b'x' for i in range(4)})
        result = hs.push_files(self.ctx, src, 'tiles/atlas/v3/ec2')
        self.assertEqual(result['repo'], SHARD2)
        self.assertIn('tiles/atlas/v3/ec2/ledger.json', self.hub.repos[SHARD2]['files'])

    def test_without_shards_a_full_dataset_still_fails(self):
        self.ctx.shards = False
        with self.assertRaises(FullError):
            hs.push_batch(self.ctx, self.items(3), 'x')
        self.assertNotIn(SHARD2, self.hub.repos)

    def test_pull_requests_never_roll_over(self):
        with self.assertRaises(FullError):
            hs.push_batch(self.ctx, self.items(3), 'x', create_pr=True)
        self.assertNotIn(SHARD2, self.hub.repos)

    def test_the_cli_turns_shards_on_for_uploads_only(self):
        manifest = self.root / 'batch.json'
        manifest.write_text(json.dumps({'schema': hs.BATCH_SCHEMA, 'label': 'Generate tiles/v2', 'items': self.items(3)}))
        scratch = self.root / 'cli-scratch'
        with mock.patch.dict('os.environ', {}, clear=False), mock.patch('builtins.print'):
            code = hs.main(['--scratch', str(scratch), '--min-free', '0', '--attempts', '1',
                            'push-batch', '--manifest', str(manifest)], hub_factory=lambda: self.hub)
        self.assertEqual(code, 0)
        self.assertEqual(len([p for p in self.hub.repos[SHARD2]['files'] if p.endswith('tile.json')]), 3)


class MultiOpener:
    """urlopen() over several FakeHub repositories, each served by its own FakeOpener."""

    def __init__(self, hub):
        self.openers = [FakeOpener(hub, repo) for repo in hub.repos]
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request.full_url)
        for opener in self.openers:
            if f'/datasets/{opener.repo}/' in request.full_url:
                return opener(request, timeout)
        raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.hub = FakeHub()
        self.hub.add_repo(REPO, {'tiles/atlas/v3/ec2/ledger.json': b'{"old": 1}', 'tiles/a/tile.json': b'A'})
        self.hub.add_repo(SHARD2, {'tiles/atlas/v3/ec2/ledger.json': b'{"new": 2}', 'tiles/b/tile.json': b'B'})
        self.opener = MultiOpener(self.hub)
        self.reader = hs.DatasetReader(REPO, opener=self.opener, token='',
                                       retry=hs.Retry(attempts=2, sleep=lambda _s: None))

    def test_paths_are_found_in_the_newest_shard_that_has_them(self):
        self.assertEqual(self.reader.repos(), [REPO, SHARD2])
        info = self.reader.info(['tiles/atlas/v3/ec2/ledger.json', 'tiles/a/tile.json', 'tiles/b/tile.json',
                                 'tiles/c/tile.json'])
        self.assertEqual(info['tiles/atlas/v3/ec2/ledger.json'].repo, SHARD2)
        self.assertEqual(info['tiles/a/tile.json'].repo, REPO)
        self.assertEqual(info['tiles/b/tile.json'].repo, SHARD2)
        self.assertNotIn('tiles/c/tile.json', info)

    def test_reads_and_downloads_come_from_the_shard_that_holds_the_file(self):
        self.assertEqual(json.loads(self.reader.read('tiles/atlas/v3/ec2/ledger.json')), {'new': 2})
        self.assertEqual(self.reader.read('tiles/a/tile.json'), b'A')
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'b.json'
            self.reader.download('tiles/b/tile.json', target)
            self.assertEqual(target.read_bytes(), b'B')

    def test_a_pinned_commit_reads_the_dataset_itself(self):
        sha = self.hub.repos[REPO]['sha']
        info = self.reader.info(['tiles/atlas/v3/ec2/ledger.json', 'tiles/b/tile.json'], sha)
        self.assertEqual(set(info), {'tiles/atlas/v3/ec2/ledger.json'})
        self.assertEqual(json.loads(self.reader.read('tiles/atlas/v3/ec2/ledger.json', revision=sha)), {'old': 1})

    def test_the_shard_list_is_looked_up_once(self):
        self.reader.info(['tiles/a/tile.json'])
        self.reader.info(['tiles/b/tile.json'])
        probes = [url for url in self.opener.requests if '/revision/main' in url]
        self.assertEqual(len(probes), 2, 'shard-2 found, shard-3 missing, then cached')

    def test_a_commit_between_the_listing_and_the_download_is_read_again(self):
        files, stream, changed = self.hub.repos[SHARD2]['files'], self.reader._stream, []

        def commit_first(path, *args):
            if not changed:
                changed.append(True)
                files[path] = b'{"new": 33}'
            return stream(path, *args)
        with mock.patch.object(self.reader, '_stream', commit_first):
            self.assertEqual(self.reader.read('tiles/atlas/v3/ec2/ledger.json'), b'{"new": 33}')
        stale = self.reader.info(['tiles/b/tile.json'])['tiles/b/tile.json']
        files['tiles/b/tile.json'] = b'BB'
        with self.assertRaises(hs.VerificationError):   # a listing the caller holds is still binding
            self.reader.read('tiles/b/tile.json', expected=stale)

    def test_shards_off_reads_one_dataset(self):
        reader = hs.DatasetReader(REPO, opener=self.opener, token='', shards=False,
                                  retry=hs.Retry(attempts=2, sleep=lambda _s: None))
        self.assertEqual(reader.repos(), [REPO])
        self.assertEqual(json.loads(reader.read('tiles/atlas/v3/ec2/ledger.json')), {'old': 1})


class AttributesFullError(Exception):
    """What the Hub answers once .gitattributes passes 10 MiB (shard 3, 2026-12-21)."""

    def __init__(self):
        super().__init__('Bad request for commit endpoint: Your push was rejected because it contains files larger '
                         'than 10 MiB. Offending files: - .gitattributes (ref: refs/heads/main)')


class AttributesHub(ShardHub):
    """Refuses commits while .gitattributes holds one-file LFS lines."""

    def commit(self, repo, items, message, revision=None, create_pr=False):
        current = self.repos[repo]['files'].get('.gitattributes', b'').decode()
        if any(item.path_in_repo == '.gitattributes' for item in items):
            return super().commit(repo, items, message, revision)
        if '/r.' in current:
            raise AttributesFullError()
        return super().commit(repo, items, message, revision)


DEFAULT = '*.zip filter=lfs diff=lfs merge=lfs -text\n# Image files\n*.png filter=lfs diff=lfs merge=lfs -text\n'


class AttributesTests(unittest.TestCase):
    def test_compaction_keeps_rules_it_does_not_cover(self):
        text = (DEFAULT + 'tiles/atlas/v3/ec2/b1/c1/0_0/region/r.0.0.mcp filter=lfs diff=lfs merge=lfs -text\n'
                'tiles/v2/1_1/world.sqlite filter=lfs diff=lfs merge=lfs -text\n'
                'tiles/v2/1_1/big.json filter=lfs diff=lfs merge=lfs -text\n')
        after = hs.compact_gitattributes(text)
        self.assertEqual(after.splitlines(), ['*.zip filter=lfs diff=lfs merge=lfs -text', '# Image files',
                                              '*.png filter=lfs diff=lfs merge=lfs -text',
                                              'tiles/v2/1_1/big.json filter=lfs diff=lfs merge=lfs -text',
                                              '*.mcp filter=lfs diff=lfs merge=lfs -text',
                                              '*.sqlite filter=lfs diff=lfs merge=lfs -text'])
        self.assertEqual(hs.compact_gitattributes(after), after)

    def test_a_refused_gitattributes_is_compacted_and_the_commit_retried(self):
        self.assertTrue(hs.attributes_full(AttributesFullError()))
        self.assertFalse(hs.attributes_full(FullError(999986, 120)))
        with tempfile.TemporaryDirectory() as tmp:
            hub = AttributesHub(limit=100)
            bloated = DEFAULT + ''.join(f'tiles/x/{i}/r.0.0.mcp filter=lfs diff=lfs merge=lfs -text\n'
                                        for i in range(50))
            hub.add_repo(REPO, {'.gitattributes': bloated.encode()})
            ctx = make_ctx(Path(tmp) / 'scratch', hub)
            local = Path(tmp) / 'tile.json'
            local.write_text('{}')
            digest = hs.hash_file(local)
            hs.push_batch(ctx, [{'path': 'tiles/x/1/tile.json', 'local': str(local), 'sha256': digest.sha256,
                                 'bytes': digest.size}], 'x')
            files = hub.repos[REPO]['files']
            self.assertIn('tiles/x/1/tile.json', files)
            self.assertEqual(files['.gitattributes'].decode(), hs.compact_gitattributes(DEFAULT))
            done = [e for e in ctx.events if e.get('event') == 'attributes_compacted']
            self.assertEqual(len(done), 1)
            self.assertGreater(done[0]['before_bytes'], done[0]['after_bytes'])


class MonitorShardTests(unittest.TestCase):
    def test_the_newest_shard_with_a_tile_commit_wins(self):
        commits = {
            f'{monitor.HF_DATASET}-shard-2': [{'title': f'Open shard 2 of {monitor.HF_DATASET} [hf_store]'}],
            monitor.HF_DATASET: [{'title': 'Generate tiles/v2: 8 tile(s)', 'id': 'old-layer'},
                                 {'title': 'Generate tiles/atlas/v3/ec2/x1/z1201: 8 tile(s)', 'id': 'base'}],
        }
        def fetch(url, headers=None):
            return next(value for repo, value in commits.items() if f'/datasets/{repo}/commits' in url)
        with mock.patch.object(monitor, 'dataset_repos', return_value=list(commits)), \
                mock.patch.object(monitor, 'fetch_json', side_effect=fetch):
            repo, commit, error = monitor.newest_tile_commit()
        self.assertEqual((repo, commit['id'], error), (monitor.HF_DATASET, 'base', None))
        commits[f'{monitor.HF_DATASET}-shard-2'].insert(0, {'title': 'Generate tiles/atlas/v3/ec2/x2/z1201: 1 tile(s)', 'id': 'new'})
        with mock.patch.object(monitor, 'dataset_repos', return_value=list(commits)), \
                mock.patch.object(monitor, 'fetch_json', side_effect=fetch):
            repo, commit, _ = monitor.newest_tile_commit()
        self.assertEqual((repo, commit['id']), (f'{monitor.HF_DATASET}-shard-2', 'new'))

    def test_shards_are_listed_newest_first(self):
        live = {f'{monitor.HF_DATASET}-shard-2', f'{monitor.HF_DATASET}-shard-3'}
        def fetch_url(url, headers=None):
            return (200, '{}') if url.rsplit('/datasets/', 1)[1] in live else (404, None)
        with mock.patch.object(monitor, 'fetch_url', side_effect=fetch_url):
            self.assertEqual(monitor.dataset_repos(), [f'{monitor.HF_DATASET}-shard-3',
                                                       f'{monitor.HF_DATASET}-shard-2', monitor.HF_DATASET])


if __name__ == '__main__':
    unittest.main()
