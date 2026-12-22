import io
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import site_cache  # noqa: E402


class ShardListTests(unittest.TestCase):
    def test_newest_first_down_to_the_dataset(self):
        def opener(request, timeout):
            if request.full_url.endswith('-shard-4'):
                raise urllib.error.HTTPError(request.full_url, 401, 'x', {}, None)
            return io.BytesIO()
        base = site_cache.DATASET
        self.assertEqual(site_cache.shards(opener=opener), [f'{base}-shard-3', f'{base}-shard-2', base])

    def test_an_outage_is_an_error_not_a_short_list(self):
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 503, 'x', {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            site_cache.shards(opener=opener)


if __name__ == '__main__':
    unittest.main()
