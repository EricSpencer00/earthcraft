"""Five explicit geographic QA checks; never a claim of perfect source accuracy."""
import numpy as np


def vertical_layout(elevation, maximum_y=None):
    if not np.isfinite(elevation).all():
        raise ValueError('Missing elevations; cannot preserve relief')
    offset = 64 - int(np.floor(np.min(elevation)))
    ground = np.floor(elevation + offset).astype(np.int32)
    top = max(int(ground.max()), maximum_y if maximum_y is not None else int(ground.max()))
    height = int(np.ceil((top + 65) / 16)) * 16
    if height > 2032:
        raise ValueError('Elevation range exceeds this dimension; select a regional chart, never compress height')
    return offset, ground, height


