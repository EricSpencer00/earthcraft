// Is a whole-Earth atlas tile on the dataset, and if not, why not? Reads the dataset the way
// scripts/hf_store.py DatasetReader does: the newest shard first (EricSpencer00/earthcraft-shard-N),
// then older ones, down to EricSpencer00/earthcraft. Public reads only; no token.
import {locate} from './atlas.mjs?v=atlas-3';
import {frameForward} from './frame.mjs';
import {CHICAGO,EARTH_LEDGER} from './layers.mjs?v=layers-1';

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
  return {repos,json,tileRepo};
}

// A viewer link for a published atlas tile: the whole tile, centred on its middle.
export function viewerHref(repo,located,{view='iso'}={}){
  const q=new URLSearchParams({base:resolveUrl(repo,`${located.root}/${located.tile.id}/region/`),layout:'flat-auto',
    block:`${located.tile.tx*512+256},${located.tile.tz*512+256}`,radius:'16',view});
  return `./blocks.html?${q}`;
}

// {status, located, ...}: published (repo, href) | queued (page being built) | missing (page done, tile failed)
// | planned (page planned on request, tile not built) | sea | deferred (reason) | unplanned (page not reached yet).
export async function lookupTile(lon,lat,reader=atlasReader()){
  // The Chicago metric tiles are the same ground the Chicago buttons show, so a published frame tile wins.
  const frame=locateInFrame(lon,lat);
  if(frame){
    const repo=await reader.tileRepo(`${frame.root}/${frame.tile.id}`);
    if(repo)return {status:'published',located:frame,repo,href:viewerHref(repo,frame)};
  }
  const located=locate(lon,lat);
  if(located.polar)return {status:'deferred',located,reason:'Beyond 85° latitude the terrain source stops, so these pages wait.'};
  const folder=`${located.root}/${located.tile.id}`;
  const repo=await reader.tileRepo(folder);
  if(repo)return {status:'published',located,repo,href:viewerHref(repo,located)};
  const ledger=await reader.json(LEDGER);
  const entry=ledger?.data?.pages?.[located.id];
  if(entry?.state==='sea')return {status:'sea',located};
  if(entry?.state==='deferred')return {status:'deferred',located,reason:String(entry.reason||'')};
  const plan=await reader.json(`${located.root}/plan.json`);
  if(!entry){
    // Not reached by the runner. A visitor's request may have planned it (atlas_page.py prepare).
    if(plan){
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
  if(entry.state==='active'||!plan)return {status:'queued',located,plan:plan?.data||null};
  return {status:'missing',located,plan:plan.data};
}

// One plain sentence for each answer, for the search status line.
export function describe(result,name){
  const where=name?`${name}`:'This place';
  const tile=result.located.frame
    ?`tile ${result.located.tile?.id||''} of the Chicago metric world`
    :`tile ${result.located.tile?.id||''} of atlas page ${result.located.id}`;
  switch(result.status){
    case 'published':return `${where} is built: ${tile}.`;
    case 'queued':return `${where} is on the page being built now (${tile}). Check back within the hour.`;
    case 'missing':return `${where} is not built yet: ${tile} failed and waits for a retry.`;
    case 'planned':return `${where} is not built yet. Its area is mapped, so you can build ${tile} in your browser.`;
    case 'sea':return `${where} is open water. Minecraft fills it with sea at y 0, so there is no tile to build.`;
    case 'deferred':return `${where} is not built yet. ${result.reason}`.trim();
    default:return `${where} is not built yet: its atlas page ${result.located.id} has not been reached.`;
  }
}
