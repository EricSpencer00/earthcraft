# Hyper building

The block viewer's **Hyper** button rebuilds one building at full detail. Turn it on and tap a building:
the browser reads every open record of that building, then redraws it inside the tile, on the tile's own 1 m
grid, with its real outline, parts, roof shape, storeys, windows, doors, materials and colours. Nothing
changes in the pipeline or the dataset. The edit lives in that page view only, and it goes away when the
viewer loads another place or the button is turned off.

Code: `dashboard/hyper-building.mjs` (the plan, pure and tested), `dashboard/hyper-sources.mjs` (requests),
and the wiring in `dashboard/chunk-viewer.mjs`. Tests: `tests/hyper_building.mjs` and the Hyper case in
`tests/blocks_browser.mjs`.

## Sources

Every source is free, keyless and open, and answers the browser directly with CORS headers. No request
carries a cookie.

| Source | What it gives | Licence |
| --- | --- | --- |
| OpenStreetMap, through Overpass | Outline, `building:part` volumes, Simple 3D Buildings tags (`height`, `min_height`, `building:levels`, `roof:shape`, `roof:height`, `roof:direction`, `roof:orientation`, materials, colours), entrances, shops inside | ODbL |
| The tile | Lidar height of every column, ground level, the wall and roof blocks it already drew (from aerial colour), the roads around it | as the tile |
| Cook County Assessor (Socrata `pabr-t5kh`, `x54s-btds`) | Storeys, exterior wall, roof construction, porch, fireplaces, attic, year built | Cook County Open Data terms |
| NYC PLUTO (Socrata `64uk-42ks`) | Floors, year built, building class | NYC Open Data terms |
| Wikidata | Floors (P1101), height (P2048) | CC0 |
| Panoramax | 360° street photos within 45 m: wall colour | each photo's own licence, credited with its author |

Zillow and Google Street View are not used: their terms forbid extraction. The assessor records are the
open equivalent of a listing, and Panoramax is the open street-level imagery the rest of the project uses
(see `AGENTS.md`). Mapillary needs a key, so it is not used.

A source that fails or times out (15 s, 4 MiB cap) is skipped and named in the status line. OpenStreetMap
is the only required source.

## Which record wins

| Fact | Order |
| --- | --- |
| Outline and parts | OpenStreetMap. Where parts overlap, the tallest claims the cells. Cells no part covers form one more volume. |
| Height and eave | Lidar when more than half the volume is measured; then OSM `height`, Wikidata or assessor records, then storeys × 3 m (houses) or 3.5 m. |
| Roof shape | OSM `roof:shape`; then the assessor (tar and gravel = flat). A recorded flat roof stays flat over the lidar, and only rooftop structures at least 2 m tall stand on it. With no tag, the lidar roof is fitted to gabled, gabled across, hipped, pyramidal and skillion in four directions, and the best fit is kept when its trimmed RMS error is at most max(0.8 m, a quarter of the roof height). Otherwise the measured roof is kept, smoothed. |
| Storeys | OSM `building:levels` or the assessor. When they disagree over a measured eave, the one closer to 3.2 m per storey wins. |
| Wall material | OSM `building:material`, the assessor's exterior wall, the tile's wall family, then siding (houses) or brick. |
| Wall colour | Panoramax photos, OSM `building:colour`, the tile's wall block, the material's default. |
| Roof colour | OSM `roof:colour`, the tile's roof block (aerial), the roof material. |
| Doors | OSM entrances within 2.5 m of a wall; otherwise one door in the wall that faces the most road. |

Records about a parcel describe the main volume (the largest), never a tower or a porch part. Parts take the
building's look tags unless they name their own; they never take its height.

## Building it

1. **Survey.** Ground is the 25th percentile of the columns in a 3-block ring around the outline. Columns
   one or two blocks outside it that stand at least 2 m above ground while the next column out does not are
   the tile's old copy of the building, drawn wider than the outline. They are cleared. Tree canopy over the
   roof does not count as roof.
2. **Columns.** Each cell gets its volume, bottom (`min_height`), eave and roof surface. Roof surfaces round
   to half blocks; slopes steeper than a stair, and measured structures, round to whole blocks.
3. **Facade.** Corners stay solid. Windows follow a rhythm centred on each wall: every 3 m on houses and
   every 2 m elsewhere, one or two rows per storey. Office and tall buildings get a curtain wall with
   mullions every 3 m. Shops get glass on the ground floor and a sign band. Masonry blocks get a band course
   at each floor. Floor slabs show through the windows. Monuments, towers, silos and tanks stay solid.
4. **Roof.** Stairs only where the slope runs one way; slabs for half steps; a parapet around flat roofs;
   eaves one block out on pitched roofs, only into air. A chimney when the assessor counts a fireplace, a
   porch when it records one.
5. **Colour.** Each colour is matched in CIELAB to the nearest block and, when one block is not close enough,
   an ordered dither with a second block at most ΔE 14 away. Trim is a block from the same family about
   14 L lighter or darker.
6. **Write.** The original chunks are kept before the first edit; the edited chunks and their neighbours
   are remeshed.

### Wall colour from photos

A Panoramax photo's reported heading is registered against the tile itself. The skyline seen in the photo
(sky is bright blue or bright grey) is matched within ±15° to the skyline the world casts from a camera
2 m above the street. The photo then samples the building's visible wall faces 3 to 30 m away, rejects sky
and clutter, and the median colour wins when at least 40 samples come from at least 8 wall cells. The
author, licence and a link to every photo used are shown.

## Interface

- **Hyper** in the toolbar toggles the mode (`aria-pressed`). While it is on, a tap rebuilds the building
  under it. Turning it off restores every rebuilt chunk.
- The status line names the building, its sources, storeys, roof and block count.
- The details panel's **Hyper building** section lists the building (linked to OpenStreetMap), storeys,
  height, roof, walls, entrances, the parcel record, Wikidata, the photos with their authors, and the
  licence of every source used.
- The URL keeps `hyper=x,z;…` (up to 8 buildings) and `frame`, so a link reopens the same rebuilt view.
- Scripts read `window.__earthcraftHyper` (`status`: `building`, `done`, `none` or `error`) and
  `body[data-hyper-status]`.

## Limits

- The viewer must know where its blocks are on Earth: the Chicago frame or an atlas page. A custom `base`
  needs `frame=chicago` or `frame=bNNNN/cNNNN`.
- Up to 60,000 cells per building.
- Assessor records cover Cook County and New York City. Elsewhere the build uses OpenStreetMap, the tile
  and Wikidata.
- Photo colour needs a 360° Panoramax photo with a heading within 45 m; most streets have none yet.
- Interiors are not modelled beyond floor slabs seen through windows.
