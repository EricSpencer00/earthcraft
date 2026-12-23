"""The Plan atlas page workflow accepts the 'lon lat' pair with a space or a comma between the numbers."""
import os
import pathlib
import subprocess
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parents[1] / '.github' / 'workflows' / 'plan-page.yml'


def check_step_script(workflow=WORKFLOW):
    """The script of the 'Check the inputs' step, read from the workflow text (no YAML library in CI)."""
    lines = workflow.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == '- name: Check the inputs')
    body = []
    for line in lines[start + 1:]:
        if line.startswith('      - '):  # the next step begins
            break
        body.append(line)
    run = body.index(next(line for line in body if line.strip() == 'run: |'))
    script = [line[10:] if line.startswith(' ' * 10) else line.strip() for line in body[run + 1:]]
    return '\n'.join(script)


class PlanPageInputCheck(unittest.TestCase):
    def run_check(self, page, lonlat):
        env = dict(os.environ, PAGE=page, LONLAT=lonlat)
        return subprocess.run(['bash', '-c', check_step_script()], env=env,
                              capture_output=True, text=True).returncode

    def test_accepts_space_and_comma_separated_pairs(self):
        page = 'ec2/x-992/z299'
        for lonlat in ['-21.94 64.15', '-21.94,64.15', '3.3947 6.4541', '-21.940000 64.150000', '']:
            with self.subTest(lonlat=lonlat):
                self.assertEqual(self.run_check(page, lonlat), 0)

    def test_rejects_other_shapes(self):
        for lonlat in ['-21.94,64.15,9', '1 2 3', 'abc def']:
            with self.subTest(lonlat=lonlat):
                self.assertNotEqual(self.run_check('ec2/x-992/z299', lonlat), 0)

    def test_rejects_a_bad_page(self):
        self.assertNotEqual(self.run_check('ec2/x-99999/z299', '3.39 6.45'), 0)

    def test_tile_workflows_accept_tile_ids_of_the_whole_grid(self):
        for name in ('build-tiles.yml', 'full-tiles.yml'):
            script = check_step_script(WORKFLOW.with_name(name))
            for tiles, ok in (('-32440_-14737', True), ('3907_9921,-52736_24320', True), ('3-4', False), ('1_2;ls', False)):
                env = dict(os.environ, PAGE='ec2/x-1014/z-461', TILES=tiles)
                code = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True).returncode
                self.assertEqual(code == 0, ok, (name, tiles))


if __name__ == '__main__':
    unittest.main()
