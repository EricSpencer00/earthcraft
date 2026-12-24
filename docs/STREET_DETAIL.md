# Street detail

Detail passes add trees and facades on top of the
generated world. Each pass writes a **layer**: a list of block edits, each with
its source. Layers are applied to **copies** of region files, never to the open
save. A layer can be undone, because every edit records what it replaced.

The generator runs these passes on every full-quality tile:

| Script | Layer | What it does |
| --- | --- | --- |
| `detail_trees.py` | `trees` | Places trees from the LiDAR canopy height model. |
| `regional_facades.py` | `facades` | Recolours outer walls only. Never adds or removes blocks. |

`detail_apply.py` writes layers into region copies, and `detail_render.py` renders before/after images.

Mapped heritage buildings (OSM `historic`, `heritage`, `ref:nrhp`, or churches and
similar) are protected like `--protect-osm`: no layer touches them, so their
scanned windows, battlements and ornament survive. Grass, sand or
orthophoto-green blocks inside the carriageway are resurfaced with the nearby
road block.

## Sources

USGS 3DEP LiDAR (public domain), OpenStreetMap (ODbL), City of Chicago open
data (city terms), Panoramax and Mapillary street photos (CC BY-SA), and for
landmarks Wikimedia Commons photos (licence recorded per photo). Never
Google Street View or Google map tiles. The City streetlight data has no stated
licence, so it has its own `streetlights` layer and can be left out.

## Layer format (`detail/<layer>/v1/`)

```
```
manifest.json                 schema earthcraft.detail-layer.v1, frame, sources[], regions{r.X.Z:{path,bytes,sha256,edits,chunks}}, report
regions/r.<rx>.<rz>.jsonl.gz  line 1: {"schema":"earthcraft.detail-region.v1","region":[rx,rz],"palette":[...]}
                              then one line per chunk: {"c":[cx,cz],"x":[..],"y":[..],"z":[..],"p":[..],"q":[..],"s":[..]}
```
```

- `x`, `z` are inside the chunk (0–15); `y` is the world height.
- `p` is the new block (index into the palette).
- `q` is the block expected there now; `-1` means air. If the block changed
  (for example a player built there), the edit is skipped.
- `s` is the source (index into `manifest.sources`).

## Applying safely

`detail_apply.py` refuses to write into its input folder or into any folder
that holds `level.dat` or `session.lock`. All writes go through a byte cap and
a free-space floor. Untouched chunks keep their original bytes; edited chunks
are relit by the game. Every output file is re-read and checked.

## Measured facades on Earth tiles

`atlas_page.py detail` runs facades with `--street-photos` (`street_photos.py`). Per tile it searches
Panoramax (keyless) and, when `MAPILLARY_TOKEN` is set, Mapillary, within 30 m of the tile, keeps one photo
per 6 m (newest first, at most 300) and downloads each one's 2048 px rendition into tile scratch. Only 360°
panoramas and photos with a published field of view are used.

Each photo's heading is registered against the tile's own skyline: the modelled skyline from the voxel world
is compared with the photo's sky edge over ±15°, and a photo whose median error stays above 3° is rejected.
Exposed wall cells at least 3 m above the ground, facing the camera and within 30 m, are projected into the
photo. A cell counts only if the ray from the camera reaches it without crossing another block. A building
with 40 samples from 8 or more cells gets the median of its lit-wall pixels (40th–95th lightness percentile,
foliage dropped) as its wall, mapped to the nearest flat block in CIELAB. That measured colour beats tags,
records and styles. Windows and doors keep their estimated grid.

The facade receipt (`facades.street_photos`) records the search, each photo's registration or rejection,
and per building the photos, authors and licences used. A tile credits Panoramax or Mapillary in
`attribution` only when a measured wall used one of their photos.

## A building measured from photos

[photoscan](https://github.com/EricSpencer00/photoscan) rebuilds one building from overlapping open photos,
anchored to USGS LiDAR. `photo_layer.py` turns its export into a `photos` layer. This is run by hand, for a
landmark; no tile build runs it.

```
photoscan lidar --near LAT,LON --frame frame.json --project auto --out LIDAR      # in photoscan, first step
PYTHONPATH=scripts python scripts/photo_layer.py --export EXPORT --regions COPY/region --frame frame.json --out detail/photos
PYTHONPATH=scripts python scripts/detail_apply.py --regions COPY/region --layer detail/photos --out STAGED/region
```

`frame.json` holds the world's `crs`, `west`, `north` and `vertical_offset_m`. Giving it to photoscan's first
step makes every export cell one block here; an export on any other grid is refused, never resampled.

The scan keeps priority. A photo voxel on or beside a scanned wall colours that wall, and only while it is
still the generic block. A new block is added only where the world has no structure within one block. An
export is refused when its median distance to the LiDAR is over 1.5 m, its coverage is over 2.5 m, its
heading is unconfirmed or more than 45° from the photos' geotags, or a photo has no author or licence.

photoscan collects openly licensed photos from Wikimedia Commons, which AGENTS.md allows for landmarks. The layer
manifest lists every photo's author, licence and link; keep that list with anything made from the layer. Many
Commons photos are CC BY-SA, and those terms have not been checked against the dataset's ODbL yet.

## Mapillary

When a token exists, keep it in the `MAPILLARY_TOKEN` environment variable,
never in git or logs. Mapillary map features (lamps, hydrants, benches,
crosswalks) map onto the street furniture kinds, deduplicated against OSM
within 2.5 m. Keep Mapillary-derived data in its own layer.
