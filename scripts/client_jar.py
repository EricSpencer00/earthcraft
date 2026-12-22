"""The official Minecraft client.jar, for its block textures' colours. Never redistributed."""
import hashlib
import os
import urllib.request

VERSION = '1.21.10'
SHA1 = 'd3bdf582a7fa723ce199f3665588dcfe6bf9aca8'
URL = f'https://piston-data.mojang.com/v1/objects/{SHA1}/client.jar'  # where the Minecraft launcher gets it
MAX_BYTES = 64 * 2**20


def ensure(target, fetch=urllib.request.urlopen):
    """`target`, downloaded from Mojang if missing; refuses any other file."""
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f'{target.name}.{os.getpid()}.part')
        try:
            request = urllib.request.Request(URL, headers={'User-Agent': 'earthcraft/1'})
            with fetch(request, timeout=120) as response, partial.open('wb') as out:
                while chunk := response.read(1 << 20):
                    out.write(chunk)
                    if out.tell() > MAX_BYTES:
                        raise SystemExit('The client.jar download is larger than expected; stopped.')
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    if hashlib.sha1(target.read_bytes()).hexdigest() != SHA1:
        raise SystemExit(f'{target} is not the official {VERSION} client.jar')
    return target
