// Read one member of a public, stored (uncompressed) ZIP with HTTP Range requests, without fetching the
// whole archive. This is the browser side of scripts/atlas_pack.py (issue #157): a v4 page part holds
// one tile's files as stored members, so a viewer reads a single tile with a few small ranges:
// the end record, the central directory, then the member's own bytes.
// Only what this reader needs is supported: a single disk, no ZIP64, method 0 (stored). Anything else
// throws, and callers fall back to the v3 tile folder as before.

const EOCD=0x06054b50,CENTRAL=0x02014b50,LOCAL=0x04034b50,EOCD_MIN=22,EOCD_SEARCH=EOCD_MIN+0xffff;
const MAX_DIRECTORY=8*2**20,MAX_MEMBER=256*2**20;
const CRC_TABLE=Array.from({length:256},(_,n)=>{
  let c=n;for(let k=0;k<8;k++)c=c&1?0xedb88320^(c>>>1):c>>>1;return c>>>0;
});

export function crc32(bytes){
  let c=0xffffffff;
  for(let i=0;i<bytes.length;i++)c=CRC_TABLE[(c^bytes[i])&0xff]^(c>>>8);
  return (c^0xffffffff)>>>0;
}

// One ranged GET. The server must answer 206 with a Content-Range that starts where asked.
async function ranged(fetcher,url,start,end){
  const response=await fetcher(url,{headers:{Range:`bytes=${start}-${end}`},credentials:'omit',cache:'no-cache'});
  if(response.status!==206)throw Error(`The archive did not answer a byte range (${response.status}).`);
  const match=/^bytes (\d+)-(\d+)\/(\d+)$/.exec(response.headers?.get('content-range')||'');
  if(!match||Number(match[1])!==start)throw Error('The archive answered a different byte range.');
  const bytes=new Uint8Array(await response.arrayBuffer());
  if(bytes.length!==end-start+1)throw Error('The archive answered a short byte range.');
  return {bytes,total:Number(match[3])};
}

const view=bytes=>new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
const text=bytes=>new TextDecoder().decode(bytes);

// The bytes of member `name` in the archive at `url`, or null when the archive has no such member.
// Throws for anything that is not a stored, single-disk ZIP the reader can check.
export async function zipMember({fetch:fetcher=(...a)=>globalThis.fetch(...a),url,name,limit=MAX_MEMBER}){
  // 1. The end-of-central-directory record sits in the last 64 KiB (a comment may follow it).
  const length=await sizeOf(fetcher,url),tailStart=Math.max(0,length-EOCD_SEARCH);
  const tail=(await ranged(fetcher,url,tailStart,length-1)).bytes,t=view(tail);
  let eocd=-1;
  for(let i=tail.length-EOCD_MIN;i>=0;i--)if(t.getUint32(i,true)===EOCD){eocd=i;break;}
  if(eocd<0)throw Error('The archive has no end record.');
  const entries=t.getUint16(eocd+10,true),size=t.getUint32(eocd+12,true),offset=t.getUint32(eocd+16,true);
  if(t.getUint16(eocd+4,true)!==0||t.getUint16(eocd+6,true)!==0||entries===0xffff||size===0xffffffff||offset===0xffffffff)
    throw Error('The archive uses features this reader does not read (multi-disk or ZIP64).');
  if(size>MAX_DIRECTORY)throw Error('The archive directory is larger than expected.');
  if(offset+size>tailStart+eocd)throw Error('The archive directory is not where its end record says.');

  // 2. The central directory: one record per member.
  const directory=(await ranged(fetcher,url,offset,offset+size-1)).bytes,d=view(directory);
  let at=0,hit=null;
  for(let n=0;n<entries;n++){
    if(at+46>directory.length||d.getUint32(at,true)!==CENTRAL)throw Error('The archive directory is damaged.');
    const method=d.getUint16(at+10,true),crc=d.getUint32(at+16,true),packed=d.getUint32(at+20,true),plain=d.getUint32(at+24,true);
    const nameLength=d.getUint16(at+28,true),extra=d.getUint16(at+30,true),comment=d.getUint16(at+32,true),local=d.getUint32(at+42,true);
    const member=text(directory.subarray(at+46,at+46+nameLength));
    if(member===name){hit={method,crc,packed,plain,local};break;}
    at+=46+nameLength+extra+comment;
  }
  if(!hit)return null;
  if(hit.method!==0||hit.packed!==hit.plain)throw Error(`${name} is compressed; this reader reads stored members only.`);
  if(hit.plain>limit)throw Error(`${name} is larger than expected.`);

  // 3. The member's own local header gives where its data starts (its name and extra may differ from the directory's).
  const header=(await ranged(fetcher,url,hit.local,hit.local+29)).bytes,h=view(header);
  if(h.getUint32(0,true)!==LOCAL)throw Error('The archive local header is damaged.');
  const start=hit.local+30+h.getUint16(26,true)+h.getUint16(28,true);
  const data=hit.plain?(await ranged(fetcher,url,start,start+hit.plain-1)).bytes:new Uint8Array(0);
  if(crc32(data)!==hit.crc)throw Error(`${name} does not match its archive checksum.`);
  return data;
}

// A fetch for the region reader that answers one tile's region from its v4 part (issue #157). A request whose
// URL `matches` is answered from the stored member `member` of the archive at `url`: the member is read once
// (zipMember), then each Range is sliced from it. Every other request goes to `fetch` unchanged, and so does
// every request when the member cannot be read (missing, damaged, not stored), so callers keep the v3 folder.
export function archiveFetch({fetch:fetcher=(...a)=>globalThis.fetch(...a),url,member,matches}){
  let read=null;
  return async(target,init={})=>{
    if(!matches(String(target)))return fetcher(target,init);
    read??=zipMember({fetch:fetcher,url,name:member}).catch(()=>null);
    const data=await read;
    if(!data)return fetcher(target,init);
    const range=/^bytes=(\d+)-(\d*)$/.exec(init.headers?.Range||'');
    if(!range)return new Response(data,{status:200});
    const start=Number(range[1]);
    if(start>=data.length)return new Response(null,{status:416,headers:{'Content-Range':`bytes */${data.length}`}});
    const end=Math.min(range[2]===''?data.length-1:Number(range[2]),data.length-1);
    return new Response(data.slice(start,end+1),{status:206,headers:{'Content-Range':`bytes ${start}-${end}/${data.length}`}});
  };
}

// The archive's length from one ranged request for its last byte (Content-Range carries the total).
async function sizeOf(fetcher,url){
  const response=await fetcher(url,{headers:{Range:'bytes=-1'},credentials:'omit',cache:'no-cache'});
  if(response.status!==206)throw Error(`The archive did not answer a byte range (${response.status}).`);
  response.body?.cancel?.().catch?.(()=>{});
  const match=/\/(\d+)$/.exec(response.headers?.get('content-range')||'');
  if(!match)throw Error('The archive did not say how long it is.');
  return Number(match[1]);
}
