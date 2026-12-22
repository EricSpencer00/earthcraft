import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from region_records import atomic, encode, records, sha, sha_memo  # noqa: E402


def record(content, timestamp=1):
    payload = b'\x02'+zlib.compress(content)
    return len(payload).to_bytes(4, 'big')+payload, timestamp.to_bytes(4, 'big')


class RegionRecordTests(unittest.TestCase):
    def test_records_and_timestamps_survive_byte_for_byte(self):
        items = {0: record(b'one', 100), 900: record(b'two' * 3000, 7)}
        self.assertEqual(records(encode(items)), items)
        self.assertEqual(records(b''), {})

    def test_corrupt_and_overlapping_sectors_are_rejected(self):
        raw = bytearray(encode({0: record(b'one'), 1: record(b'two')}))
        raw[4:8] = raw[0:4]
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            records(raw)
        with self.assertRaisesRegex(ValueError, 'size'):
            records(b'incomplete')

    def test_a_remembered_hash_notices_a_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'index'
            atomic(path, b'first')
            self.assertEqual(sha_memo(path), sha(path))
            self.assertEqual(sha_memo(path), sha(path))
            atomic(path, b'second')
            self.assertEqual(sha_memo(path), sha(path))


if __name__ == '__main__':
    unittest.main()
