// Builds a missing atlas tile in this browser (tile-worker.mjs) for a preview that stays on this device.
// Adding it to the world sends only the tile's name: the gateway (gateway/README.md) has a runner rebuild
// it from public inputs among random decoy tiles of its page, so no blocks leave the browser.
export const GATEWAY_URL='https://ericspencer.us/earthcraft/api';  // gateway/ (Cloudflare Worker on the site's zone)
export const WORKER_URL='./tile-worker.mjs?v=tile-worker-4';
// Which tiles a visitor may build: the page is planned (its plan and map index are published) and the
// tile is in the plan but not on the dataset; or the page is not planned yet and the gateway can have
// it planned first (requestPlan).
export const buildable=(result,gateway=GATEWAY_URL)=>
  (['missing','queued','planned'].includes(result?.status)&&Boolean(result.plan))||(result?.status==='unplanned'&&Boolean(gateway))
  ||(result?.status==='outdated'&&!result.runner&&!result.full&&Boolean(result.plan||result.replan&&gateway));
// A fresh plan comes first: for a page nobody planned, or one planned before the current trees and colour.
export const needsPlan=result=>result?.status==='unplanned'||result?.status==='outdated'&&Boolean(result.replan);
export const PLAN_POLL_MS=30e3,PLAN_WAIT_MS=40*60e3;

// Ask the gateway to plan a page nobody has planned. {status:'planning'|'planned'|'known'} or throws.
export async function requestPlan({page,lonlat,gateway=GATEWAY_URL,fetch:fetcher=(...a)=>globalThis.fetch(...a)}){
  if(!gateway)throw Error('The contribution service is not running yet.');
  const response=await fetcher(`${gateway.replace(/\/$/,'')}/v1/pages`,{method:'POST',credentials:'omit',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({page,lonlat})});
  const body=await response.json().catch(()=>({}));
  if(response.ok)return body;
  throw Error(body.error||`The contribution service answered ${response.status}.`);
}

let worker=null;
// onStage gets the tile as it takes shape ({name, meta, bytes}: ground, roads, buildings, trees, chunks); onProgress a
// sentence and the phase it belongs to (tile-worker.mjs), or 'restart' when everything starts again.
export function buildTile({page,tile,revision='site',onStage=()=>{}},onProgress=()=>{},makeWorker=()=>new Worker(WORKER_URL,{type:'module'})){
  const attempt=()=>new Promise((resolve,reject)=>{
    worker??=makeWorker();
    worker.onmessage=({data})=>{
      if(data.type==='progress')onProgress(data.text,data.phase);
      else if(data.type==='stage')onStage(data);
      else if(data.type==='done')resolve(data);
      else if(data.type==='error'){
        if(data.crashed){worker?.terminate();worker=null;}
        reject(Object.assign(Error(data.message),{crashed:Boolean(data.crashed)}));
      }
    };
    worker.onerror=event=>{worker=null;reject(Error(event.message||'The build could not start in this browser.'));};
    worker.postMessage({page,tile,revision});
  });
  return attempt().catch(error=>{
    // Python in WebAssembly now and then dies on its own; the same tile builds in a fresh worker.
    if(!error.crashed)throw error;
    onProgress('Python stopped. Starting it again…','restart');
    return attempt();
  });
}

// A built tile's region, read in place by the 3D preview: {base, layout, fetch} for cell-preview's showCell.
export function localSource(files){
  const region=Object.entries(files).find(([name])=>/^region\/r\.-?\d+\.-?\d+\.mcp$/.test(name));
  if(!region)throw Error('The build has no region file.');
  const [name,bytes]=region,base='https://tile.local/region/';
  const fetch=async(url,init={})=>{
    if(url!==base+name.slice('region/'.length))return new Response(null,{status:404});
    const [,start,end]=/bytes=(\d+)-(\d+)/.exec(new Headers(init.headers).get('Range')||'')||[];
    if(start===undefined)return new Response(bytes,{status:200,headers:{'Content-Length':String(bytes.length)}});
    if(Number(start)>=bytes.length)return new Response(null,{status:416});
    const slice=bytes.subarray(Number(start),Math.min(bytes.length,Number(end)+1));
    return new Response(slice,{status:206,headers:{'Content-Range':`bytes ${start}-${Number(start)+slice.length-1}/${bytes.length}`}});
  };
  return {base,layout:'flat-packed',fetch};
}

