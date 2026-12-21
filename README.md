# Earthcraft

Earthcraft builds the whole Earth in Minecraft Java 1.21.10 at one block per metre, from free, keyless
open data only: OpenStreetMap and Overture for buildings, roads and land use; Copernicus, USGS 3DEP and
national lidar for terrain and height; ESA WorldCover for ground; Meta/WRI canopy for trees; Sentinel-2 and
NAIP for colour. Every tile keeps its sources and licences. The planet is one grid: pages about 16 km
across, split into 512 m tiles, all built by one pipeline. The same code runs on the owner's machine, on
free GitHub Actions runners and in any visitor's browser, and a visitor's tile is merged only when it
matches the runner's build byte for byte. Tiles are built fast at a basic level to cover the world, then
rebuilt at full quality from lidar and aerial photos where those exist. Every result goes to one Hugging
Face dataset, split into numbered shards, and nowhere else. One site shows it all: a map of what is built
and what is building, a 3D viewer for any tile, and a button to lend your browser to the build. It costs
nothing to run, holds no player data, and keeps one of everything.

- **Site:** [ericspencer.us/earthcraft](https://ericspencer.us/earthcraft/) — a map of what is built, and a 3D block viewer.
- **Data:** [huggingface.co/datasets/EricSpencer00/earthcraft](https://huggingface.co/datasets/EricSpencer00/earthcraft) — the world and every generated tile.

![Loyola University Chicago's Lake Shore campus in Earthcraft](docs/readme/loyola.jpg)

<sub>Loyola University Chicago, Lake Shore campus: USGS lidar for the ground, buildings and trees; aerial photos for roof colours; OpenStreetMap for paths and lawns.</sub>

## What the world looks like

### From the air to blocks

Every tile is checked against the aerial photo it was built from. Left: the
USDA NAIP photo of a Chicago neighbourhood. Right: the same 272 m square in
Earthcraft, seen from straight above.

![Aerial photo next to the same blocks seen from above](docs/readme/aerial-vs-blocks.jpg)

### Downtown

<table>
<tr>
<td width="33%"><img src="docs/readme/willis-tower.jpg" alt="Willis Tower"></td>
<td width="33%"><img src="docs/readme/chicago-river.jpg" alt="Trump Tower and Marina City on the Chicago River"></td>
<td width="33%"><img src="docs/readme/water-tower.jpg" alt="The Water Tower district"></td>
</tr>
<tr>
<td align="center"><sub>Willis Tower</sub></td>
<td align="center"><sub>Trump Tower and Marina City</sub></td>
<td align="center"><sub>Around the Water Tower</sub></td>
</tr>
</table>

<table>
<tr>
<td width="50%"><img src="docs/readme/millennium-park.jpg" alt="Millennium Park and Michigan Avenue"></td>
<td width="50%"><img src="docs/readme/ohare.jpg" alt="O'Hare airfield"></td>
</tr>
<tr>
<td align="center"><sub>Millennium Park and Michigan Avenue</sub></td>
<td align="center"><sub>O'Hare: aprons, taxiways and the terminal</sub></td>
</tr>
</table>

### Neighbourhoods

Houses with windows and front doors, lidar trees, driveways, sidewalks,
alleys and parking lots.

![A suburban neighbourhood with trees, driveways and alleys](docs/readme/suburb.jpg)

Six of the most detailed tiles published on 2026-10-25, each 512 m across:

![Six newly published 512 m tiles](docs/readme/newest-tiles.jpg)

### On the site

Search any place, see which tiles are built and how detailed they are, and
turn the blocks in your browser.

![The Earthcraft map with Loyola selected and its blocks in 3D](docs/readme/site-loyola.jpg)

<sub>Renders come from the published tiles in the site's block viewer. Data: © OpenStreetMap contributors (ODbL), USGS 3DEP lidar, USDA NAIP imagery (public domain), ESA WorldCover 2021 (CC BY 4.0), Cook County Assessor.</sub>

## What is in a tile

| Layer | Source |
| --- | --- |
| Ground height | USGS 3DEP lidar and elevation |
| Building shapes and heights | USGS lidar points, Overture and OSM footprints |
| Roof colours | USDA NAIP aerial photos |
| Walls, floors, windows, a street door | OSM tags and the Cook County Assessor |
| Trees | Each tree found in the lidar, at its real height and crown size |
| Sidewalks, driveways, parking, fields, prairie, wetland | NAIP, ESA WorldCover and OSM areas |
| Roads, rail and water | OpenStreetMap; Lake Michigan from NOAA bathymetry |

No API keys and no Google data. Every layer keeps its source and licence in
the tile's `earthcraft.json`.

## Progress

On 2026-10-25 the plan for the Chicago area is 95,399 tiles of 512 m × 512 m.
About 46,000 are published and almost 2,900 have full detail (scans, trees,
facades, ground cover). One spot server builds about 85 detailed tiles an hour
for under $35 a month. The [pipeline page](https://ericspencer.us/earthcraft/pipeline.html)
shows the live numbers.

## Contribute your compute

Lend your computer to the map. One command builds tiles on your spare cores and adds each
finished tile to the dataset as you go. You need macOS or Linux, git, 20 GB of free disk and a
free Hugging Face account.

```sh
curl -fsSL https://ericspencer.us/earthcraft/contribute.sh | sh
```

The script keeps everything in `~/.earthcraft` (code, its own Python, working files), signs you
in to Hugging Face the first time, and builds until you press Ctrl-C. Run it again to continue.

- It uses half your CPUs (`--cores N` to choose) and builds the tiles next to the finished
  area first, so the map grows as one piece.
- Finished tiles upload in small batches, as commits on **your one pull request** on the
  dataset. Stop any time; the next run adds to the same pull request until it holds 200 tiles.
- A validator checks every file (valid regions, no player data, matching hashes, tiles in the
  plan) and comments PASS or FAIL. The owner audits the renders and merges.

Add options after `sh -s --`: `--tiles 20` builds twenty and stops; `--dry-run` shows which tiles
you would build. The full
guide is in [CONTRIBUTING.md](CONTRIBUTING.md#contribute-compute).

## How it works

1. The world is cut into 512 m × 512 m tiles.
2. `scripts/regional_generate.py` builds one tile at a time from open data.
   `scripts/regional_supervisor.py` keeps the workers running.
3. Each finished tile is uploaded to the Hugging Face dataset by
   `scripts/hf_store.py`, then deleted locally. Local disk use stays capped.
4. `scripts/hf_install.py` downloads tiles into the one Minecraft save.
5. Trees, facades and ground cover are added in one pass over each tile.

The pipeline runs unattended on one server. See [docs/PIPELINE.md](docs/PIPELINE.md)
and [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

## Play the world

1. Install Minecraft Java Edition 1.21.10.
2. Download the regions you want. The whole Chicago world is in `world/`, and
   newer Chicago tiles are under `tiles/v2/<tile>/` and Earth tiles under
   `tiles/atlas/v3/ec1/`. See [docs/DATASET.md](docs/DATASET.md).
3. Put the region files in `saves/Earthcraft/region/` (flat, without the
   `<bx>/` subfolders) with the `level.dat` from `world/meta/`, and open the world.

A few regions load fast. The full world is tens of gigabytes, so start with
the places you want to see.

## Run the pipeline

```sh
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements-test.txt
PYTHONPATH=scripts .venv/bin/python -m unittest discover -s tests   # offline tests
```

Then follow [docs/PIPELINE.md](docs/PIPELINE.md). You need a Hugging Face
write token to upload.

## Where things live

| Path | What it is |
| --- | --- |
| `scripts/` | The pipeline: generator, supervisor, store, installer, detail passes, QA sampler. |
| `dashboard/` | The website (static files, no build step). Published by GitHub Pages. |
| `tests/` | Offline Python tests and browser tests for the site. |
| `configs/` | City list for the site, and service templates for the server. |
| `progress/earth.json` | Coverage snapshot the site's map reads. Rebuilt on deploy. |
| `docs/readme/` | The pictures on this page. |
| `runtime/traversal/saves/Earthcraft` | The one Minecraft save (not in git). |
| `runs/` | Local control state and capped scratch (not in git). |

## Docs

- [docs/PIPELINE.md](docs/PIPELINE.md) — generate, upload, install, detail; disk rules.
- [docs/PERFORMANCE.md](docs/PERFORMANCE.md) — where a tile's time goes.
- [docs/DATASET.md](docs/DATASET.md) — what is in the Hugging Face dataset.
- [docs/SITE.md](docs/SITE.md) — the map, the 3D viewer, and the view cache.
- [docs/STREET_DETAIL.md](docs/STREET_DETAIL.md) — the detail passes.
- [docs/HOSTING_AND_TERMS.md](docs/HOSTING_AND_TERMS.md) — hosting limits and data licences.
- [CONTRIBUTING.md](CONTRIBUTING.md) — code changes and compute contributions.
- [AGENTS.md](AGENTS.md) — rules for anyone (human or agent) working here.

## License

Code: [Apache 2.0](LICENSE). Map data © OpenStreetMap contributors, under the
ODbL. Other sources keep their own terms; see [NOTICE](NOTICE).

NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.
