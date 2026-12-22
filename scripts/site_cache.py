"""progress/shards.json: the dataset repositories, newest first, so the site's pages need not probe the Hub for them.

  python scripts/site_cache.py --out site/progress
"""
import argparse
import json
from pathlib import Path
import urllib.error
import urllib.request

DATASET = 'EricSpencer00/earthcraft'


def shards(timeout=30, opener=urllib.request.urlopen):
    """[newest shard, ..., base], as hf_store.DatasetReader reads them (the Hub answers 401/404 past the last)."""
    found = [DATASET]
    for number in range(2, 100):
        name = f'{DATASET}-shard-{number}'
        request = urllib.request.Request(f'https://huggingface.co/api/datasets/{name}', headers={'User-Agent': 'earthcraft-site'})
        try:
            opener(request, timeout=timeout).close()
        except urllib.error.HTTPError as error:
            if error.code in (401, 404):
                break
            raise
        found.append(name)
    return found[::-1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'shards.json').write_text(json.dumps(shards()))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
