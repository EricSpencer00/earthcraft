# Atlas pipeline: the whole Earth

The regional generator builds the Chicago plan in one frame (`tiles/v2`). The same generator
builds the rest of the planet one **atlas page** at a time. The atlas
(`scripts/global_projection.py`, schema `earthcraft-atlas-v1`) splits the Earth into pages of
about 16 km. Each page has its own transverse Mercator chart, with a sampled scale error under
1.5 ppm. Only free, keyless open data is used.

```
atlas_runner.sh ─► atlas_page.py run ─► next page from ledger.json
                                         │ plan: page frame, land tiles, vertical offset (terrain sample)
                                         │ ways: overture_ways.py ─► indexes/overture-ways.sqlite
                                         │ publish plan + index ─► HF tiles/atlas/v2/ec1/bBBBB/cCCCC/
                                         └► regional_supervisor.py --lane lq ─► HF .../<tx>_<tz>/
```

## Sources

| Layer | Source | Notes |
| --- | --- | --- |
| Terrain | Mapzen Terrain Tiles on AWS (Terrarium) | Already used by every LQ tile; global and keyless |
| Roads, rail | Overture `transportation/segment` | `highway=<class>`, plus bridge and tunnel flags |
| Water, land use, land cover | Overture `base` | Original OSM tags from `source_tags` |
| Buildings | Overture `buildings` (OSM plus ML footprints) | Measured `height`, `num_floors` and `facade_material` where present; otherwise presentation estimates as in Chicago |
| Coastline | Overture `base/land` classes land, island and islet (OSM coastline polygons) | The sea mask: everything outside them is sea |
| Bathymetry | The same Terrarium tiles | ETOPO1, GEBCO and NOAA beneath the sea; coarse (about 1 km offshore) |

The Overture release is pinned in `overture_ways.RELEASE`. Overture keeps only recent releases on
S3. When the pinned one disappears, new pages fail, so move the pin forward. Pages already built
keep the release recorded in their index receipt.

## Water

GIS layers map onto blocks almost directly: rasterise a polygon layer onto the tile's 1 m grid,
then fill whole columns with one numpy mask. `atlas_water.py` (model `sea-level-v1`, plan key
`water`) does this in the sources stage:

- **Sea** is every cell outside the coastline land polygons whose observed terrain is below 10 m.
  Its surface is 0 m. Its bed is the Terrarium value, at least 1 m deep.
- **Lakes** are mapped water polygons inside the land (`natural=water`, `water=*`, riverbank-type
  waterways; not wetlands). Each polygon gets one level: the 10th percentile of zoom-13 Terrarium
  samples over the whole polygon, so every tile it crosses agrees. Island rings stay dry. No open
  global lake bathymetry exists, so depth is a declared presentation estimate: 0.1 m per metre
  from the shore, between 1 and 10 m.
- `elevation.tif` and `rasters.npz` hold the carved bed. The observation is kept as
  `elevation-observed.tif`. `rasters.npz` gains `water_surface` (NaN where dry), and
  `metric_world.build` fills water from the bed up to it. Beds below the dimension floor are held
  3 blocks above it and counted in the `water` receipt in `sources.json`.
- Tiles without `water_surface` (all of Chicago) build exactly as before.

Known limits: the Caspian and other below-sea-level water mapped as coastline gets a 0 m surface,
and dry land more than about 120 m below sea level (the Dead Sea shore) does not fit a coastal
page's offset, so those tiles fail rather than build wrong.

## Pages and order

- A page plans every 512 m tile of its generation grid that touches its own area, sea tiles
  included. Its halo belongs to the neighbouring pages. A page whose terrain samples all lie
  below −2 m is open ocean and is recorded `empty`.
- The vertical offset puts the lowest sampled ground at y −44, in the common 1024-block
  dimension, but sea level never goes above y 62. Deeper sea floor is held above the dimension
  floor by `atlas_water`; it does not push the land up.
- A page with more than about 800 m of relief is **deferred** rather than clipped or compressed.
  Mountains need a taller dimension later. Pages beyond 85° latitude are deferred too, because the
  terrain source ends there.
- Pages are taken in rings around `configs/atlas-seeds.json`, starting with San Francisco. Ring 0
  of every seed comes first, then ring 1, and so on.
- `tiles/atlas/v2/ec1/ledger.json` records each page as `complete`, `empty`, `deferred` or `active`.
  Any runner continues from it.

## Dataset layout

```
tiles/atlas/v2/ec1/ledger.json
tiles/atlas/v2/ec1/bBBBB/cCCCC/plan.json                 page plan, frame and placement
tiles/atlas/v2/ec1/bBBBB/cCCCC/indexes/overture-ways.sqlite and .json
tiles/atlas/v2/ec1/bBBBB/cCCCC/<tx>_<tz>/...             same tile layout as tiles/v2
```

`tiles/atlas/ec1/` holds the first test pages, built before water. They are superseded by v2
and are not extended.

Tile ids are region coordinates in the page's own frame. Region `r.<tx>.<tz>` sits at
`save_offset_blocks + 512·(tx, tz)` in one save. Pages are placed on an 18,432-block grid, and the
whole Earth fits inside the world border. The installer does not place atlas pages yet.

## Run it

```sh
scripts/atlas_runner.sh                       # setup, token check, 50 min of pages
EARTHCRAFT_ATLAS_BUDGET=25 EARTHCRAFT_WORKERS=1 scripts/atlas_runner.sh
.venv/bin/python scripts/atlas_page.py next --count 10
.venv/bin/python scripts/atlas_page.py plan --page ec1/b0865/c0309 --out /tmp/page
```

Speed: a tile takes about 3 s of CPU (sources 0.4 s, build 1.8 s, verify 1.1 s). One worker
runs per CPU (at most 6), and each commits 24 tiles at a time. Hugging Face commits, not tile
builds, were the bottleneck at 4 tiles per commit.

`atlas_runner.sh` holds a lock, so overlapping hourly runs exit at once. It installs
`requirements-atlas.txt`, fetches the client JAR and player-free templates, and checks the token
before it builds anything.

- **Token.** Uploads need a Hugging Face write token. On a Mac or Linux host, export `HF_TOKEN`.
  In a Claude Code cloud session, save it as a network secret for host `huggingface.co` (not
  `*.huggingface.com`). The runner then sends the placeholder `proxy-injected`, and the proxy
  supplies the real token.
- **Cloud network hosts.** A cloud session needs these hosts allowed: `huggingface.co`,
  `cdn-lfs.hf.co`, `cas-bridge.xethub.hf.co`, `cas-server.xethub.hf.co`,
  `elevation-tiles-prod.s3.amazonaws.com`, `overturemaps-us-west-2.s3.us-west-2.amazonaws.com`,
  `overturemaps-us-west-2.s3.amazonaws.com`, `piston-meta.mojang.com` and
  `piston-data.mojang.com`.

Only one runner should take pages at a time. The ledger has a single writer, and two runners
would pick the same page. They would adopt each other's published tiles, which is safe but wastes
work. Chicago (`tiles/v2`) runs independently on mb16.
