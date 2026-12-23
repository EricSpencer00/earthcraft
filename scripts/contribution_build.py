#!/usr/bin/env python3
"""Build tiles a visitor asked for, plus the decoys the gateway mixed in, and publish them in one commit.

The gateway (gateway/src/gateway.mjs) never forwards a visitor's blocks: it sends a sorted list of tiles on
one page, the asked-for tile among random decoys, to the "Build contributed tiles" workflow. This builds
each with the same generator the browser ran (browser_build.build_tile, the site's texture palette) from
public inputs only, and publishes the whole set as one hf_store commit, so neither the dataset nor its
history says which tile was asked for.

  python scripts/contribution_build.py --page ec2/x122/z310 --tiles=3907_9921,3916_9926 --work /tmp/contrib
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import atlas_page  # noqa: E402
import browser_build  # noqa: E402

TILE = re.compile(r'^-?\d{1,5}_-?\d{1,5}$')
MAX_TILES = 64
PALETTE = ROOT / 'dashboard/py/texture-palette.json'


def parse_tiles(text):
    tiles = sorted({t.strip() for t in str(text).split(',') if t.strip()})
    if not tiles or len(tiles) > MAX_TILES or not all(TILE.match(t) for t in tiles):
        raise ValueError(f'Expected 1-{MAX_TILES} tile ids like 12_-3, comma separated.')
    return tiles


def build(page, tiles, work, *, repo, revision='contribution', hub=None, log=print, publish=atlas_page.publish,
          deadline=None):
    """Build and publish `tiles` as one commit. Past `deadline` (time.time()) no further tile starts; what is built
    is still published, and the summary counts the rest as left."""
    address = atlas_page.parse_page(page)
    root = atlas_page.page_root(address)
    hub = hub or browser_build.HubReader()
    work = Path(work).resolve()
    staging, cache = work / 'staging', work / 'cache'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    built, skipped, failed, waiting = [], [], [], 0
    for tile in tiles:
        if deadline is not None and time.time() >= deadline:
            break
        try:
            published = hub.find(f'{root}/{tile}/tile.json')[1]
        except Exception as error:  # the Hub outlasted the reader's own retries: leave this tile for the next pass
            failed.append(tile)
            waiting += browser_build.transient(error)
            log(json.dumps({'event': 'contribution_tile_failed', 'page': page, 'tile': tile, 'error': str(error)[:300]}),
                flush=True)
            continue
        manifest = json.loads(published) if published is not None else None
        # A current tile is done; a full-quality one (LiDAR, NAIP) is never replaced by this LQ build.
        if manifest is not None and (not atlas_page.stale_parts(manifest.get('layers') or {})
                                     or manifest.get('quality') not in (None, 'LQ')):
            skipped.append(tile)  # the runner or an earlier contribution got there first, with every current layer
            continue
        try:
            package = browser_build.build_tile(page, tile, work / 'build' / tile, cache, hub=hub, revision=revision,
                                               palette_path=PALETTE, log=lambda *a, **k: None)
            browser_build.export(package, staging / tile)
            built.append(tile)
        except Exception as error:  # one tile's failure must not hold back the rest of the set
            failed.append(tile)
            waiting += browser_build.transient(error)
            log(json.dumps({'event': 'contribution_tile_failed', 'page': page, 'tile': tile, 'error': str(error)[:300]}),
                flush=True)
        shutil.rmtree(work / 'build' / tile, ignore_errors=True)
    if built:
        publish(staging, root, repo=repo, scratch=work / 'hf', python=sys.executable)
    shutil.rmtree(work, ignore_errors=True)
    summary = {'event': 'contribution_published', 'page': page, 'built': len(built), 'skipped': len(skipped),
               'failed': len(failed), 'transient': waiting,
               'left': len(tiles) - len(built) - len(skipped) - len(failed)}
    log(json.dumps(summary), flush=True)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', default='EricSpencer00/earthcraft')
    parser.add_argument('--page', required=True)
    parser.add_argument('--tiles', required=True, help='comma-separated tile ids on that page')
    parser.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/contribution')
    parser.add_argument('--revision', default='contribution')
    args = parser.parse_args(argv)
    summary = build(args.page, parse_tiles(args.tiles), args.work, repo=args.repo, revision=args.revision)
    return 0 if summary['built'] or not summary['failed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
