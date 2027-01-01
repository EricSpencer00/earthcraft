"""Offline checks for the fixed Earthcraft write target and atlas wrapper boundary."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_page  # noqa: E402
import hf_store as hs  # noqa: E402
from regional_fixtures import FakeHub, REPO, make_ctx  # noqa: E402


class FixedWritePolicyTests(unittest.TestCase):
    def test_default_cli_push_batch_resolves_base_alias_to_shard5(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hub = FakeHub()
            hub.add_repo(REPO, {'README.md': b'base'})
            hub.add_repo(hs.CURRENT_WRITE_REPO, {'README.md': b'current'})
            local = root / 'tile.json'
            local.write_text('{}')
            digest = hs.hash_file(local)
            manifest = root / 'batch.json'
            manifest.write_text(hs.canonical_json({'schema': hs.BATCH_SCHEMA, 'label': 'fixed', 'items': [{
                'path': 'tiles/v2/0_0/tile.json', 'local': str(local),
                'sha256': digest.sha256, 'bytes': digest.size}]}).decode())
            with mock.patch('builtins.print'):
                code = hs.main(['--scratch', str(root / 'scratch'), '--min-free', '0', '--attempts', '1',
                                'push-batch', '--manifest', str(manifest)], hub_factory=lambda: hub)
            self.assertEqual(code, 0)
            self.assertIn('tiles/v2/0_0/tile.json', hub.repos[hs.CURRENT_WRITE_REPO]['files'])
            self.assertNotIn('tiles/v2/0_0/tile.json', hub.repos[REPO]['files'])

    def test_atlas_wrapper_keeps_base_repo_argument_and_delegates_to_hf_store(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = SimpleNamespace(returncode=0, stdout='ok\n', stderr='')
            with mock.patch.object(atlas_page.subprocess, 'run', return_value=result) as run:
                output = atlas_page.publish(root / 'staging', 'tiles/atlas/v3/ec1/b0001/c0001',
                                           repo=hs.DEFAULT_REPO, scratch=root / 'hf', python='/python', min_free='0')
            self.assertEqual(output, 'ok\n')
            command = run.call_args.args[0]
            self.assertEqual(command[command.index('--repo') + 1], hs.DEFAULT_REPO)
            self.assertIn('push-files', command)
            self.assertEqual(command[command.index('--dest') + 1], 'tiles/atlas/v3/ec1/b0001/c0001')
            self.assertNotIn(hs.CURRENT_WRITE_REPO, command)

    def test_store_client_does_not_change_an_unrelated_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = 'EricSpencer00/earthcraft-test'
            hub = FakeHub()
            hub.add_repo(repo, {})
            local = root / 'owned.bin'
            local.write_bytes(b'x')
            digest = hs.hash_file(local)
            ctx = make_ctx(root / 'scratch', hub)
            ctx.repo = repo
            result = hs.StoreClient(ctx=ctx).push([{
                'path': 'a', 'local': str(local), 'sha256': digest.sha256, 'bytes': digest.size}], 'generic')
            self.assertEqual(result['repo'], repo)
            self.assertIn('a', hub.repos[repo]['files'])
            self.assertNotIn(hs.CURRENT_WRITE_REPO, hub.repos)


if __name__ == '__main__':
    unittest.main()
