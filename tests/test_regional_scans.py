from pathlib import Path
import sys
import tempfile
import unittest
import http.client
import urllib.error
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from regional_scans import frozen_get, frozen_file
from regional_generate import supported_points


class RegionalScanTests(unittest.TestCase):
    def test_transient_reset_retries_but_truncation_and_missing_sources_stay_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'scan.laz';url='https://publisher.example/scan'
            with patch('regional_scans.keepalive.get',side_effect=[urllib.error.URLError('reset'),b'complete']) as fetch,\
                 patch('regional_scans.time.sleep') as sleep:
                self.assertEqual(frozen_get(url,path),b'complete')
                self.assertEqual(fetch.call_count,2);sleep.assert_called_once_with(1)
            partial=Path(directory)/'other.laz';partial.write_bytes(b'preserve')
            def truncated(*args,**kwargs):  # keepalive.get checks Content-Length itself
                raise http.client.IncompleteRead(b'short')
            with patch('regional_scans.keepalive.get',side_effect=truncated) as fetch,\
                 patch('regional_scans.time.sleep'):
                with self.assertRaises(http.client.IncompleteRead):frozen_get(url,partial)
                self.assertEqual(fetch.call_count,3)
            self.assertEqual(partial.read_bytes(),b'preserve')
            self.assertFalse(partial.with_name(partial.name+'.receipt.json').exists())
            with patch('regional_scans.keepalive.get',side_effect=urllib.error.HTTPError(url,404,'missing',{},None)) as fetch,\
                 patch('regional_scans.time.sleep') as sleep:
                with self.assertRaises(urllib.error.HTTPError):frozen_get(url,Path(directory)/'missing')
                self.assertEqual(fetch.call_count,1);sleep.assert_not_called()

    def test_verified_file_reuse_and_same_size_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'scan.laz'
            with patch('regional_scans.keepalive.get',return_value=b'original'):
                record=frozen_file('https://publisher.example/scan',path)
            frozen_file('https://publisher.example/scan',path)
            with patch('regional_scans.sha',side_effect=AssertionError('Unchanged source was reread')):
                self.assertEqual(frozen_file('https://publisher.example/scan',path),record)
            path.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError,'changed'):
                frozen_file('https://publisher.example/scan',path)

    def test_empty_and_conflicting_points_cannot_upgrade_roof_quality(self):
        grid={'west':0,'north':4};surface={'valid':np.ones((4,4),bool),'dsm':np.full((4,4),110)}
        xyz,rejected=supported_points([np.empty((0,3))],grid,surface)
        self.assertEqual(len(xyz),0);self.assertEqual(rejected,0)
        xyz,rejected=supported_points([np.array([[1,3,120]])],grid,surface)
        self.assertEqual(len(xyz),0);self.assertEqual(rejected,1)
        xyz,rejected=supported_points([np.array([[1,3,110],[1,3,110],[2,3,120]])],grid,surface)
        np.testing.assert_array_equal(xyz,[[1,3,110]]);self.assertEqual(rejected,1)

    def test_interrupted_source_receipt_requires_identical_publisher_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'original.laz';path.write_bytes(b'original survey')
            with patch('regional_scans.keepalive.get',return_value=b'changed survey'):
                with self.assertRaisesRegex(ValueError,'differs from publisher'):frozen_get('https://publisher.example/scan',path)
            self.assertEqual(path.read_bytes(),b'original survey')
            with patch('regional_scans.keepalive.get',return_value=b'original survey'):
                self.assertEqual(frozen_get('https://publisher.example/scan',path),b'original survey')
            self.assertTrue(path.with_name('original.laz.receipt.json').exists())
            self.assertEqual(frozen_get('https://publisher.example/scan',path),b'original survey')

if __name__ == '__main__':
    unittest.main()
