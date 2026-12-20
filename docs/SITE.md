# Site

`dashboard/` is the website at
[ericspencer.us/earthcraft](https://ericspencer.us/earthcraft/). It is plain
HTML and ES modules with no build step. Libraries (MapLibre, three.js) and
fonts are vendored under `dashboard/assets/`.

## Pages

- `index.html` — the map. Whole-Earth pages from the build ledgers draw as dots
  zoomed out and as squares zoomed in; Chicago's 256 m cells come from
  `progress/world.json` and `progress/status.json`. The progress card counts the
  places and tiles built and flies to each place, newest first. Hovering a built
  page outlines the 512 m tile under the pointer; a click opens it in the details
  panel, titled with the nearest place name on the street map, with **Open in 3D**.
  `nav.mjs` folds the nav on every page into a Menu button under 600 px.
  When a visitor builds a tile in their browser, the build card draws it as the
  generator makes it (`build-live.mjs`): the ground is laid, buildings rise, trees
  appear, then a line follows the chunks being written. Each layer is the
  generator's own data, sent by `metric_world.observe` through
  `browser_build.watcher` and the tile worker; the finished blocks replace it.
- `blocks.html` — the 3D block viewer. It reads region files straight from the
  dataset with HTTP Range requests and decodes the chunks in the browser.
  Block colours come from `block-colors.mjs`; no Minecraft textures are used.
- `pipeline.html` — recent tile publications, a block excerpt from the latest
  batch, AWS host telemetry and cumulative build stages. It reads public HF
  metadata every two minutes while visible. The preview and receipts pin the
  publication commit; it does not confuse the installed save with a new tile.
  Host telemetry has its own timestamp and is labelled old after 90 minutes.
  Published Chicago tile folders are counted separately at the preview's pinned
  commit, with a ten-page cap. Journal work history includes inherited stage
  completions and is not a published-tile count. The map is a saved-world
  footprint snapshot, not a live AWS publication index; its publication date
  does not establish the age of the underlying generation work.

### Search

The search box on the map takes a place, a street address or `latitude, longitude`.

1. Coordinates and Chicago place names (`dashboard/places.json`) answer in the browser.
2. Anything else goes to [OpenStreetMap Nominatim](https://nominatim.org/)
   (`dashboard/geocode.mjs`). Its [usage policy](https://operations.osmfoundation.org/policies/nominatim/)
   allows this with limits the module keeps: one request per search, never per
   keystroke; at most one a second; answers cached for the visit; the site's own
   Referer; and the credit line under the box. If Nominatim has no answer or is down,
   the Chicago names are the fallback.
3. If the point is on a built cell of the Chicago map, the map selects it, as before.
4. Otherwise `dashboard/atlas-lookup.mjs` finds the point's whole-Earth atlas tile
   (`dashboard/atlas.mjs` is a port of `scripts/global_projection.py`, checked against it
   by `tests/atlas.mjs` and `tests/test_atlas_fixture.py`). It asks the Hub whether the
   tile's `tile.json` is in any shard, newest first. A built tile gets an
   **Open in 3D viewer** link. Otherwise the ledger and the page plan say whether
   the tile is open water, deferred, on the page being built now, failed, or on a page
   not reached yet.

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

## Map data: GitHub daily, Hugging Face for blocks only

A visit reads about 35 KB of map data, all from GitHub Pages:

| File | What | Made by |
| --- | --- | --- |
| `progress/world.json` | The snapshot with cells, Chicago, Lake and planned tiles as bitmaps | `scripts/site_cache.py` from `progress/earth.json` and the dataset's plan |
| `progress/status.json` | The pipeline's `status/pipeline.json` (published and detailed tiles) | `scripts/site_cache.py`, copied from the dataset |
| `progress/detail.json` | `world/index/detail-levels.json` | `scripts/site_cache.py`, copied from the dataset |

The Pages workflow refreshes them once a day (and on every site push). The map
reads Hugging Face only for block data, when someone opens a tile.
`progress/earth.json` (16 MB) stays for the legacy Published view and the cell
browser's provenance link.

Cells are drawn as canvases, one pixel per cell and 64 × 64 cells each, placed by
their exact corners; the pointer finds its cell with `frameForward`. There are no
per-cell objects until a cell is selected. Compared with the 315k-polygon GeoJSON
this replaced: time to a usable map 7.0 s → 2.8 s on an M-series laptop
(17.6 s → 6.6 s at 4× CPU throttle), JS heap 594 MB → 16 MB.

Planned tiles that nobody has built show as **queued**, so the build front reads
as work in progress rather than a hole.

## Deploy

`.github/workflows/progress-pages.yml` deploys on every push to `main` that
touches the site, and daily. It rebuilds `progress/earth.json`
(`scripts/progress_snapshot.py`) and the compact map data (`scripts/site_cache.py`),
copies `dashboard/` into `site/`, runs the browser tests, and publishes. The site must stay under 20 MiB.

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
node tests/pipeline.mjs           # publication and telemetry semantics
node tests/pipeline_browser.mjs   # pipeline UI and accessibility
```
