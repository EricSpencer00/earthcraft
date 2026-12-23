# Dataset

Everything Earthcraft generates lives in one public Hugging Face dataset:
[EricSpencer00/earthcraft](https://huggingface.co/datasets/EricSpencer00/earthcraft).
Nothing bulky is kept anywhere else.

Start at `catalog.json`. It lists the main files with their size and SHA-256.
Pin a commit when you read it, and read every other file at that same commit.

| Folder | What is in it |
| --- | --- |
| `catalog.json` | Entry point: what exists and where. |
| `world/` | The playable save. |
| `tiles/` | Every generated 512 m tile, one folder per tile. |
| `detail/` | Detail layers (trees, streets, buildings, water) as block edits. |
| `qa/` | Visual QA runs: rendered samples and scores. |
| `sources/` | Indexes built from source data (OSM roads, building footprints) and the player-free world templates (`sources/templates/v1/`). |
| `contributions/` | One manifest per merged compute contribution (who, git SHA, tiles, SHA-256s). |
| `archive/` | Install backups and old worker state. |
| `snapshots/`, `releases/` | Older full-save snapshot and earlier releases. |

## Shards

Hugging Face allows at most 1,000,000 files in one repository. The main dataset
reached that on 2026-12-09, so it continues in numbered shards with the same
layout: `EricSpencer00/earthcraft-shard-2`, then `-shard-3`, and so on.
`scripts/hf_store.py` writes to the newest shard and opens the next one by
itself when the Hub refuses a commit as over the limit. Nothing already
published moves.

A file lives in one shard only, except small files that are rewritten (such as
`tiles/atlas/v3/ec2/ledger.json`), whose newest copy is in the newest shard. To
read a path, look in the newest shard first, then the older ones, down to the
main dataset. `DatasetReader` in `hf_store.py` does this; a pinned commit is a
commit of one repository, so read it from that repository only.

## world/

- `world/region/<bx>/r.X.Z.mca` — raw Minecraft region files. `bx` is
  `floor(X / 16)`, which keeps each folder under 10,000 files.
- `world/index/regions.json` — every region with its size, SHA-256, and a map
  of which chunks it holds.
- `world/manifest.json` — every file in the save, with hashes and the
  coordinate frame.
- `world/meta/` — `level.dat` and other save files, with all player data removed.

Region files can be read one chunk at a time with HTTP Range requests. The 3D
viewer does this.

## tiles/

Every layer has one name. Code, the site, commit titles and these docs use the
name; the path is defined once, in `scripts/layers.py` and
`dashboard/layers.mjs` (a test keeps them equal). Paths never move once
published, so each keeps its version number.

| Name | Path | What it holds |
| --- | --- | --- |
| Earth | `tiles/atlas/v3/ec2/xPX/zPZ/<tx>_<tz>/` | Whole-Earth atlas pages; `ledger.json` lists every page. Being built. |
| Earth, per-page frames | `tiles/atlas/v3/ec1/bBBBB/cCCCC/<tx>_<tz>/` | An archive: each page has its own frame, so tiles of two pages do not line up. |
| Chicago | `tiles/v2/<tx>_<tz>/` | The Chicago frame, with LiDAR, trees and facades. Scan upgrades keep the base build under `lq/`. |
| Lake | `lake/v1/` | Lake Michigan bathymetry; the site builds lake tiles from it. |
| Legacy | `tiles/v1/` | Frozen tar packages, read only by the installer. |

Each tile folder holds `tile.json`, its region data and how it was made. Tile
commits are titled `Generate <path>: <n> tile(s) <ids>`; an Earth commit names
its page, as in `Generate tiles/atlas/v3/ec2/x-887/z-619: 24 tile(s) ...`.
Commits before 2026-12-18 title Earth tiles `Generate tiles/v2` too.

## detail/

`detail/<layer>/v1/` holds one layer: a `manifest.json` and one gzip JSON-lines
file per region. Each line lists block edits for one chunk. See
[STREET_DETAIL.md](STREET_DETAIL.md).

## Coverage

Pages grow outward from cities on every continent. Chicago's tiles are complete and no longer change. A tile
that is not listed has not been generated yet; it is not empty land.

## Rules

- No player data: no `playerdata/`, `stats/`, `advancements/`, or player in `level.dat`.
- Every derived layer keeps its source and licence.
- The world includes OpenStreetMap data, so it is under the ODbL 1.0.
