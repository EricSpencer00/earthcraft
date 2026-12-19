"""Roof top heights for one building footprint, by OSM/Overture roof:shape.

A pure grid function: given the footprint as a boolean mask, a roof shape and the roof height in
metres, return the roof top per cell (NaN outside the footprint). metric_world calls it only when
EARTHCRAFT_ROOF_SHAPES=1; the building layer keeps its flat roof by default until the page model
version is bumped (issue #158, step 1).
Shapes: flat, gabled, hipped, pyramidal, dome. Unknown shapes are flat, as OSM does.
"""

import numpy as np
from scipy import ndimage

SHAPES = ('flat', 'gabled', 'hipped', 'pyramidal', 'dome')


def roof_tops(footprint, shape, height):
    """Roof top height (m) per cell of a boolean footprint; NaN outside it."""
    mask = np.asarray(footprint, dtype=bool)
    tops = np.full(mask.shape, np.nan, dtype=float)
    if not mask.any():
        return tops
    height = float(height)
    if shape not in SHAPES or shape == 'flat' or height <= 0:
        tops[mask] = max(height, 0.0)
        return tops
    rows, cols = np.nonzero(mask)
    span_y = rows.max() - rows.min() + 1
    span_x = cols.max() - cols.min() + 1
    if shape == 'gabled':
        # The ridge runs along the longer side, so the slope is measured across the shorter side.
        sampling = (1.0, 1e6) if span_x >= span_y else (1e6, 1.0)
        depth = ndimage.distance_transform_edt(mask, sampling=sampling)
        top = depth / depth.max()
    elif shape == 'hipped':
        # A ridge as long as the footprint minus the short half-width: the slope stops at half the short side.
        depth = ndimage.distance_transform_edt(mask)
        half_short = min(span_y, span_x) / 2.0
        top = np.minimum(depth / half_short, 1.0)
    elif shape == 'pyramidal':
        depth = ndimage.distance_transform_edt(mask)
        top = depth / depth.max()
    else:  # dome
        depth = ndimage.distance_transform_edt(mask)
        r = np.clip(depth / depth.max(), 0.0, 1.0)
        top = np.sqrt(np.clip(1.0 - (1.0 - r) ** 2, 0.0, 1.0))
    tops[mask] = height * top[mask]
    return tops
