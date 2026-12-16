// Earthcraft contribution gateway: request handling (the Worker entry is worker.mjs).
//
// A visitor's browser builds a missing atlas tile and POSTs it here. The Worker holds the
// Hugging Face token (secret HF_TOKEN), so browsers never do. It refuses malformed or misplaced
// uploads, tiles already published or already proposed, and floods; then it opens one dataset
// pull request on the newest shard, which waits for the owner's review.
//
// For a page the runner has not reached, POST /v1/pages asks GitHub Actions to plan it (workflow
// plan-page.yml, with the secret GH_TOKEN); the plan and way index then appear on the dataset.
import {checkTile,parsePage,parseTile,expectedFiles,sha256,UploadError,MAX_UPLOAD_BYTES} from './checks.mjs';
import {hub,HubError} from './hub.mjs';

export const VERSION='gateway-3';
export const API_PREFIX='/earthcraft/api';
const HOUR=3600e3,LOCK_MS=7*24*HOUR,PLAN_LOCK_MS=2*HOUR;
const LEDGER='tiles/atlas/v3/ec1/ledger.json';

function cors(request,env){
  const origin=request.headers.get('Origin')||'';
  const allowed=String(env.ALLOWED_ORIGINS||'https://ericspencer.us').split(',').map(s=>s.trim());
  return {allowed:allowed.includes(origin),headers:{'Access-Control-Allow-Origin':allowed.includes(origin)?origin:allowed[0],
    'Access-Control-Allow-Methods':'POST, GET, OPTIONS','Access-Control-Allow-Headers':'Content-Type','Access-Control-Max-Age':'86400',Vary:'Origin'}};
}
const json=(status,body,headers={})=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json',...headers}});

// One Durable Object instance keeps the hourly counters and the tile locks for the whole Worker.
async function quota(env,op,args){
  const stub=env.QUOTA.get(env.QUOTA.idFromName('global'));
  const response=await stub.fetch('https://quota/',{method:'POST',body:JSON.stringify({op,...args})});
  return response.json();
}

