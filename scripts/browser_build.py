"""Plan an atlas page and build one of its tiles inside a browser (Pyodide), or natively for comparison.

The site's tile worker (dashboard/tile-worker.mjs) runs this module under Pyodide. It uses the same
code the runner uses (atlas_page.plan_page, regional_generate.make_source, metric_world.build,
verify_metric_world.verify, regional_tiles.package_tile), so a tile built in a browser can be
checked by rebuilding it natively and comparing chunks. Network reads go through install_fetch:
the browser passes a synchronous fetch, and nothing here holds a token or writes to the dataset.

  python scripts/browser_build.py plan --page ec1/b0940/c0817 --cache DIR --out plan.json
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))


def digest(value):
    """chicago_tiles.digest: the sha256 the runner records as plan_sha256."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class _Response(io.BytesIO):
    def __init__(self, status, headers, body):
        super().__init__(body)
        self.status, self.headers = status, headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def install_fetch(fetch_sync):
    """Route urllib.request.urlopen through fetch_sync(url) -> [status, {header: value}, bytes].

    Pyodide has no sockets. Only plain GETs of public URLs are made by the code this module runs
    (Terrarium and WorldCover tiles), so a synchronous fetch is all that is needed."""
    import urllib.error
    import urllib.request

    def urlopen(url, timeout=None, **_):
        target = url.full_url if hasattr(url, 'full_url') else str(url)
        status, headers, body = fetch_sync(target)
        status, headers = int(status), {str(k): str(v) for k, v in dict(headers).items()}
        body = bytes(body)
        if status >= 400:
            raise urllib.error.HTTPError(target, status, f'HTTP {status}', headers, io.BytesIO(body))
        return _Response(status, _Headers(headers), body)
    urllib.request.urlopen = urlopen


class _Headers(dict):
    def get(self, key, default=None):
        lowered = {k.lower(): v for k, v in self.items()}
        return lowered.get(key.lower(), default)


def plan(page, cache):
    """(plan, skip) exactly as atlas_page.plan_page returns them."""
    import atlas_page
    address = atlas_page.parse_page(page)
    return atlas_page.plan_page(address, Path(cache))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan')
    p.add_argument('--page', required=True)
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'plan':
        result, skip = plan(args.page, args.cache)
        if args.out:
            args.out.write_text(json.dumps(result if result is not None else skip, sort_keys=True))
        print(json.dumps({'page': args.page, 'skip': skip, 'tiles': len(result['tiles']) if result else 0,
                          'plan_sha256': digest(result) if result else None}))


if __name__ == '__main__':
    main()