// Decoys published with a visitor's tile (gateway/src/decoys.mjs). Few buildings pack small and build fast,
// so such a tile hides among more.
export const DECOYS=16,SIMPLE_DECOYS=48,SIMPLE_REGION_BYTES=700*1024;
export const isSimple=files=>Object.entries(files).some(([name,bytes])=>name.endsWith('.mcp')&&bytes.length<SIMPLE_REGION_BYTES);

// Full quality (LiDAR, NAIP) is built by GitHub Actions (full-tiles.yml), never in the browser: offered for a
// planned atlas tile not yet at full quality where LiDAR can reach.
export const fullBuildable=(result,gateway=GATEWAY_URL)=>Boolean(gateway)&&!result?.located?.frame&&result?.lidar===true
  &&(result.status==='outdated'||result.status==='published'&&!result.full);

// The gateway builds a tile only from a current plan. Plans go out of date when the generator changes, also between a
// visitor's build and their send, so this refusal means the page is planned again first, not that the tile is lost.
export const needsPlanFirst=answer=>answer?.status==='refused'&&answer.httpStatus===409&&/fresh plan|not planned/i.test(answer.error||'');

// Send a built tile (requestBuild), waiting for its page to be planned again when the gateway asks for that.
// planned() resolves true once the page's plan is current; onWait is told when the wait starts. Resolves with the
// gateway's answer; 'waiting' when no plan came in time. The tile is the caller's to keep until 'building'.
export async function sendTile({page,tile,simple,lonlat,planned,onWait=()=>{},gateway=GATEWAY_URL,fetch,
  pollMs=PLAN_POLL_MS,waitMs=PLAN_WAIT_MS,sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))}){
  const ask=()=>requestBuild({page,tile,simple,gateway,...(fetch&&{fetch})});
  const answer=await ask();
  if(!needsPlanFirst(answer))return answer;
  const plan=await requestPlan({page,lonlat,gateway,...(fetch&&{fetch})});
  // 'known': the builders own this page and plan it themselves, at a time nobody can promise. 'planned': the gateway
  // already has a current plan. Only 'planning' is worth waiting for here.
  if(plan.status==='planning'){
    onWait();
    let ready=false;
    for(let waited=0;!ready&&waited<waitMs;waited+=pollMs){await sleep(pollMs);ready=await planned().catch(()=>false);}
    if(!ready)return {status:'waiting'};
  }else if(plan.status!=='planned')return {status:'waiting'};
  const again=await ask();
  return needsPlanFirst(again)?{status:'waiting'}:again;
}

// A tile ({page, tile, simple}), with quality 'full' a full-quality rebuild of it, or, with more, another
// batch of random tiles of the page.
// {status:'building', tiles, ids} | {status:'not-configured'} | {status:'refused', error, httpStatus, retryAfter}
export async function requestBuild({page,tile=null,simple=false,more=false,quality=null,gateway=GATEWAY_URL,fetch:fetcher=(...a)=>globalThis.fetch(...a)}){
  if(!gateway)return {status:'not-configured'};
  const response=await fetcher(`${gateway.replace(/\/$/,'')}/v1/tiles`,{method:'POST',credentials:'omit',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(more?{page,more}:quality?{page,tile,quality}:{page,tile,simple})});
  const body=await response.json().catch(()=>({}));
  if(response.status===202)return {status:'building',tiles:Number(body.tiles)||null,ids:Array.isArray(body.ids)?body.ids.map(String):[]};
  return {status:'refused',httpStatus:response.status,error:body.error||`The gateway answered ${response.status}.`,
    retryAfter:response.headers.get('Retry-After')};
}
