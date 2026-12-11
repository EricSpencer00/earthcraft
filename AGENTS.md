# Earthcraft agent rules

These apply to every agent (Codex, Claude, scripts) working on Earthcraft.

## Runner and budget

Use free, keyless open data only. Tiles are built on the owner's local machine at no cost.

- **No paid compute.** Do not start paid cloud instances. Start one only on the owner's explicit word,
  with a stated spend ceiling.
- Preserve existing disks, snapshots, checkpoints and published Hugging Face data. Do not cancel or
  delete a persistent cloud request or its instance without the owner's word.
- A second runner may join when it is free. Give each runner a share (`EARTHCRAFT_SHARD=i/N`) while
  both run.

## One of everything

- **One checkout** per machine. Do not create clones, worktrees, or copies of this repository anywhere
  under a home directory. Work on a branch in that checkout. If a tool insists on an isolated copy, put
  it under a temporary directory and delete it before you finish.
- **One save:** `runtime/traversal/saves/Earthcraft`, opened by the launcher profile
  "Earthcraft — Geographic Explorer". It is the canonical placement of terrain and buildings. Do not
  create other saves, playtest profiles, or `worlds/` copies. Never write to the save while Minecraft
  holds `session.lock`.
- **One dataset, in shards:** [`EricSpencer00/earthcraft`](https://huggingface.co/datasets/EricSpencer00/earthcraft)
  on Hugging Face is the only durable store for generated data. Hugging Face caps a repository at
  1,000,000 files, so `scripts/hf_store.py` continues it in numbered shards
  (`EricSpencer00/earthcraft-shard-2`, `-shard-3`, ...): uploads go to the newest shard, and when the
  Hub refuses a commit as over the limit, hf_store opens the next shard by itself and carries on.
  Readers find a path in the newest shard that has it ([docs/DATASET.md](docs/DATASET.md#shards)).
  Do not create any other datasets, and never create a shard by hand.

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
