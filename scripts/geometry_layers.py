"""Deterministic topology/building separation for Minecraft geometry.

Terrain is a shallow support slab that reaches down to the lowest neighbouring
ground, so a step of any height shows a solid face instead of a gap.  Every
non-air cell above the measured ground belongs to the sparse structure layer.
Keeping the two masks formulaic avoids material or shape inference.
"""
import numpy as np


TOPOLOGY_SUPPORT_DEPTH = 2


def support_floor(ground, support_depth=TOPOLOGY_SUPPORT_DEPTH):
    """Lowest terrain cell of each column: the support depth, or one above the lowest of its 8 neighbours."""
    ground = np.asarray(ground)
    if ground.ndim != 2 or not np.issubdtype(ground.dtype, np.integer):
        raise ValueError('Ground must be a 2D integer grid')
    padded = np.pad(ground, 1, mode='edge')  # past the tile edge the column is its own neighbour
    rows, cols = ground.shape
    lowest = np.min([padded[1+dz:1+dz+rows, 1+dx:1+dx+cols]
                     for dz in (-1, 0, 1) for dx in (-1, 0, 1)], axis=0)
    return np.minimum(ground - support_depth + 1, lowest + 1)


def geometry_layer_masks(ground, min_y, height, support_depth=TOPOLOGY_SUPPORT_DEPTH, floor=None):
    ground = np.asarray(ground)
    if ground.shape != (16, 16) or not np.issubdtype(ground.dtype, np.integer):
        raise ValueError('Ground layer must be a 16x16 integer grid')
    if type(min_y) is not int or type(height) is not int or height < 1:
        raise ValueError('Invalid vertical geometry envelope')
    if type(support_depth) is not int or support_depth < 2 or support_depth > 16:
        raise ValueError('Topology support depth must be 2..16 blocks')
    if floor is None:
        floor = ground - support_depth + 1
    floor = np.asarray(floor)
    if floor.shape != (16, 16) or (floor > ground - support_depth + 1).any():
        raise ValueError('Support floor must lie at or below the support depth')
    if floor.min() < min_y or ground.max() >= min_y + height:
        raise ValueError('Ground layer exceeds the vertical geometry envelope')
    y = np.arange(min_y, min_y + height)[:, None, None]
    topology = (y <= ground) & (y >= floor)
    structures = y > ground
    return topology, structures
