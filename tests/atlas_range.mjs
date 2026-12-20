import assert from 'node:assert/strict';
import {zipMember,crc32,archiveFetch} from '../dashboard/atlas-range.mjs';

// A stored ZIP written by Python's zipfile (ZIP_STORED): members 20_1/tile.json, 20_1/region/r.20.1.mcp
// (bytes 0..63) and 21_1/tile.json. Embedding it keeps the reader checked against real writer output.
const ZIP=Uint8Array.from(Buffer.from('UEsDBBQAAAAAABWilF36tGdqDAAAAAwAAAAOAAAAMjBfMS90aWxlLmpzb257ImZpbGVzIjpbXX1QSwMEFAAAAAAAFaKUXYzODhBAAAAAQAAAABYAAAAyMF8xL3JlZ2lvbi9yLjIwLjEubWNwAAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0+P1BLAwQUAAAAAAAVopRdtGZKiQsAAAALAAAADgAAADIxXzEvdGlsZS5qc29uc2Vjb25kIHRpbGVQSwECFAMUAAAAAAAVopRd+rRnagwAAAAMAAAADgAAAAAAAAAAAAAAgAEAAAAAMjBfMS90aWxlLmpzb25QSwECFAMUAAAAAAAVopRdjM4OEEAAAABAAAAAFgAAAAAAAAAAAAAAgAE4AAAAMjBfMS9yZWdpb24vci4yMC4xLm1jcFBLAQIUAxQAAAAAABWilF20ZkqJCwAAAAsAAAAOAAAAAAAAAAAAAACAAawAAAAyMV8xL3RpbGUuanNvblBLBQYAAAAAAwADALwAAADjAAAAAAA=','base64'));
const URL_ZIP='https://example.test/part-00000.zip';

// A fake Hub that answers byte ranges like a CDN: 206 with Content-Range, or 416 when unsatisfiable.
function server(bytes,{log=[],ranges=true}={}){
  return async(url,init={})=>{
    assert.equal(url,URL_ZIP);
    assert.equal(init.credentials,'omit');
    const range=/^bytes=(-?\d+)(?:-(\d+))?$/.exec(init.headers?.Range||'');
    assert.ok(range,'every read is a byte range');
    if(!ranges)return {status:200,headers:{get:()=>null},arrayBuffer:async()=>bytes.slice().buffer};
    let start,end;
    if(range[1].startsWith('-')){const n=Number(range[1]);start=Math.max(0,bytes.length+n);end=bytes.length-1;}
    else{start=Number(range[1]);end=range[2]===undefined?bytes.length-1:Number(range[2]);}
    log.push([start,end]);
    const slice=bytes.slice(start,end+1);
    return {status:206,headers:{get:name=>name.toLowerCase()==='content-range'?`bytes ${start}-${end}/${bytes.length}`:null},
      arrayBuffer:async()=>slice.buffer,body:{cancel:async()=>{}}};
  };
}

const text=bytes=>new TextDecoder().decode(bytes);

// crc32 matches the standard check value
assert.equal(crc32(new TextEncoder().encode('123456789')),0xcbf43926);

// A member is read by its name, with ranged reads only
{
  const log=[];
  const tile=await zipMember({fetch:server(ZIP,{log}),url:URL_ZIP,name:'20_1/tile.json'});
  assert.equal(text(tile),'{"files":[]}');
  const region=await zipMember({fetch:server(ZIP),url:URL_ZIP,name:'20_1/region/r.20.1.mcp'});
  assert.deepEqual(Array.from(region),Array.from({length:64},(_,i)=>i));
  const second=await zipMember({fetch:server(ZIP),url:URL_ZIP,name:'21_1/tile.json'});
  assert.equal(text(second),'second tile');
  // A member costs a fixed handful of ranged reads (length, end record, directory, local header, data),
  // whatever the archive's size, rather than one read per member or a whole-archive download.
  assert.ok(log.length<=5,`${log.length} ranged reads for one member`);
}

// A name the archive does not hold answers null
assert.equal(await zipMember({fetch:server(ZIP),url:URL_ZIP,name:'22_1/tile.json'}),null);
assert.equal(await zipMember({fetch:server(ZIP),url:URL_ZIP,name:'0_1/tile.json'}),null);

// A server that ignores Range is refused, not read whole
await assert.rejects(zipMember({fetch:server(ZIP,{ranges:false}),url:URL_ZIP,name:'20_1/tile.json'}),/byte range/);

// A member whose bytes changed fails its checksum
{
  const bad=ZIP.slice();
  const at=Buffer.from(bad.buffer,bad.byteOffset,bad.length).indexOf('{"files"');
  assert.ok(at>0);
  bad[at]=0x5b; // the '{' of 20_1/tile.json's data becomes '['
  await assert.rejects(zipMember({fetch:server(bad),url:URL_ZIP,name:'20_1/tile.json'}),/checksum/);
}

// A compressed member is refused: this reader reads stored members only
{
  const deflated=ZIP.slice();
  // Patch the central directory method of 20_1/tile.json (offset 10 of its record) to 8 (deflate).
  const central=deflated.findIndex((b,i)=>b===0x50&&deflated[i+1]===0x4b&&deflated[i+2]===0x01&&deflated[i+3]===0x02);
  deflated[central+10]=8;
  await assert.rejects(zipMember({fetch:server(deflated),url:URL_ZIP,name:'20_1/tile.json'}),/compressed/);
}

// Not a ZIP at all
await assert.rejects(zipMember({fetch:server(new Uint8Array(100)),url:URL_ZIP,name:'x'}),/end record/);

// archiveFetch answers a tile's region request from its member, sliced by each Range, with a 206 the region reader accepts
{
  const seen=[];
  const router=async(url,init={})=>{
    if(url===URL_ZIP)return server(ZIP)(url,init);
    seen.push(url);
    return new Response('v3 bytes',{status:200});
  };
  const region='https://example.test/v3/20_1/region/r.20.1.mcp';
  const fetchRegion=archiveFetch({fetch:router,url:URL_ZIP,member:'20_1/region/r.20.1.mcp',matches:u=>u.endsWith('/region/r.20.1.mcp')});
  const part=await fetchRegion(region,{headers:{Range:'bytes=4-9'}});
  assert.equal(part.status,206);
  assert.equal(part.headers.get('content-range'),'bytes 4-9/64');
  assert.deepEqual(Array.from(new Uint8Array(await part.arrayBuffer())),[4,5,6,7,8,9]);
  const tail=await fetchRegion(region,{headers:{Range:'bytes=60-'}});
  assert.deepEqual(Array.from(new Uint8Array(await tail.arrayBuffer())),[60,61,62,63]);
  const past=await fetchRegion(region,{headers:{Range:'bytes=64-70'}});
  assert.equal(past.status,416);
  // Other URLs, and a tile whose member is absent, go to the v3 fetch unchanged
  const other=await fetchRegion('https://example.test/v3/20_1/tile.json',{headers:{Range:'bytes=0-3'}});
  assert.equal(await other.text(),'v3 bytes');
  const absent=archiveFetch({fetch:router,url:URL_ZIP,member:'22_1/region/r.20.1.mcp',matches:u=>u.endsWith('/region/r.20.1.mcp')});
  assert.equal(await (await absent(region,{headers:{Range:'bytes=0-3'}})).text(),'v3 bytes');
  assert.deepEqual(seen,['https://example.test/v3/20_1/tile.json',region]);
}

console.log('atlas_range: ok');
