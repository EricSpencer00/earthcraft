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

Where it falls short of this today: [docs/LEDGER.md](docs/LEDGER.md).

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

| Layer | Basic, everywhere | Full quality, where US LiDAR exists |
| --- | --- | --- |
| Ground height | Mapzen Terrain Tiles | USGS 3DEP LiDAR |
| Buildings | Overture and OSM footprints, mapped or estimated heights | shapes measured from LiDAR |
| Roof colours | Sentinel-2 | USDA NAIP aerial photos |
| Walls, windows, doors | OSM tags and building class | adds street photos and estimated window grids |
| Trees | Meta/WRI canopy height map | each tree found in the LiDAR |
| Ground cover | ESA WorldCover and OSM areas | adds NAIP |
| Roads, rail and water | OpenStreetMap through Overture | same |

No API keys and no Google data. Every layer keeps its source and licence in
the tile's `earthcraft.json`.

## Progress

The [map](https://ericspencer.us/earthcraft/) shows every place built, live.

## Help build

Search the map for a place that is not built yet. Your browser can build it and add it to the world.
To lend a whole computer, see [docs/HOSTS.md](docs/HOSTS.md).

## How it works

1. The Earth is cut into pages about 16 km across, each split into 512 m tiles (`scripts/atlas_page.py`).
2. A page is planned from open data, then each tile is built by the generator: terrain, water, land cover,
   buildings, roads and trees, with colour from satellite and aerial photos.
3. Tiles go straight to the Hugging Face dataset (`scripts/hf_store.py`); local disk use stays capped.
4. Builders: the runner takes pages outward from the seed cities in `configs/atlas-seeds.json`, GitHub
   Actions builds pages further out, and a visitor's browser builds a tile and names it to the gateway, which
   has a GitHub runner build it again and publish that copy.

See [docs/PIPELINE.md](docs/PIPELINE.md).

## Play the world

1. Install Minecraft Java Edition 1.21.10.
2. Download the tiles you want from the dataset: `tiles/atlas/v3/ec2/<page>/<tile>/region/`, or `tiles/v2/<tile>/region/`
   for Chicago (`scripts/hf_install.py` puts Chicago's into the one save). See [docs/DATASET.md](docs/DATASET.md).

A few regions load fast. The whole world is large, so start with the places you want to see.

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
| `scripts/` | The pipeline: atlas pages, generator, store, installer, QA. |
| `dashboard/` | The website (static files, no build step). Published by GitHub Pages. |
| `tests/` | Offline Python tests and browser tests for the site. |
| `configs/` | Seed cities, data sources, the site's city list, and the spare-host setup. |
| `docs/readme/` | The pictures on this page. |
| `runtime/traversal/saves/Earthcraft` | The one Minecraft save (not in git). |
| `runs/` | Local control state and capped scratch (not in git). |

## Docs

- [docs/PIPELINE.md](docs/PIPELINE.md) — how pages and tiles are built and published.
- [docs/LEDGER.md](docs/LEDGER.md) — where the code and data differ from what is intended.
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
