"""scripts/atlas_host.sh keeps building through a hang, a failing pass and a broken commit on main."""
import json
import os
import signal
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1] / 'scripts' / 'atlas_host.sh'
# Stands in for .venv/bin/python: runs -c for real, and logs or fakes each atlas_page.py command.
PYTHON = '''#!/usr/bin/env bash
case "$*" in
  *"-c "*) exec python3 "$@" ;;
  *"-m pip"*) exit 0 ;;
  *breadth-pick*) echo '["ec1/b0001/c0001"]' ;;
  *" lane"*) cat lane ;;
  *breadth-index*) echo index >> log ;;
  *"breadth --page"*) echo breadth >> log
    while [ $# -gt 0 ]; do [ "$1" = --record ] && echo '{}' > "$2"; shift; done; . ./behave ;;
esac
'''


class AtlasHostTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.box, origin = self.root / 'box', self.root / 'origin'
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
        for role in ('AUTHOR', 'COMMITTER'):
            env |= {f'GIT_{role}_NAME': 't', f'GIT_{role}_EMAIL': 't@example.org'}
        self.env = {**env, 'EARTHCRAFT_PYTHON': str(self.root / 'python'), 'EARTHCRAFT_HOST_MINUTE': '1'}
        (self.root / 'python').write_text(PYTHON)
        (self.root / 'python').chmod(0o755)
        self.git('init', '-q', '-b', 'main', str(origin), cwd=self.root)
        (origin / 'scripts').mkdir()
        shutil.copy(HOST, origin / 'scripts/atlas_host.sh')
        self.origin = origin
        self.release('exit 0')
        self.git('clone', '-q', str(origin), str(self.box), cwd=self.root)
        (self.box / 'behave').write_text('exit 0')

    def git(self, *args, cwd):
        return subprocess.run(['git', *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def release(self, runner):
        path = self.origin / 'scripts/atlas_runner.sh'
        path.write_text(f'#!/usr/bin/env bash\necho "front $(git rev-parse HEAD)" >> log\n{runner}\n')
        path.chmod(0o755)
        self.git('add', '-A', cwd=self.origin)
        self.git('commit', '-qm', 'x', cwd=self.origin)
        return self.git('rev-parse', 'HEAD', cwd=self.origin)

    def start(self, *args):
        process = subprocess.Popen(['bash', 'scripts/atlas_host.sh', *args], cwd=self.box, env=self.env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(process.kill)
        return process

    def bounded(self, *args):
        process = self.start(*args)
        out, _ = process.communicate(timeout=90)
        return process.returncode, [json.loads(line) for line in out.splitlines() if line.startswith('{"event"')]

    def log(self):
        path = self.box / 'log'
        return path.read_text().splitlines() if path.exists() else []

    def until(self, ready, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return
            time.sleep(.2)
        self.fail(f'gave up waiting; log: {self.log()}')

    def test_a_bounded_run_builds_indexes_and_reports(self):
        code, events = self.bounded('past', '14')
        self.assertEqual(code, 0)
        self.assertEqual(self.log()[:2], ['breadth', 'index'])
        self.assertEqual((events[-1]['event'], events[-1]['failed_passes']), ('atlas_host_done', 0))
        self.assertGreater(events[-1]['passes'], 0)

    def test_failing_passes_are_tried_again_indexed_and_reported(self):
        (self.box / 'behave').write_text('exit 1')
        code, events = self.bounded('past', '18')
        self.assertEqual(code, 1)
        self.assertGreater(events[-1]['failed_passes'], 1)
        self.assertEqual(self.log()[:2], ['breadth', 'index'], 'what the pass recorded is kept')

    def test_a_hung_pass_is_killed_with_its_children(self):
        (self.box / 'behave').write_text('sleep 987 & echo $! > orphan; wait')
        code, events = self.bounded('past', '11')
        self.assertIn('atlas_host_overrun', [e['event'] for e in events])
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.box / 'orphan').read_text()), 0)

    def test_auto_takes_the_front_only_when_told(self):
        for lane, first in (('front', 'front'), ('past', 'breadth')):
            (self.box / 'lane').write_text(lane)
            (self.box / 'log').unlink(missing_ok=True)
            self.bounded('auto', '11')
            self.assertTrue(self.log()[0].startswith(first), self.log())

    def test_a_broken_main_is_rolled_back_until_main_moves(self):
        good = self.git('rev-parse', 'HEAD', cwd=self.origin)
        process = self.start('front')
        self.until(lambda: self.log())
        bad = self.release('exit 1')
        self.until(lambda: f'front {bad}' in self.log())
        self.until(lambda: self.log()[-1] == f'front {good}')
        fixed = self.release('exit 0 # fixed')
        self.until(lambda: self.log()[-1] == f'front {fixed}')
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), 143)


if __name__ == '__main__':
    unittest.main()
