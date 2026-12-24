# Ledger: intended and actual

The four rules, and every known place the code or the data breaks them. A change that opens, closes or alters a
gap edits its row in the same pull request. A closed gap's row is deleted.

Last full check: 2026-12-23.

## 1. The entire Earth, built by computers from data anyone can get

| Actual | Issue |
| --- | --- |
| 334 of the Earth's pages are built, 355,409 tiles of 512 m. Land needs about 570 million. At the pace of 12-12 to 12-16 (about 35,000 tiles a day) that is over 40 years, and at about 1 MB a tile it is over 500 TB. | [#157](https://github.com/EricSpencer00/earthcraft/issues/157) |
| US LiDAR is the only LiDAR. Copernicus terrain works and no plan selects it. | [#149](https://github.com/EricSpencer00/earthcraft/issues/149), [#158](https://github.com/EricSpencer00/earthcraft/issues/158) |
| No page is at full quality. San Francisco is recorded as full quality and its tiles are basic. Nothing runs `atlas_page.py detail` on its own. | [#290](https://github.com/EricSpencer00/earthcraft/issues/290) |
| Browser and `build-tiles.yml` tiles skip NAIP roof colour. | [#246](https://github.com/EricSpencer00/earthcraft/issues/246) |
| Nothing compares a visitor's tile with the runner's. The browser sends the tile's name and a GitHub runner builds and publishes it. | [#65](https://github.com/EricSpencer00/earthcraft/issues/65) |

## 2. One metre is one block

| Actual | Issue |
| --- | --- |
| The one grid holds a metre at 0.97 to 1.05 blocks in most cities, 1.14 in Singapore and up to 1.5 in the Arctic. No flat grid of a round Earth keeps it at 1 everywhere. | none |
| The two banks of the Suez and Panama canals are far apart in the save: the grid is cut there. | none |
| Pages across 180° longitude (Chukotka, Wrangel, part of Fiji) and ground beyond 85° latitude are not built. | none |
| Ground above 1,830 m needs a raised layer. `atlas_layers.py`, which writes the layers for Minecraft, is never run. | none |
| Nothing installs a page into the save. `hf_install.py` handles Chicago only, and `level.dat`, which makes the ocean, is not published. | [#286](https://github.com/EricSpencer00/earthcraft/issues/286) |

## 3. One language and one dataset; a shard is only where the one dataset continues

| Actual | Issue |
| --- | --- |
| Every published tile stands in the old per-page frames (`tiles/atlas/v3/ec1`) until `scripts/atlas_adapt.py run` has moved it into the grid and the result is uploaded. | [#285](https://github.com/EricSpencer00/earthcraft/issues/285) |
| Every reader looks for a file in shard 3, then 2, then the first. No index says where a tile is. | [#157](https://github.com/EricSpencer00/earthcraft/issues/157) |
| Two page ledgers, `ledger.json` and `breadth-ledger.json`, with 95 pages in both. The map merges them. | [#289](https://github.com/EricSpencer00/earthcraft/issues/289) |
| 6 of 331 pages marked complete miss one tile: b0433/c1269, b0451/c0833, b0737/c1629, b0883/c0548, b0884/c0549, b0958/c0761. | [#289](https://github.com/EricSpencer00/earthcraft/issues/289) |
| The map calls a basic page `Detailed` when its versions are current. | [#290](https://github.com/EricSpencer00/earthcraft/issues/290) |
| The dataset card says 42 GB and Chicago. The three shards hold 486 GB, and two cards lack the ODbL licence. | [#284](https://github.com/EricSpencer00/earthcraft/issues/284) |

## 4. No bias towards Chicago

| Actual | Issue |
| --- | --- |
| Chicago has a second layout (`tiles/v2`), its own frame, its own installer and its own file on the site (`chicago.json`). | [#269](https://github.com/EricSpencer00/earthcraft/issues/269), [#216](https://github.com/EricSpencer00/earthcraft/issues/216) |
| `world/`, 42 GB in the first shard, is the Chicago save. | [#269](https://github.com/EricSpencer00/earthcraft/issues/269) |

## How it is run

| Actual | Issue |
| --- | --- |
| Finished features sit behind switches nothing turns on: `EARTHCRAFT_ATLAS_LAYOUT`, `EARTHCRAFT_WALL_COLOUR`, `EARTHCRAFT_WALL_SHADE`. | [#269](https://github.com/EricSpencer00/earthcraft/issues/269), [#157](https://github.com/EricSpencer00/earthcraft/issues/157) |
| Large open structures become solid blocks. | [#208](https://github.com/EricSpencer00/earthcraft/issues/208) |

Tile folders were counted for every page in both ledgers; their contents were not opened. Code kept without a caller
is listed in `KNOWN` in `tests/test_reach.py`, and any other function nothing calls fails that test.
