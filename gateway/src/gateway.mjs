// Earthcraft contribution gateway: request handling (the Worker entry is worker.mjs).
//
// A visitor's browser builds a missing atlas tile for a private preview; POST /v1/tiles then asks
// GitHub Actions (workflow build-tiles.yml, secret GH_TOKEN) to rebuild it from public inputs among random
// decoys of its page and publish them together. No blocks are uploaded, so none need trusting or review.
//
// For a page the runner has not reached, POST /v1/pages asks GitHub Actions to plan it (workflow
// plan-page.yml, with the secret GH_TOKEN); the plan and way index then appear on the dataset.
import {parsePage,parseTile,sha256,UploadError} from './checks.mjs';
import {pickDecoys,buildSet,DECOYS,SIMPLE_DECOYS} from './decoys.mjs';
import {hub,HubError} from './hub.mjs';
import {EARTH_LEDGER} from '../../dashboard/layers.mjs';
import {staleParts,isFull,lidarOverlaps} from '../../dashboard/atlas-versions.mjs';
import {pageBounds} from '../../dashboard/atlas.mjs';
// A full-quality build (LiDAR, NAIP; full-tiles.yml) takes minutes a tile, so it hides among fewer decoys.
const FULL_DECOYS=3;

export const VERSION='gateway-5';
export const API_PREFIX='/earthcraft/api';
const HOUR=3600e3,BUILD_LOCK_MS=3*HOUR,PLAN_LOCK_MS=2*HOUR,LEGACY_UPLOAD_BYTES=40*2**20;
const BUILD_RUNS='https://github.com/EricSpencer00/earthcraft/actions/workflows/build-tiles.yml';
const LEDGER=EARTH_LEDGER;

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
  return requestTile(request,env,{allowed,headers,fetcher,now});
}

