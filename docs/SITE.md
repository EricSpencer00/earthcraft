# Site

`dashboard/` is the website at
[ericspencer.us/earthcraft](https://ericspencer.us/earthcraft/). It is plain
HTML and ES modules with no build step. Libraries (MapLibre, three.js) and
fonts are vendored under `dashboard/assets/`.

## Pages

- `index.html` — the map. Everything built is one flat layer (`built-map.mjs`): green tiles have trees and
  surface colour, amber ones terrain and buildings, gray ones are being built. Pages come live from the two
  page ledgers. Chicago was built before the grid, in one frame of its own; `chicago.json` lists its tiles and
  they draw, hover, open and count like any other place. The map opens on the world, and nothing that loads
  later moves it (`tests/dashboard_browser.mjs` checks every frame). The progress card counts places and tiles
  and flies to each place, newest first. A click opens the 512 m tile there in the details panel.
  `nav.mjs` folds the nav on every page into a Menu button under 600 px.
  When a visitor builds a tile in their browser, the build card draws it as the
  generator makes it (`build-live.mjs`), in the style of a surveillance film: a radar
  sweep while the inputs load, the ground spreads out from the middle, a line scans the
  roads, buildings rise, trees appear, then the writer's line crosses the tile and
  leaves the blocks' own colours behind it. The readouts over it (`build-hud.mjs`) are
  the build's own figures: counts, heights, chunks written, the tile's coordinates, the
  time in UTC. Counts run up as a layer is revealed; their totals come from the
  generator. With reduced motion each layer appears at once, without sweeps. Each layer
  is the generator's own data, sent by `metric_world.observe` through
  `browser_build.watcher` and the tile worker, and watching changes no output byte
  (`tests/test_browser_watch.py`); the finished blocks replace it.
  The card also estimates the time left (`build-eta.mjs`), from this browser's last
  eight builds (kept in its local storage) or a typical build, then from this build's
  own pace and the rate chunks are written at. It is always labelled an estimate, says
  what it is based on, and reads "finishing" once it runs out. It covers the build in
  the browser, not the mapping of a new area before it.
  A built tile stays on the visitor's device (`kept-tiles.mjs`, IndexedDB, 256 MB)
  until they add it to the world or discard it: closing the card, building elsewhere
  or reloading the page keeps it, outlined in green on the map, and its place offers
  to add it without building again. When there is no room, nothing older is dropped and
  the card says the new tile lasts only as long as the tab. If the page's plan went out
  of date meanwhile, adding the tile asks for a fresh plan first and waits for it.
- `blocks.html` — the 3D block viewer. It reads region files straight from the
  dataset with HTTP Range requests and decodes the chunks in the browser.
  Block colours come from `block-colors.mjs`; no Minecraft textures are used.
- `pipeline.html` — the newest tiles, the hourly rate and the page being built, from the dataset's public
  commits and the page ledger, every two minutes while visible. The preview and receipts pin the publication
  commit.

### Search

The search box on the map takes a place, a street address or `latitude, longitude`.

1. Coordinates answer in the browser.
2. Anything else goes to [OpenStreetMap Nominatim](https://nominatim.org/)
   (`dashboard/geocode.mjs`). Its [usage policy](https://operations.osmfoundation.org/policies/nominatim/)
   allows this with limits the module keeps: one request per search, never per
   keystroke; at most one a second; answers cached for the visit; the site's own
   Referer; and the credit line under the map.
3. `dashboard/atlas-lookup.mjs` finds the tile at that point and asks the Hub whether it is published, newest
   shard first. A built tile opens in the details panel. Otherwise the ledger and the page plan say whether it
   is open water, being built, or not built yet, and the visitor's browser can build it. (`dashboard/atlas.mjs`
   is a port of `scripts/global_projection.py`, checked by `tests/atlas.mjs` and `tests/test_atlas_fixture.py`.)

Viewer URL options:

| Option | Meaning |
| --- | --- |
| `area=X,Z,size` | Exactly this square of blocks: north-west corner X, Z and side in metres, the numbers the map shows for a cell or tile. The map, search and previews link this way. |
| `chunk=cx,cz` (or `block=x,z`, `region=X,Z`) | Where to look, with `radius`. |
| `radius` | Chunks around the centre, 0–8 (default 3). |
| `view` | `orbit`, `iso`, `top` or `street`. |
| `revision` | Dataset commit to read (default: the pinned one; `main` for latest). |
| `base` | Another region folder URL, for local testing. |
| `layout=flat` | Raw region files directly in that folder, as in `tiles/v2/<tile>/region/`. Default is the bucketed `world/region/` layout. |
| `layout=flat-packed` | Packed `.mcp` regions (`scripts/region_pack.py`) in that folder, as new `tiles/v2` tiles publish them. |
| `qa=1` | Canvas only, for screenshots (used by `scripts/qa_sample.mjs`). |
| `frame` | `chicago` or an atlas page `bNNNN/cNNNN`, when `base` does not name one; Hyper needs it to place OpenStreetMap. |
| `hyper=x,z;…` | Rebuild the buildings at these block positions (up to 8) at full detail: [HYPER_BUILDING.md](HYPER_BUILDING.md). The Hyper button writes it. |

## Module versions

Pages serves HTML for 10 minutes but scripts for 4 hours. When a module changes,
bump its `?v=` tag everywhere it is imported, and bump the tag of every module that
imports it, so returning visitors never mix new data with old code.

## View cache

The Water Tower view is the most visited, so its chunks are packed into
`dashboard/cache/water-tower.bin` and `.json` and served from GitHub Pages.
That view then makes no requests to Hugging Face. To rebuild it:

```sh
node scripts/build_view_cache.mjs --revision <40-hex dataset commit>
```

Then set `PINNED_REVISION` in `dashboard/anvil.mjs` to the same commit.
`tests/view_cache.mjs` checks that they match.

## Map data

| File | What | Made by |
| --- | --- | --- |
| `tiles/atlas/v3/ec1/ledger.json`, `breadth-ledger.json` (dataset) | Every page built or being built | the builders, live |
| `chicago.json` | Chicago's 83,250 tiles, 44,735 of them detailed, as two bitmaps (11 KB) | frozen on 2026-12-21, when its builder was retired |
| `progress/shards.json` | The dataset's shards, newest first | `scripts/site_cache.py`, at each deploy |

## Deploy

`.github/workflows/progress-pages.yml` deploys on every push to `main` that
touches the site, and daily. It lists the shards (`scripts/site_cache.py`), copies `dashboard/` into `site/`,
runs the browser tests, and publishes. The site must stay under 20 MiB.

## Test locally

Python's `http.server` does not support Range requests. Use:

```sh
node tests/range_server.mjs --data /path/to/region-copy --port 8765
# http://127.0.0.1:8765/blocks.html?base=/data/&chunk=2,2
```

Never point it at a save Minecraft has open; use a copy. Tests:

```sh
node tests/anvil.mjs              # decoder and mesher
node tests/view_cache.mjs         # cache matches the pinned revision
node tests/dashboard_browser.mjs  # map (needs @playwright/test)
node tests/blocks_browser.mjs     # 3D viewer
node tests/build_eta.mjs          # time left on a build in the browser
node tests/kept_tiles.mjs         # built tiles kept until sent
node tests/pipeline.mjs           # publication and telemetry semantics
node tests/pipeline_browser.mjs   # pipeline UI and accessibility
```
