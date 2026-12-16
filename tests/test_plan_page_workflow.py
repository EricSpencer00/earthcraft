"""The Plan atlas page workflow accepts the 'lon lat' pair with a space or a comma between the numbers."""
import os
import pathlib
import subprocess
import unittest

import yaml

WORKFLOW = pathlib.Path(__file__).resolve().parents[1] / '.github' / 'workflows' / 'plan-page.yml'


def check_step_script():
    jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
    for step in jobs['prepare']['steps']:
        if step.get('name') == 'Check the inputs':
            return step['run']
    raise AssertionError('no "Check the inputs" step in plan-page.yml')


class PlanPageInputCheck(unittest.TestCase):
    def run_check(self, page, lonlat):
        env = dict(os.environ, PAGE=page, LONLAT=lonlat)
        return subprocess.run(['bash', '-c', check_step_script()], env=env,
                              capture_output=True, text=True).returncode

    def test_accepts_space_and_comma_separated_pairs(self):
        page = 'ec1/b0376/c0680'
        for lonlat in ['-21.94 64.15', '-21.94,64.15', '3.3947 6.4541', '-21.940000 64.150000', '']:
            with self.subTest(lonlat=lonlat):
                self.assertEqual(self.run_check(page, lonlat), 0)

    def test_rejects_other_shapes(self):
        for lonlat in ['-21.94,64.15,9', '1 2 3', 'abc def']:
            with self.subTest(lonlat=lonlat):
                self.assertNotEqual(self.run_check('ec1/b0376/c0680', lonlat), 0)

    def test_rejects_a_bad_page(self):
        self.assertNotEqual(self.run_check('ec1/b376/c0680', '3.39 6.45'), 0)


if __name__ == '__main__':
    unittest.main()