// Ask GitHub Actions to build a tile a visitor previewed: {page, tile, simple?} -> 202 building.
// {page, more:true} asks for another batch of random unbuilt tiles of the page, so more of the area fills in.
// No blocks come from the browser. The workflow rebuilds the tile from public inputs together with random
// decoys of the same page and publishes them in one commit, so nothing needs review and the published set
// does not say which tile was asked for.
async function requestTile(request,env,{allowed,headers,fetcher,now}){
  if(request.method!=='POST')return json(405,{error:'POST a tile here.'},headers);
  if(!allowed)return json(403,{error:'Requests come from the Earthcraft site.'},headers);
  if(!env.GH_TOKEN)return json(503,{error:'The gateway is not configured.'},headers);
  let key=null,reserved=false,scope='build';
  try{
    // Pages loaded before gateway-4 still upload the built files as a form: take the tile's name from it and
    // ignore the files, so every version of the site is accepted; the runner rebuilds the tile either way.
    const legacy=/^multipart\/form-data/i.test(request.headers.get('Content-Type')||'');
    const length=Number(request.headers.get('Content-Length')||NaN);
    if(!(length<=(legacy?LEGACY_UPLOAD_BYTES:4096)))throw new UploadError('The request is too large.',413);
    const body=legacy
      ?await request.formData().then(form=>({page:form.get('page'),tile:form.get('tile')}),()=>{throw new UploadError('Send the tile as form data.',400);})
      :await request.json().catch(()=>{throw new UploadError('Send JSON.',400);});
    const page=parsePage(body?.page),more=body?.more===true,tile=more?null:parseTile(body?.tile);
    const full=!more&&body?.quality==='full';
    if(full&&!lidarOverlaps(pageBounds(page)))throw new UploadError('No LiDAR survey reaches that page.',409);
    // An old page counts a build as sent on 201 with a pull_request link: point it at the build runs.
    const accepted=extra=>legacy?json(201,{pull_request:BUILD_RUNS,...extra},headers):json(202,extra,headers);
    key=more?`${page.id}/more/${now()}`:`${page.id}/${tile.id}`;  // a batch holds nothing once started
    scope=full?'full':'build';
    const grant=await quota(env,'reserve',{scope,visitor:await visitorOf(request,env),key,now:now(),
      perVisitor:Number(full?env.FULL_PER_VISITOR_PER_HOUR||3:env.PER_VISITOR_PER_HOUR||4),
      global:Number(full?env.FULL_GLOBAL_PER_HOUR||40:env.GLOBAL_PER_HOUR||20),lockMs:BUILD_LOCK_MS});
    if(!grant.ok){
      if(grant.status===409)return accepted({status:'building',page:page.id});  // already on its way
      return json(grant.status||429,{error:grant.error},{...headers,...(grant.retryAfter?{'Retry-After':String(grant.retryAfter)}:{})});
    }
    reserved=true;
    const hf=hub({fetch:fetcher}),repos=await hf.repos();
    const built=async ids=>{
      const paths=ids.map(id=>`${page.root}/${id}/tile.json`),found=new Set();
      for(const repo of repos)for(const path of await hf.exists(repo,paths))found.add(path.split('/').at(-2));
      return found;
    };
    // A tile built before the current trees or colour is built again; a current one is refused (at full
    // quality: one already at full quality with the current layers).
    if(tile&&(await built([tile.id])).size){
      const published=(await hf.readJson(repos,`${page.root}/${tile.id}/tile.json`))?.data;
      const current=!staleParts(published?.layers).length;
      if(current&&!full)throw new UploadError('That tile is already built.',409);
      if(!full&&isFull(published))throw new UploadError('That tile is built at full quality.',409);
      if(current&&isFull(published))throw new UploadError('That tile is already at full quality.',409);
    }
    const plan=await hf.readJson(repos,`${page.root}/plan.json`);
    if(!plan)throw new UploadError('That page is not planned yet.',409);
    // The full-quality lane upgrades a stale plan itself (atlas_page.prepare_page).
    if(!full&&staleParts(plan.data).length)throw new UploadError('That page needs a fresh plan first.',409);
    if(tile&&!plan.data?.tiles?.some(t=>t.id===tile.id))throw new UploadError('That tile is open sea.',409);
    if(full){
      const tiles=buildSet(tile.id,pickDecoys(plan.data,tile.id,{count:FULL_DECOYS}));
      await dispatch(env,fetcher,'full-tiles.yml',{page:page.id,tiles:tiles.join(',')});
      await quota(env,'settle',{scope,key,now:now(),lockMs:BUILD_LOCK_MS});
      return json(202,{status:'building',quality:'full',page:page.id,tiles:tiles.length,ids:tiles},headers);
    }
    const count=body?.simple===true?SIMPLE_DECOYS:DECOYS;
    // Shuffled once, then checked in batches until enough are unbuilt (a mostly built page needs more batches).
    const pool=pickDecoys(plan.data,tile?.id,{count:Infinity}),fresh=[];
    for(let at=0;at<pool.length&&fresh.length<count&&at<count*12;at+=count*3){
      const batch=pool.slice(at,at+count*3),done=await built(batch);
      fresh.push(...batch.filter(id=>!done.has(id)).slice(0,count-fresh.length));
    }
    if(more&&!fresh.length)throw new UploadError('Every tile of this area is built or on its way.',409);
    const tiles=more?buildSet(fresh[0],fresh):buildSet(tile.id,fresh);
    await dispatch(env,fetcher,'build-tiles.yml',{page:page.id,tiles:tiles.join(',')});
    await quota(env,more?'release':'settle',{scope,key,now:now(),lockMs:BUILD_LOCK_MS});
    return accepted({status:'building',page:page.id,tiles:tiles.length,ids:tiles});
  }catch(error){
    if(reserved&&key)await quota(env,'release',{scope,key}).catch(()=>{});
    if(error instanceof UploadError||error instanceof HubError)return json(error.status,{error:error.message},headers);
    return json(500,{error:'The gateway failed. Try again later.'},headers);
  }
}

async function dispatch(env,fetcher,workflow,inputs){
  const repo=env.GITHUB_REPO||'EricSpencer00/earthcraft';
  const response=await fetcher(`https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,{method:'POST',
    headers:{Authorization:`Bearer ${env.GH_TOKEN}`,Accept:'application/vnd.github+json','User-Agent':'earthcraft-gateway',
      'X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json'},
    body:JSON.stringify({ref:env.GITHUB_REF||'main',inputs})});
  if(response.status!==204)throw new HubError(`GitHub answered ${response.status} when asked to build the tile.`);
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
    const hf=hub({fetch:fetcher}),repos=await hf.repos();
    const ledger=await hf.readJson(repos,LEDGER);
    if(ledger?.data?.pages?.[page.id])return json(200,{status:'known',page:page.id},headers);
    // A plan made before the current terrain, trees or colour is planned again (atlas_page.py prepare upgrades it).
    const plan=await hf.readJson(repos,`${page.root}/plan.json`);
    if(plan&&!staleParts(plan.data).length)return json(200,{status:'planned',page:page.id},headers);
    const skip=`${page.root}/skip.json`;
    if(!plan)for(const repo of repos)if((await hf.exists(repo,[skip])).has(skip))return json(200,{status:'planned',page:page.id},headers);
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

