"""atlas_supervise.sh starts a failed atlas attempt again while the run's time budget lasts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SUPERVISE = Path(__file__).resolve().parents[1] / 'scripts' / 'atlas_supervise.sh'


class SuperviseTests(unittest.TestCase):
    def supervise(self, fails, **env):
        """Run the supervisor over a fake attempt that fails `fails` times (exit 3), then succeeds."""
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / 'calls'
            attempt = Path(tmp) / 'attempt.sh'
            attempt.write_text('#!/usr/bin/env bash\n'
                               f'echo "$EARTHCRAFT_ATLAS_ATTEMPT $EARTHCRAFT_ATLAS_BUDGET" >> {calls}\n'
                               f'[ "$(wc -l < {calls})" -gt {fails} ] || exit 3\n')
            attempt.chmod(0o755)
            run_env = {**os.environ, 'EARTHCRAFT_ATLAS_RETRY_WAIT': '0', 'EARTHCRAFT_ATLAS_BUDGET': '45', **env}
            done = subprocess.run([str(SUPERVISE), str(attempt)], env=run_env, capture_output=True, text=True,
                                  timeout=60)
            events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith('{')]
            return done.returncode, [line.split() for line in calls.read_text().splitlines()], events

    def test_success_runs_once(self):
        code, calls, events = self.supervise(0)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['1', '45.0']])
        self.assertEqual(events, [])

    def test_failure_restarts_until_an_attempt_succeeds(self):
        code, calls, events = self.supervise(2)
        self.assertEqual(code, 0)
        self.assertEqual([attempt for attempt, _ in calls], ['1', '2', '3'])
        self.assertTrue(all(float(budget) <= 45 for _, budget in calls))
        self.assertEqual([e['event'] for e in events], ['atlas_run_retry', 'atlas_run_retry'])
        self.assertEqual(events[0]['exit'], 3)

    def test_gives_up_after_the_last_try(self):
        code, calls, events = self.supervise(10, EARTHCRAFT_ATLAS_TRIES='3')
        self.assertEqual(code, 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(events[-1]['event'], 'atlas_run_gave_up')
        self.assertEqual(events[-1]['attempts'], 3)

    def test_no_restart_without_enough_time_left(self):
        code, calls, events = self.supervise(10, EARTHCRAFT_ATLAS_BUDGET='5')
        self.assertEqual(code, 3)
        self.assertEqual(len(calls), 1)
        self.assertEqual(events, [{'event': 'atlas_run_gave_up', 'attempts': 1, 'exit': 3,
                                   'minutes_left': events[0]['minutes_left']}])


if __name__ == '__main__':
    unittest.main()
