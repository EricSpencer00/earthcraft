import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import client_jar  # noqa: E402


class ClientJarTests(unittest.TestCase):
    def test_downloads_once_and_refuses_another_file(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(client_jar, 'SHA1', hashlib.sha1(b'jar bytes').hexdigest()):
            target, calls = Path(tmp) / 'vendor/client.jar', []

            def fetch(request, timeout):
                calls.append(request.full_url)
                return io.BytesIO(b'jar bytes')
            self.assertEqual(client_jar.ensure(target, fetch), target)
            client_jar.ensure(target, fetch)
            self.assertEqual(calls, [client_jar.URL])
            target.write_bytes(b'something else')
            with self.assertRaises(SystemExit):
                client_jar.ensure(target, fetch)

    def test_an_oversized_download_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(client_jar, 'MAX_BYTES', 3):
            with self.assertRaises(SystemExit):
                client_jar.ensure(Path(tmp) / 'client.jar', lambda *a, **k: io.BytesIO(b'four'))
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