export async function handle(request,env,{fetch:fetcher=(...a)=>fetch(...a),now=()=>Date.now()}={}){
  const {allowed,headers}=cors(request,env),url=new URL(request.url);
  // Served at the site's own origin too (route ericspencer.us/earthcraft/api/*): drop that prefix.
  if(url.pathname.startsWith(API_PREFIX))url.pathname=url.pathname.slice(API_PREFIX.length)||'/';
  if(request.method==='OPTIONS')return new Response(null,{status:allowed?204:403,headers});
  if(url.pathname==='/v1/health')return json(200,{ok:true,version:VERSION},headers);
  if(url.pathname==='/v1/pages')return planPage(request,env,{allowed,headers,fetcher,now});
  if(url.pathname!=='/v1/tiles')return json(404,{error:'Not found.'},headers);
  if(request.method!=='POST')return json(405,{error:'POST a tile here.'},headers);
  if(!allowed)return json(403,{error:'Uploads come from the Earthcraft site.'},headers);
  if(!env.HF_TOKEN)return json(503,{error:'The gateway is not configured.'},headers);
  const length=Number(request.headers.get('Content-Length')||NaN);
  if(!(length<=MAX_UPLOAD_BYTES+65536))return json(413,{error:'The upload is too large or has no length.'},headers);
  let key=null,reserved=false;
  try{
    const form=await request.formData();
    const page=parsePage(form.get('page')),tile=parseTile(form.get('tile'));
    key=`${page.id}/${tile.id}`;
    const files=new Map();
    for(const name of expectedFiles(tile)){
      const part=form.get(name);
      if(part&&typeof part==='object')files.set(name,new Uint8Array(await part.arrayBuffer()));
    }
    const client=String(form.get('client')||'').slice(0,80);
    // Hourly limits per visitor and for the Worker; one upload per tile until its pull request is settled.
    const ip=request.headers.get('CF-Connecting-IP')||'unknown';
    const visitor=(await sha256(new TextEncoder().encode(`${env.IP_SALT||''}|${ip}`))).slice(0,24);
    const grant=await quota(env,'reserve',{visitor,key,now:now(),perVisitor:Number(env.PER_VISITOR_PER_HOUR||4),
      global:Number(env.GLOBAL_PER_HOUR||20),lockMs:LOCK_MS});
    if(!grant.ok)return json(grant.status||429,{error:grant.error},{...headers,...(grant.retryAfter?{'Retry-After':String(grant.retryAfter)}:{})});
    reserved=true;
    const hf=hub({token:env.HF_TOKEN,fetch:fetcher}),repos=await hf.repos(),newest=repos.at(-1);
    const tileJson=`${page.root}/${tile.id}/tile.json`;
    for(const repo of repos)if((await hf.exists(repo,[tileJson])).has(tileJson))throw new UploadError('That tile is already built.',409);
    const plan=await hf.readJson(repos,`${page.root}/plan.json`);
    if(!plan)throw new UploadError('That page is not planned yet, so its tiles cannot be checked.',409);
    if((await hf.openPullRequestTitles(newest)).some(title=>title.includes(key)))throw new UploadError('That tile is already proposed.',409);
    const checked=await checkTile({page,tile,files,plan:plan.data});
    const manifest={schema:'earthcraft.browser-contribution.v1',page:page.id,tile:tile.id,client,gateway:VERSION,
      chunks:checked.chunks,plan_sha256:checked.plan_sha256||null,received_at:new Date(now()).toISOString(),
      files:checked.files.map(f=>({path:f.path,bytes:f.bytes.length,sha256:f.sha256}))};
    const pr=await hf.openPullRequest(newest,checked.files,{title:`Atlas tile ${key} (browser contribution)`,
      description:'Built in a visitor\'s browser and checked for shape by the Earthcraft gateway. '+
        'Rebuild it with scripts/browser_build.py and compare chunks before merging.\n\n```json\n'+JSON.stringify(manifest,null,1)+'\n```'});
    await quota(env,'settle',{key,pr:pr.url,now:now(),lockMs:LOCK_MS});
    return json(201,{pull_request:pr.url,repo:newest,tile:key},headers);
  }catch(error){
    if(reserved&&key)await quota(env,'release',{key}).catch(()=>{});
    if(error instanceof UploadError||error instanceof HubError)return json(error.status,{error:error.message},headers);
    if(error instanceof TypeError&&/form/i.test(error.message))return json(400,{error:'Send the tile as multipart form data.'},headers);
    return json(500,{error:'The gateway failed. Try again later.'},headers);
  }
}

const visitorOf=async(request,env)=>(await sha256(new TextEncoder().encode(
  `${env.IP_SALT||''}|${request.headers.get('CF-Connecting-IP')||'unknown'}`))).slice(0,24);

