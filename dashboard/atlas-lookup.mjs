// Is a whole-Earth atlas tile on the dataset, and if not, why not? Reads the dataset the way
// scripts/hf_store.py DatasetReader does: the newest shard first (EricSpencer00/earthcraft-shard-N),
// then older ones, down to EricSpencer00/earthcraft. Public reads only; no token.
import {locateAll} from './atlas.mjs?v=atlas-6';
import {frameForward} from './frame.mjs';
import {CHICAGO,EARTH,EARTH_V4,EARTH_LEDGER} from './layers.mjs?v=layers-3';
import {staleParts,lacking,isFull,lidarAt} from './atlas-versions.mjs?v=versions-2';

export const HUB='https://huggingface.co',BASE_REPO='EricSpencer00/earthcraft',LEDGER=EARTH_LEDGER;
const MAX_SHARDS=64,JSON_LIMIT=32*2**20;
// The Chicago metric world (configs/world-frame.json) publishes 512 m tiles at tiles/v2/<tx>_<tz>,
// with block X = tx*512 and block Z = tz*512 at the tile's corner. Search checks these first.
export const FRAME={lat_0:41.8972,lon_0:-87.62443,k:1,west:-32,north:33},FRAME_ROOT=CHICAGO,FRAME_TILE_M=512;
const FRAME_REACH_M=150000;   // the frame holds to a few centimetres across the published tiles (about 130 km)
const frameTo=frameForward(FRAME);

// Where a WGS84 point falls in the Chicago metric frame: its tile and absolute block X/Z, or null
// when the point is too far from the frame for its projection to hold.
export function locateInFrame(lon,lat){
  if(!Number.isFinite(lon)||!Number.isFinite(lat)||Math.abs(lat)>85)return null;
  const [x,z]=frameTo(lon,lat);
  if(!Number.isFinite(x)||!Number.isFinite(z)||Math.abs(x)>FRAME_REACH_M||Math.abs(z)>FRAME_REACH_M)return null;
  const tx=Math.floor(x/FRAME_TILE_M),tz=Math.floor(z/FRAME_TILE_M);
  return {frame:true,id:'chicago-frame',root:FRAME_ROOT,x,z,tile:{tx,tz,id:`${tx}_${tz}`}};
}

// v4 (issue #157): a page's tiles in batch zips EARTH_V4/bBBBB/cCCCC/part-NNNNN.zip, listed by index.json
// (scripts/atlas_pack.py). v4Folder maps a v3 tile folder to its v4 page root and tile, or null.
export const V4_INDEX_SCHEMA='earthcraft-atlas-v4-index-1';
const V3_TILE=new RegExp(`^${EARTH.replace(/[/.]/g,'\\$&')}/(b\\d{4}/c\\d{4})/(-?\\d+_-?\\d+)$`),V4_PART=/^part-\d{5}\.zip$/;
export function v4Folder(folder){
  const m=V3_TILE.exec(String(folder));
  return m?{root:`${EARTH_V4}/${m[1]}`,tile:m[2]}:null;
}

export const shardRepo=number=>number===1?BASE_REPO:`${BASE_REPO}-shard-${number}`;
export const resolveUrl=(repo,path)=>`${HUB}/datasets/${repo}/resolve/main/${path}`;

// The site publishes the shard list (progress/shards.json) so pages need not probe the Hub, which logs
// a 401 for the first shard that does not exist.
const SHARD_LIST=globalThis.location?new URL('progress/shards.json',globalThis.location.href).href:null;

