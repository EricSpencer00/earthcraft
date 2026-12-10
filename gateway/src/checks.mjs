// Structural checks on one atlas tile upload. Pure functions: no network, no secrets.
// The validator (scripts/validate_contributions.py) rebuilds the tile and compares chunks;
// these checks only keep malformed, oversized or misplaced uploads off the dataset.
import {ATLAS_ROOT,BAND_COUNT,columnsInBand} from '../../dashboard/atlas.mjs';

export const TILE_SCHEMA='earthcraft.generated-tile.v2';
export const MAX_REGION_BYTES=24*2**20,MAX_JSON_BYTES=2**20,MAX_UPLOAD_BYTES=32*2**20;
const PACK_MAGIC='ECRPACK1',CHUNKS=1024,PACK_HEADER=16+CHUNKS*12+CHUNKS*4,SECTOR=4096;
const PAGE=/^ec1\/b(\d{4})\/c(\d{4})$/,TILE=/^(-?\d{1,4})_(-?\d{1,4})$/;

export class UploadError extends Error{
  constructor(message,status=422){super(message);this.status=status;}
}
const fail=(message,status)=>{throw new UploadError(message,status);};

// 'ec1/b0865/c0309' -> {band, column, id, root}; polar bands are refused (their pages are deferred).
export function parsePage(text){
  const match=PAGE.exec(String(text||''));
  if(!match)fail('page must look like ec1/b0865/c0309.');
  const band=Number(match[1]),column=Number(match[2]);
  if(band<=0||band>=BAND_COUNT-1)fail('Polar pages are not built.');
  if(column>=columnsInBand(band))fail('That column is not in the band.');
  return {band,column,id:String(text),root:`${ATLAS_ROOT}/b${match[1]}/c${match[2]}`};
}
export function parseTile(text){
  const match=TILE.exec(String(text||''));
  if(!match)fail('tile must look like 12_-3.');
  return {id:String(text),tx:Number(match[1]),tz:Number(match[2])};
}

// The exact files of one tile folder, relative to it.
export function expectedFiles(tile){
  return ['tile.json','earthcraft.json',`region/r.${tile.tx}.${tile.tz}.mcp`,'receipts/sources.json','receipts/geometry.json'];
}

export async function sha256(bytes){
  const digest=await crypto.subtle.digest('SHA-256',bytes);
  return [...new Uint8Array(digest)].map(b=>b.toString(16).padStart(2,'0')).join('');
}

// A packed region (scripts/region_pack.py): magic, sizes, and every chunk record in bounds.
export function checkPackedRegion(bytes){
  if(bytes.length<PACK_HEADER)fail('The region file is too short.');
  if(new TextDecoder().decode(bytes.subarray(0,8))!==PACK_MAGIC)fail('The region file is not a packed Earthcraft region.');
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  const size=view.getUint32(8),residue=view.getUint32(12);
  if(size<2*SECTOR||size%SECTOR||size>256*2**20)fail('The packed region gives an impossible size.');
  if(residue)fail('A generated region has no residue.');
  let chunks=0,end=PACK_HEADER;
  for(let i=0;i<CHUNKS;i++){
    const at=view.getUint32(16+i*12),length=view.getUint32(20+i*12);
    const loc=16+CHUNKS*12+i*4,offset=(bytes[loc]<<16)|(bytes[loc+1]<<8)|bytes[loc+2],sectors=bytes[loc+3];
    if(!length){
      if(at||offset||sectors)fail(`Chunk ${i} is half missing.`);
      continue;
    }
    if(at!==end||at+length>bytes.length||offset<2||length>sectors*SECTOR||(offset+sectors)*SECTOR>size)
      fail(`Chunk ${i} is out of bounds.`);
    const declared=view.getUint32(at),mode=bytes[at+4];
    if(declared+4!==length||mode!==2)fail(`Chunk ${i} is not one zlib record.`);
    end=at+length;chunks++;
  }
  if(end!==bytes.length)fail('The region file has bytes after its last chunk.');
  if(!chunks)fail('The region file holds no chunks.');
  return {chunks,decodedBytes:size};
}

function parseJson(bytes,name){
  if(bytes.length>MAX_JSON_BYTES)fail(`${name} is larger than ${MAX_JSON_BYTES} bytes.`);
  try{return JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));}
  catch{fail(`${name} is not valid JSON.`);}
}

// files: Map(relative path -> Uint8Array). plan: the page's published plan.json.
// Returns the commit list [{path, bytes, sha256}] with dataset paths.
export async function checkTile({page,tile,files,plan}){
  const want=expectedFiles(tile),got=[...files.keys()].sort();
  if(got.length!==want.length||!want.every(name=>files.has(name)))
    fail(`Upload exactly these files: ${want.join(', ')}.`);
  let total=0;for(const bytes of files.values())total+=bytes.length;
  if(total>MAX_UPLOAD_BYTES)fail('The upload is too large.',413);
  if(!plan?.tiles?.some(entry=>entry.id===tile.id))fail('That tile is not a land tile of the page plan.');
  if(plan.tile_prefix!==undefined&&plan.tile_prefix!==page.root)fail('The page plan belongs to another page.');
  const region=files.get(want[2]);
  if(region.length>MAX_REGION_BYTES)fail('The region file is too large.',413);
  const packed=checkPackedRegion(region);
  const manifest=parseJson(files.get('tile.json'),'tile.json');
  parseJson(files.get('earthcraft.json'),'earthcraft.json');
  for(const stage of ['sources','geometry']){
    const receipt=parseJson(files.get(`receipts/${stage}.json`),`receipts/${stage}.json`);
    if(receipt.tile!==tile.id||receipt.stage!==stage||receipt.result!=='pass')fail(`receipts/${stage}.json is not a passing ${stage} receipt for this tile.`);
  }
  if(manifest.schema!==TILE_SCHEMA)fail(`tile.json schema must be ${TILE_SCHEMA}.`);
  if(manifest.tile!==tile.id||manifest.region?.x!==tile.tx||manifest.region?.z!==tile.tz)fail('tile.json names another tile.');
  if(manifest.quality!=='LQ'||manifest.installable!==true)fail('Browser builds deliver an installable LQ tile.');
  const base=`${page.root}/${tile.id}`,listed=new Map((manifest.files||[]).map(file=>[file.path,file]));
  const out=[];
  for(const name of want){
    const bytes=files.get(name),digest=await sha256(bytes),path=`${base}/${name}`;
    if(name!=='tile.json'){
      const entry=listed.get(path);
      if(!entry||entry.sha256!==digest||entry.bytes!==bytes.length)fail(`tile.json does not list ${name} with its sha256 and size.`);
    }
    out.push({path,bytes,sha256:digest});
  }
  if(listed.size!==want.length-1)fail('tile.json lists files that were not uploaded.');
  return {files:out,chunks:packed.chunks,plan_sha256:manifest.plan_sha256};
}
