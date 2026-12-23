"""Read Arnis worlds with nbtlib; inspect bounds and extract a compact playtest copy."""
import io, zlib
import re
import nbtlib


def chunks(path):
    raw = path.read_bytes()
    # Minecraft creates zero-byte placeholders for empty entity regions.
    # Expected terrain chunk counts are validated by the world verifier.
    if not raw:return
    if len(raw)<8192 or len(raw)%4096:
        raise ValueError(f'Invalid Anvil region length: {path.name}')
    occupied=set()
    for index in range(1024):
        offset = int.from_bytes(raw[index*4:index*4+3], 'big') * 4096
        if not offset:
            continue
        count=raw[index*4+3]
        if offset<8192 or not count or offset+count*4096>len(raw):
            raise ValueError(f'Anvil chunk sector outside region: {path.name}/{index}')
        sectors=set(range(offset//4096,offset//4096+count))
        if occupied&sectors:raise ValueError('Overlapping Anvil chunk sectors')
        occupied|=sectors
        length = int.from_bytes(raw[offset:offset+4], 'big')
        if not 1<length<=count*4096-4:raise ValueError('Invalid Anvil compressed chunk length')
        if raw[offset+4] != 2:
            raise ValueError('Expected zlib-compressed Arnis chunks')
        tag = nbtlib.File.parse(io.BytesIO(zlib.decompress(raw[offset+5:offset+4+length])))
        yield index, tag, raw[offset:offset+raw[index*4+3]*4096]


def read_region(path):
    if not path.exists():return {}
    match=re.fullmatch(r'r\.(-?\d+)\.(-?\d+)\.mca',path.name)
    if not match:raise ValueError('Invalid native region name')
    region=tuple(map(int,match.groups()));result={}
    for _,tag,_ in chunks(path):
        key=(int(tag['xPos']),int(tag['zPos']))
        if (key[0]//32,key[1]//32)!=region or key in result:raise ValueError('Misplaced or duplicate native chunk')
        result[key]=tag
    return result