export function atlasReader({fetch:fetcher=(...a)=>globalThis.fetch(...a),timeout=20000,shardList=SHARD_LIST}={}){
  const get=(url,init={})=>fetcher(url,{credentials:'omit',...init,signal:AbortSignal.timeout(timeout)});
  let shards=null;
  // [newest, ..., EricSpencer00/earthcraft]: shard N exists while the Hub answers for it.
  function repos(){
    shards??=(async()=>{
      if(shardList)try{
        const response=await get(shardList,{cache:'no-cache'}),list=response.ok?await response.json():null;
        if(Array.isArray(list)&&list.at(-1)===BASE_REPO&&list.every(r=>typeof r==='string'&&r.startsWith(BASE_REPO)))return list;
      }catch{/* probe instead */}
      const found=[BASE_REPO];
      for(let number=2;number<=MAX_SHARDS;number++){
        const response=await get(`${HUB}/api/datasets/${shardRepo(number)}`);
        // The Hub answers 401 or 404 for a repository that does not exist.
        if(response.status===401||response.status===404)break;
        if(!response.ok)throw Error(`The dataset answered ${response.status}.`);
        found.push(shardRepo(number));
      }
      return found.reverse();
    })().catch(error=>{shards=null;throw error;});
    return shards;
  }
  // The newest copy of a small JSON file, or null when no shard has it.
  async function json(path){
    for(const repo of await repos()){
      const response=await get(resolveUrl(repo,path),{cache:'no-cache'});
      if(response.status===404)continue;
      if(!response.ok)throw Error(`The dataset answered ${response.status} for ${path}.`);
      const text=await response.text();
      if(text.length>JSON_LIMIT)throw Error(`${path} is larger than expected.`);
      return {repo,data:JSON.parse(text)};
    }
    return null;
  }
  // The shard holding a published tile folder (its tile.json), or null.
  async function tileRepo(folder){
    for(const repo of await repos()){
      const response=await get(`${HUB}/api/datasets/${repo}/paths-info/main`,{method:'POST',
        headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({paths:`${folder}/tile.json`})});
      if(!response.ok)throw Error(`The dataset answered ${response.status} for ${folder}.`);
      const rows=await response.json();
      if(Array.isArray(rows)&&rows.some(row=>row?.path===`${folder}/tile.json`))return repo;
    }
    return null;
  }
  // Tile folders published under a page root in any shard (Hub tree listing, at most 4 pages of results a shard).
  async function tileFolders(root){
    const out=new Set();
    for(const repo of await repos()){
      let url=`${HUB}/api/datasets/${repo}/tree/main/${root}`;
      for(let page=0;url&&page<4;page++){
        const response=await get(url,{cache:'no-cache'});
        if(response.status===404)break;
        if(!response.ok)throw Error(`The dataset answered ${response.status} for ${root}.`);
        for(const item of await response.json()){
          const name=String(item?.path||'').split('/').pop();
          if(item?.type==='directory'&&/^-?\d+_-?\d+$/.test(name))out.add(name);
        }
        url=/<([^>]+)>;\s*rel="next"/.exec(response.headers?.get('link')||'')?.[1]||null;
      }
    }
    return out;
  }
  // The v4 batch archive holding a tile (v3 folder in), from its page's index.json, or null. A missing or
  // unreadable index, or a tile it does not list, answers null so callers read v3 as before.
  async function tilePart(folder){
    const at=v4Folder(folder);
    if(!at)return null;
    try{
      const index=await json(`${at.root}/index.json`);
      if(index?.data?.schema!==V4_INDEX_SCHEMA||!Array.isArray(index.data.parts))return null;
      const part=index.data.parts.find(p=>Array.isArray(p?.tiles)&&p.tiles.includes(at.tile));
      if(!part||!V4_PART.test(String(part.name)))return null;
      const path=`${at.root}/${part.name}`;
      return {layout:'v4',repo:index.repo,path,tile:at.tile,url:resolveUrl(index.repo,path)};
    }catch{return null;}
  }
  // Where a published tile is read from: its v4 part first, else its v3 folder ({layout:'v3',repo,folder}), or null.
  async function tileSource(folder){
    const part=await tilePart(folder);
    if(part)return part;
    const repo=await tileRepo(folder);
    return repo?{layout:'v3',repo,folder}:null;
  }
  return {repos,json,tileRepo,tileFolders,tilePart,tileSource};
}

// A viewer link for a published atlas tile: exactly the tile's 512 m square.
export function viewerHref(repo,located,{view='iso'}={}){
  const q=new URLSearchParams({base:resolveUrl(repo,`${located.root}/${located.tile.id}/region/`),layout:'flat-auto',
    area:`${located.tile.tx*512},${located.tile.tz*512},512`,view});
  return `./blocks.html?${q}`;
}

