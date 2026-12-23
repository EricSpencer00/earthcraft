"""Building regularization: keep the scan's placement, emit clean closed volumes.

The canonical save places buildings well (footprint position, roof heights)
but many downtown shells are sparse LiDAR voxels: walls with holes, thin
slabs, interior clutter and floating fragments. This pass rebuilds each mapped
footprint as a closed volume whose *heights come from the save itself*:

* roof height per column = highest existing solid voxel in that column,
  de-spiked with a 3x3 then 5x5 median (tiers and setbacks survive, single
  stray voxels do not); unobserved columns take the nearest observed height;
* walls are solid from ground to roof on the footprint outline and on every
  step down to a lower tier; the roof is a one-block plate; interiors are air;
* interior clutter below the roof is removed; nothing above the roof is
  removed (antennas, spires and penthouses stay as scanned);
* floating fragments outside every footprint (components that never touch
  the ground and are small) are removed;
* new wall/roof blocks reuse the building's own dominant existing material,
  so appearance is unchanged until the facade layer recolours it.

Every edit carries the block it replaces (layer precondition), so the pass is
reversible. Footprints with too few observed columns are left untouched.
Geometry changes are a separate layer with their own receipt, never mixed into
the appearance layers.
"""


AIR = 'minecraft:air'


OPEN_STRUCTURE_MAN_MADE = ('tower', 'mast', 'crane')


def open_structure(tags):
    """True for tall open structures that footprint sources tag as buildings (Ferris wheels, towers, masts, cranes).

    Their legs and rings are drawn from the scan points, never as a closed shell.
    """
    tags = tags or {}
    return tags.get('attraction') == 'big_wheel' or tags.get('man_made') in OPEN_STRUCTURE_MAN_MADE