// Ask GitHub Actions to plan a page nobody has planned: {page, lonlat?} -> 202 planning | 200 planned.
async function planPage(request,env,{allowed,headers,fetcher,now}){
  if(request.method!=='POST')return json(405,{error:'POST a page here.'},headers);
  if(!allowed)return json(403,{error:'Requests come from the Earthcraft site.'},headers);
  if(!env.GH_TOKEN)return json(503,{error:'The gateway cannot plan pages yet.'},headers);
  let key=null,reserved=false;
  try{
    if(!(Number(request.headers.get('Content-Length')||NaN)<=4096))throw new UploadError('Send a small JSON body.',413);
    const body=await request.json().catch(()=>{throw new UploadError('Send JSON.',400);});
    const page=parsePage(body?.page);
    let lonlat='';
    if(body?.lonlat!=null){
      const [lon,lat]=Array.isArray(body.lonlat)?body.lonlat.map(Number):[NaN,NaN];
      if(!(Math.abs(lon)<=180&&Math.abs(lat)<=85))throw new UploadError('lonlat must be [longitude, latitude].',422);
      lonlat=`${lon.toFixed(6)} ${lat.toFixed(6)}`;
    }
    key=page.id;
    const hf=hub({token:'',fetch:fetcher}),repos=await hf.repos();
    const ledger=await hf.readJson(repos,LEDGER);
    if(ledger?.data?.pages?.[page.id])return json(200,{status:'known',page:page.id},headers);
    for(const name of ['plan.json','skip.json']){
      const path=`${page.root}/${name}`;
      for(const repo of repos)if((await hf.exists(repo,[path])).has(path))return json(200,{status:'planned',page:page.id},headers);
    }
    const grant=await quota(env,'reserve',{scope:'page',visitor:await visitorOf(request,env),key,now:now(),
      perVisitor:Number(env.PAGES_PER_VISITOR_PER_HOUR||2),global:Number(env.PAGES_PER_HOUR||10),lockMs:PLAN_LOCK_MS});
    if(!grant.ok){
      if(grant.status===409)return json(202,{status:'planning',page:page.id},headers);
      return json(grant.status||429,{error:grant.error},{...headers,...(grant.retryAfter?{'Retry-After':String(grant.retryAfter)}:{})});
    }
    reserved=true;
    const repo=env.GITHUB_REPO||'EricSpencer00/earthcraft';
    const response=await fetcher(`https://api.github.com/repos/${repo}/actions/workflows/plan-page.yml/dispatches`,{method:'POST',
      headers:{Authorization:`Bearer ${env.GH_TOKEN}`,Accept:'application/vnd.github+json','User-Agent':'earthcraft-gateway',
        'X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json'},
      body:JSON.stringify({ref:env.GITHUB_REF||'main',inputs:{page:page.id,...(lonlat?{lonlat}:{})}})});
    if(response.status!==204)throw new HubError(`GitHub answered ${response.status} when asked to plan the page.`);
    await quota(env,'settle',{scope:'page',key,now:now(),lockMs:PLAN_LOCK_MS});
    return json(202,{status:'planning',page:page.id},headers);
  }catch(error){
    if(reserved&&key)await quota(env,'release',{scope:'page',key}).catch(()=>{});
    if(error instanceof UploadError||error instanceof HubError)return json(error.status,{error:error.message},headers);
    return json(500,{error:'The gateway failed. Try again later.'},headers);
  }
}

const lockKey=a=>`${a.scope||'tile'}:${a.key}`;
export class Quota{
  constructor(state){this.storage=state.storage;}
  async fetch(request){
    const {op,...a}=await request.json(),s=this.storage;
    if(op==='reserve'){
      const hour=Math.floor(a.now/HOUR),lock=await s.get(lockKey(a));
      if(lock&&lock.until>a.now)return Response.json({ok:false,status:409,error:'That tile is already being added.'});
      // Tiles count under visitor:<id> and global; other scopes (pages) under their own counters.
      const visitorKey=a.scope?`visitor:${a.scope}:${a.visitor}`:`visitor:${a.visitor}`,globalKey=a.scope?`global:${a.scope}`:'global';
      const mine=await s.get(visitorKey),all=await s.get(globalKey);
      const used=mine?.hour===hour?mine.count:0,total=all?.hour===hour?all.count:0;
      const retryAfter=Math.ceil(((hour+1)*HOUR-a.now)/1000);
      const what=a.scope==='page'?'new areas':'tiles';
      if(used>=a.perVisitor)return Response.json({ok:false,status:429,retryAfter,error:`You have asked for the most ${what} allowed this hour. Try again later.`});
      if(total>=a.global)return Response.json({ok:false,status:429,retryAfter,error:`The world takes a limited number of ${what} each hour. Try again later.`});
      await s.put(visitorKey,{hour,count:used+1});
      await s.put(globalKey,{hour,count:total+1});
      await s.put(lockKey(a),{until:a.now+15*60e3});   // held while this request is handled
      // Visitor counters only matter for the current hour.
      for(const [name,value] of await s.list({prefix:'visitor:'}))if(value.hour!==hour)await s.delete(name);
      return Response.json({ok:true});
    }
    if(op==='settle'){await s.put(lockKey(a),{until:a.now+a.lockMs,...(a.pr?{pr:a.pr}:{})});return Response.json({ok:true});}
    if(op==='release'){await s.delete(lockKey(a));return Response.json({ok:true});}
    return Response.json({ok:false,error:'unknown op'},{status:400});
  }
}