// {status, located, ...}: published (repo, href) | outdated (built before the current layers: repo, href, stale,
// replan when its page needs a fresh plan first) | queued (page being built, or rebuilt by the runner) | missing
// (page done, tile failed) | planned (page planned on request, tile not built) | sea | deferred (reason)
// | unplanned (page not reached yet, or planned before the current layers). Current means atlas-versions.mjs.
export async function lookupTile(lon,lat,reader=atlasReader()){
  // The Chicago metric tiles are the same ground the Chicago buttons show, so a published frame tile wins.
  const frame=locateInFrame(lon,lat);
  if(frame){
    const repo=await reader.tileRepo(`${frame.root}/${frame.tile.id}`);
    if(repo)return {status:'published',located:frame,repo,href:viewerHref(repo,frame)};
  }
  const pages=locateAll(lon,lat);
  if(pages[0].polar)return {status:'deferred',located:pages[0],reason:'Beyond 85° latitude the terrain source stops, so these pages wait.'};
  // Near a page edge the same ground is a tile of each page whose halo reaches it: a published copy answers.
  const repos=await Promise.all(pages.map(page=>reader.tileRepo(`${page.root}/${page.tile.id}`)));
  const at=Math.max(0,repos.findIndex(Boolean)),located=pages[at],repo=repos[at],folder=`${located.root}/${located.tile.id}`;
  const [ledger,plan]=await Promise.all([reader.json(LEDGER),reader.json(`${located.root}/plan.json`)]);
  const entry=ledger?.data?.pages?.[located.id],stalePlan=Boolean(plan)&&staleParts(plan.data).length>0;
  if(repo){
    const tile=(await reader.json(`${folder}/tile.json`))?.data,stale=staleParts(tile?.layers);
    const quality={full:isFull(tile),lidar:lidarAt(lon,lat)};
    if(!stale.length)return {status:'published',located,repo,href:viewerHref(repo,located),...quality};
    // A page the runner has reached is rebuilt by the runner; otherwise a visitor can rebuild it (after a fresh plan).
    return {status:'outdated',located,repo,href:viewerHref(repo,located),stale,runner:Boolean(entry),...quality,
      replan:stalePlan||!plan,plan:stalePlan?null:plan?.data||null};
  }
  if(entry?.state==='sea')return {status:'sea',located};
  if(entry?.state==='deferred')return {status:'deferred',located,reason:String(entry.reason||'')};
  if(!entry){
    // Not reached by the runner. A visitor's request may have planned it (atlas_page.py prepare); a plan made
    // before the current trees and colour is asked for again, so nothing is built without them.
    if(plan&&!stalePlan){
      const inPlan=plan.data?.tiles?.some(tile=>tile.id===located.tile.id);
      return inPlan?{status:'planned',located,plan:plan.data}:{status:'sea',located,plan:plan.data};
    }
    const skip=await reader.json(`${located.root}/skip.json`);
    if(skip?.data?.state==='sea')return {status:'sea',located};
    if(skip?.data?.state==='deferred')return {status:'deferred',located,reason:String(skip.data.reason||'')};
    return {status:'unplanned',located};
  }
  const planned=plan?.data?.tiles?.some(tile=>tile.id===located.tile.id);
  if(plan&&!planned)return {status:'sea',located,plan:plan.data};
  if(entry.state==='active'||!plan||stalePlan)return {status:'queued',located,plan:stalePlan?null:plan?.data||null};
  return {status:'missing',located,plan:plan.data};
}

// One plain sentence for each answer, for the search status line.
export function describe(result,name){
  const where=name?`${name}`:'This place';
  switch(result.status){
    case 'published':return `${where} is built.`;
    case 'outdated':return `${where} is built without ${lacking(result.stale).join(' or ')}.${result.runner?' It is rebuilt with them soon.':''}`;
    case 'queued':return `${where} is being built now. Check back within the hour.`;
    case 'missing':return `${where} is not built yet. Its last build failed and will be retried.`;
    case 'planned':return `${where} is not built yet. You can build it in your browser.`;
    case 'sea':return `${where} is open water, so there is nothing to build.`;
    case 'deferred':return `${where} is not built yet. ${result.reason}`.trim();
    default:return `${where} is not built yet.`;
  }
}
