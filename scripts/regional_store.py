"""Read task-generated regional Anvil files, raw or in the legacy gzip form.

The one-pass generator keeps raw r.X.Z.mca; worlds compacted by the retired
external-drive worker (r.X.Z.mca.gz, byte-exact gzip) remain readable.
"""
import gzip
import hashlib
from pathlib import Path



def region_bytes(path):
    path=Path(path)
    return path.read_bytes() if path.exists() else gzip.decompress(path.with_suffix('.mca.gz').read_bytes())


def region_hashes(world):
    region=Path(world)/'region'
    names={p.name.removesuffix('.gz') for p in region.glob('r.*.*.mca*') if p.name.endswith(('.mca','.mca.gz'))}
    return {name:hashlib.sha256(region_bytes(region/name)).hexdigest() for name in sorted(names)}


