# Earthcraft agent rules

These apply to every agent (Codex, Claude, scripts) working on Earthcraft.

## Goal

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

Work that does not serve this goal, or adds a second way to do something the project already does, does not land.

## Runner and budget

Use free, keyless open data only. Tiles are built on the owner's local machine at no cost.

- **No paid compute.** Do not start paid cloud instances. Start one only on the owner's explicit word,
  with a stated spend ceiling.
- Preserve existing disks, snapshots, checkpoints and published Hugging Face data. Do not cancel or
  delete a persistent cloud request or its instance without the owner's word.
- A second runner may join when it is free. Give each a share nobody has
  (`EARTHCRAFT_SHARE=i/N`, [docs/HOSTS.md](docs/HOSTS.md)).

## One of everything

- **One checkout** per machine. Do not create clones, worktrees, or copies of this repository anywhere
  under a home directory. Work on a branch in that checkout. If a tool insists on an isolated copy, put
  it under a temporary directory and delete it before you finish.
- **One save:** `runtime/traversal/saves/Earthcraft`, opened by the launcher profile
  "Earthcraft — Geographic Explorer". It is the canonical placement of terrain and buildings. Do not
  create other saves, playtest profiles, or `worlds/` copies. Never write to the save while Minecraft
  holds `session.lock`.
- **One dataset, in shards:** [`EricSpencer00/earthcraft`](https://huggingface.co/datasets/EricSpencer00/earthcraft)
  on Hugging Face is the only durable store for generated data. The public Hub has historically
  refused some repository commits after reporting 1,000,000 files; Earthcraft observed that refusal,
  so the published dataset continues in numbered shards
  (`EricSpencer00/earthcraft-shard-2`, `-shard-3`, ...). Normal Earthcraft uploads are pinned to the
  existing current shard 5 and fail closed on a full or missing target; they never create or roll into
  another shard. Readers find a path in the newest existing shard that has it
  ([docs/DATASET.md](docs/DATASET.md#shards)).
  Do not create any other datasets, and never create a shard by hand.

## Ledger

[docs/LEDGER.md](docs/LEDGER.md) lists every place the code or the data differs from what these docs intend.
Read it before starting. A change that opens, closes or alters a gap edits its row in the same pull request.
Code nothing calls does not land: `tests/test_reach.py` fails on it.

## Commits

- No `Co-authored-by` trailers: `scripts/public_tree_check.py` fails CI if any commit message in
  history contains one.

## Storage

- Never write to or depend on external drives.
- Write generated data straight to Hugging Face with `scripts/hf_store.py`: small batch into capped
  local scratch → verify → commit → confirm remote hash → delete local. Never stage bulk data locally.
- Every write path needs a byte cap and a free-space floor, checked before writing. Write each file
  once. Keep Hugging Face client caches bounded and inside guarded scratch.
- Scratch lives under `runs/scratch/<task>/` (gitignored) and is deleted when the task ends.

## Data

- Public data must not contain player data (`playerdata/`, `stats/`, `advancements/`, `level.dat`
  `Data.Player`).
- Street-level imagery: Mapillary, Panoramax, and municipal open data only. Never Google Street View
  or Google map tiles; their terms forbid extraction.
- Keep source attribution and licence with every derived layer.
