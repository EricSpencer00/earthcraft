// Builds a missing atlas tile in this browser (tile-worker.mjs) and sends it to the Earthcraft
// gateway, which checks it and opens a pull request on the dataset (gateway/README.md). The
// browser never holds a dataset token; the gateway does.
export const GATEWAY_URL='https://ericspencer.us/earthcraft/api';  // gateway/ (Cloudflare Worker on the site's zone)
export const WORKER_URL='./tile-worker.mjs?v=tile-worker-1';
// Which tiles a visitor may build: the page is planned (its plan and map index are published) and the
// tile is in the plan but not on the dataset; or the page is not planned yet and the gateway can have
// it planned first (requestPlan).
export const buildable=(result,gateway=GATEWAY_URL)=>
  (['missing','queued','planned'].includes(result?.status)&&Boolean(result.plan))||(result?.status==='unplanned'&&Boolean(gateway));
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
export function buildTile({page,tile,revision='site'},onProgress=()=>{},makeWorker=()=>new Worker(WORKER_URL,{type:'module'})){
  worker??=makeWorker();
  return new Promise((resolve,reject)=>{
    worker.onmessage=({data})=>{
      if(data.type==='progress')onProgress(data.text);
      else if(data.type==='done')resolve(data);
      else if(data.type==='error')reject(Error(data.message));
    };
    worker.onerror=event=>{worker=null;reject(Error(event.message||'The build could not start in this browser.'));};
    worker.postMessage({page,tile,revision});
  });
}

// {status:'sent', pull_request} | {status:'not-configured'} | {status:'refused', error, httpStatus}
export async function contributeTile({page,tile,files,client='earthcraft-site',gateway=GATEWAY_URL,
  fetch:fetcher=(...a)=>globalThis.fetch(...a)}){
  if(!gateway)return {status:'not-configured'};
  const form=new FormData();
  form.set('page',page);form.set('tile',tile);form.set('client',client);
  for(const [name,bytes] of Object.entries(files))form.set(name,new Blob([bytes]),name.split('/').pop());
  const response=await fetcher(`${gateway.replace(/\/$/,'')}/v1/tiles`,{method:'POST',body:form,credentials:'omit'});
  const body=await response.json().catch(()=>({}));
  if(response.status===201)return {status:'sent',pull_request:body.pull_request};
  return {status:'refused',httpStatus:response.status,error:body.error||`The gateway answered ${response.status}.`,
    retryAfter:response.headers.get('Retry-After')};
}
