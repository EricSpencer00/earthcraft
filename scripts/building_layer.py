"""Read a styled building shell and its photo anchors from a world that carries them."""
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np
from PIL import Image

NORMALS = {'west': (-1, 0, 0), 'east': (1, 0, 0),
           'north': (0, 0, -1), 'south': (0, 0, 1)}



def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def photo_protection(world):
    """Preserve the exact accepted photo anchors and the air in front of them."""
    if not (world/'photo-skin.json').exists():
        return [], [], None
    with zipfile.ZipFile(world/'resources.zip') as archive:
        records = json.loads(archive.read('earthcraft-skin-manifest.json'))
        colors = []
        for r in records:
            raw = archive.read(f'assets/earthcraft_skin/textures/block/face_{r["id"]}.png')
            if hashlib.sha256(raw).hexdigest() != r['texture_sha256']:
                raise ValueError('Changed photo texture')
            rgba = np.asarray(Image.open(io.BytesIO(raw)))
            colors.append(rgba[rgba[:, :, 3] == 255, :3])
    anchors = [r['cell'] for r in records]
    air = [(np.array(r['cell']) + NORMALS[r['face']]).tolist() for r in records]
    return anchors, air, np.median(np.concatenate(colors), axis=0) if colors else None


def shell_for_chunk(layer, cx, cz, height, min_y, world_offset=(0, 0)):
    zs, xs = slice(cz*16, cz*16+16), slice(cx*16, cx*16+16)
    yy = np.arange(min_y, min_y+height)[:, None, None]
    geometry_owner = layer.get('geometry_owner', layer['owner'])
    shell = ((geometry_owner[zs, xs] > 0) & (yy >= layer['floor'][zs, xs]) &
             (yy <= layer['top'][zs, xs]))
    for x, y, z in layer['protected_air']:
        x -= world_offset[0]; z -= world_offset[1]
        if x//16 == cx and z//16 == cz and min_y <= y < min_y+height:
            shell[y-min_y, z%16, x%16] = False
    return shell
