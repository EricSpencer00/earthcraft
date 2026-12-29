// The contribution gateway (gateway/src) against a fake Hub, a fake GitHub and an in-memory Durable Object.
import assert from 'node:assert/strict';
import {handle,Quota} from '../gateway/src/gateway.mjs';
import {checkPackedRegion,UploadError} from '../gateway/src/checks.mjs';
import {pickDecoys,buildSet,DECOYS,SIMPLE_DECOYS} from '../gateway/src/decoys.mjs';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';

const SITE='https://ericspencer.us',PAGE='ec1/b0865/c0309',ROOT='tiles/atlas/v3/ec1/b0865/c0309',TILE='7_-2';
const BASE='EricSpencer00/earthcraft',SHARD2=`${BASE}-shard-2`;

// A packed region holding one zlib chunk record (region_pack.py layout).
function packedRegion(){
  const header=16+1024*12+1024*4,payload=new Uint8Array([0x78,0x9c,0x03,0x00,0x00,0x00,0x00,0x01]);
  const record=new Uint8Array(5+payload.length),view=new DataView(record.buffer);
  view.setUint32(0,payload.length+1);record[4]=2;record.set(payload,5);
  const out=new Uint8Array(header+record.length),dv=new DataView(out.buffer);
  out.set(new TextEncoder().encode('ECRPACK1'));dv.setUint32(8,3*4096);dv.setUint32(12,0);
  dv.setUint32(16,header);dv.setUint32(20,record.length);dv.setUint32(24,1);
  const loc=16+1024*12;out[loc+2]=2;out[loc+3]=1;
  out.set(record,header);
  return out;
}

// A fake Hub (public reads only) and GitHub. state.published: paths per repo; state.plan; state.ledger.
function fakeServices(state,dispatched=[]){
  return async(url,init={})=>{
    const u=new URL(url),auth=new Headers(init.headers||{}).get('Authorization');
    if(u.host==='api.github.com'){
      assert.equal(auth,'Bearer gh_secret');
      const workflow=u.pathname.match(/\/actions\/workflows\/([^/]+)\/dispatches$/)[1];
      dispatched.push({workflow,...JSON.parse(init.body)});
      return new Response(null,{status:state.githubStatus||204});
    }
    assert.equal(u.host,'huggingface.co');assert.equal(auth,null,'the gateway sends no Hub token');
    let m;
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)$/)))return new Response('{}',{status:[BASE,SHARD2].includes(m[1])?200:401});
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/paths-info\/main$/))){
      const asked=new URLSearchParams(init.body).getAll('paths');
      return Response.json(asked.filter(p=>state.published?.[m[1]]?.includes(p)).map(path=>({type:'file',path})));
    }
    if((m=u.pathname.match(/^\/datasets\/([^/]+\/[^/]+)\/resolve\/main\/(.+)$/))){
      if(m[2]==='tiles/atlas/v3/ec1/ledger.json'&&state.ledger&&m[1]===BASE)return Response.json(state.ledger);
      if(m[2].endsWith('/tile.json'))return state.published?.[m[1]]?.includes(m[2])
        ?Response.json({layers:state.stale?.includes(m[2])?{...VERSIONS,canopy:null}:VERSIONS,
          quality:state.full?.includes(m[2])?'scan-points-and-roof':'LQ'}):new Response('',{status:404});
      if(m[2].endsWith('/plan.json')&&state.published?.[m[1]]?.includes(m[2]))return Response.json({...VERSIONS,...(state.stalePlan?{canopy:null}:{})});
      const plan=Object.entries(state.plans||{[PAGE]:state.plan}).find(([page])=>m[2]===`tiles/atlas/v3/${page}/plan.json`)?.[1];
      return plan&&m[1]===BASE?Response.json(plan):new Response('',{status:404});
    }
    throw Error('unexpected '+url);
  };
}
function memoryQuota(){
  const data=new Map();
  const storage={get:async k=>structuredClone(data.get(k)),put:async(k,v)=>{data.set(k,structuredClone(v));},delete:async k=>data.delete(k),
    list:async({prefix})=>new Map([...data].filter(([k])=>k.startsWith(prefix)))};
  const object=new Quota({storage});
  return {data,ns:{idFromName:name=>name,get:()=>({fetch:(url,init)=>object.fetch(new Request(url,init))})}};
}
const tiles=n=>Array.from({length:n},(_,i)=>({id:`${i}_${i%7}`}));
const plan={...VERSIONS,tile_prefix:ROOT,tiles:[{id:TILE},...tiles(200)]};
const environment=(extra={})=>({GH_TOKEN:'gh_secret',IP_SALT:'salt',QUOTA:memoryQuota().ns,...extra});
async function send(env,body,{path='/v1/tiles',state={plan},ip='203.0.113.9',origin=SITE,dispatched=[]}={}){
  const text=JSON.stringify(body);
  const response=await handle(new Request(`https://gateway.test${path}`,{method:'POST',body:text,
    headers:{Origin:origin,'CF-Connecting-IP':ip,'Content-Type':'application/json','Content-Length':String(text.length)}}),
    env,{fetch:fakeServices(state,dispatched)});
  return {status:response.status,body:await response.json(),headers:response.headers};
}

{
  // Decoys: uniform over the page, never the asked-for tile, and the set is sorted.
  const picked=pickDecoys(plan,TILE,{count:DECOYS});
  assert.equal(picked.length,DECOYS);assert.ok(!picked.includes(TILE));assert.equal(new Set(picked).size,DECOYS);
  assert.deepEqual(pickDecoys(plan,TILE,{count:5,exclude:new Set(plan.tiles.map(t=>t.id))}),[]);
  const set=buildSet(TILE,picked);assert.deepEqual(set,[...set].sort());assert.equal(set.length,DECOYS+1);
  // Spread: over many draws every tile of the page comes up, not a neighbourhood of the asked-for one.
  const seen=new Set();for(let i=0;i<60;i++)for(const id of pickDecoys(plan,TILE))seen.add(id);
  assert.ok(seen.size>180,`decoys spread over the page (${seen.size} of 200)`);
}
{
  // CORS: the site's origin only.
  const env=environment();
  const ok=await handle(new Request('https://gateway.test/v1/tiles',{method:'OPTIONS',headers:{Origin:SITE}}),env);
  assert.equal(ok.status,204);assert.equal(ok.headers.get('Access-Control-Allow-Origin'),SITE);
  const health=await handle(new Request('https://ericspencer.us/earthcraft/api/v1/health'),env);
  assert.equal(health.status,200);assert.equal((await health.json()).ok,true);
  assert.equal((await send(env,{page:PAGE,tile:TILE},{origin:'https://evil.example'})).status,403);
  assert.equal((await send({...env,GH_TOKEN:''},{page:PAGE,tile:TILE})).status,503);
}
{
  // A tile request: one build of the tile among 16 unbuilt decoys (48 for a simple tile), sorted, no blocks sent.
  const env=environment(),dispatched=[];
  const published={[SHARD2]:plan.tiles.slice(1,120).map(t=>`${ROOT}/${t.id}/tile.json`)};
  const result=await send(env,{page:PAGE,tile:TILE},{state:{plan,published},dispatched});
  assert.equal(result.status,202,JSON.stringify(result.body));
  assert.deepEqual([result.body.status,result.body.tiles],['building',DECOYS+1]);
  const [run]=dispatched,list=run.inputs.tiles.split(',');
  assert.equal(run.workflow,'build-tiles.yml');assert.equal(run.inputs.page,PAGE);
  assert.ok(list.includes(TILE));assert.deepEqual(list,[...list].sort());assert.equal(list.length,DECOYS+1);
  assert.ok(list.every(id=>!published[SHARD2].includes(`${ROOT}/${id}/tile.json`)),'decoys are unbuilt tiles');
  // Asked again while it builds: no second run, the same answer.
  const again=await send(env,{page:PAGE,tile:TILE},{dispatched,ip:'203.0.113.10'});
  assert.deepEqual([again.status,again.body.status,dispatched.length],[202,'building',1]);
  const simple=await send(environment(),{page:PAGE,tile:'1_1',simple:true},{dispatched});
  assert.equal(simple.body.tiles,SIMPLE_DECOYS+1);
}
{
  // More of the area: another batch of random unbuilt tiles of the page, no tile named, repeatable.
  const env=environment(),dispatched=[];
  const first=await send(env,{page:PAGE,more:true},{dispatched});
  assert.deepEqual([first.status,first.body.tiles],[202,DECOYS]);
  assert.equal((await send(env,{page:PAGE,more:true},{dispatched})).status,202);
  assert.equal(dispatched.length,2);assert.ok(dispatched.every(r=>r.inputs.tiles.split(',').length===DECOYS));
  const full={plan:{...VERSIONS,tile_prefix:ROOT,tiles:[{id:'1_1'}]},published:{[BASE]:[`${ROOT}/1_1/tile.json`]}};
  assert.match((await send(environment(),{page:PAGE,more:true},{state:full})).body.error,/Every tile/);
}
{
  // A page loaded before gateway-4 uploads the built files as a form: accepted as a build of that tile,
  // its files ignored, answered the way that page counts as sent.
  const env=environment(),dispatched=[];
  const form=new FormData();form.set('page',PAGE);form.set('tile',TILE);form.set('client','earthcraft-site');
  form.set('tile.json',new Blob([new Uint8Array(2)]),'tile.json');
  const probe=new Request('https://gateway.test/v1/tiles',{method:'POST',body:form}),bytes=new Uint8Array(await probe.arrayBuffer());
  const response=await handle(new Request('https://gateway.test/v1/tiles',{method:'POST',body:bytes,headers:{Origin:SITE,'CF-Connecting-IP':'203.0.113.20',
    'Content-Type':probe.headers.get('Content-Type'),'Content-Length':String(bytes.length)}}),env,{fetch:fakeServices({plan},dispatched)});
  const result=await response.json();
  assert.equal(response.status,201,JSON.stringify(result));assert.match(result.pull_request,/build-tiles\.yml$/);
  assert.equal(dispatched.length,1);assert.ok(dispatched[0].inputs.tiles.split(',').includes(TILE));
  assert.deepEqual(result.ids,dispatched[0].inputs.tiles.split(','));
}
{
  // Refusals, and a refused request holds nothing.
  const cases=[
    [{plan,published:{[BASE]:[`${ROOT}/${TILE}/tile.json`]}},{},409,/already built/],
    [{},{},409,/not planned/],
    [{plan:{...plan,canopy:null,colour:null}},{},409,/fresh plan/],
    [{plan:{...VERSIONS,tile_prefix:ROOT,tiles:[{id:'8_-2'}]}},{},409,/open sea/],
    [{plan},{page:'ec1/b0000/c0000'},422,/Polar/],
    [{plan},{tile:'7-2'},422,/tile must/],
    [{plan,githubStatus:404},{},502,/GitHub/],
  ];
  for(const [state,where,status,message] of cases){
    const env=environment();
    const result=await send(env,{page:PAGE,tile:TILE,...where},{state});
    assert.equal(result.status,status,JSON.stringify(result.body));assert.match(result.body.error,message);
  }
  // Full quality: a current LQ tile, or one on a stale plan (the lane re-plans), goes to full-tiles.yml among
  // three decoys; a tile already at full quality, or a page no LiDAR reaches, is refused.
  {
    const tilePath=`${ROOT}/${TILE}/tile.json`,dispatched=[];
    const sent=await send(environment(),{page:PAGE,tile:TILE,quality:'full'},{state:{plan:{...plan,canopy:null},published:{[BASE]:[tilePath]}},dispatched});
    assert.equal(sent.status,202,JSON.stringify(sent.body));assert.equal(sent.body.quality,'full');
    assert.equal(dispatched[0].workflow,'full-tiles.yml');
    const ids=dispatched[0].inputs.tiles.split(',');assert.equal(ids.length,4);assert.ok(ids.includes(TILE));
    const full=await send(environment(),{page:PAGE,tile:TILE,quality:'full'},{state:{plan,published:{[BASE]:[tilePath]},full:[tilePath]}});
    assert.equal(full.status,409);assert.match(full.body.error,/full quality/);
    const lq=await send(environment(),{page:PAGE,tile:TILE},{state:{plan,published:{[BASE]:[tilePath]},stale:[tilePath],full:[tilePath]}});
    assert.equal(lq.status,409);assert.match(lq.body.error,/built at full quality/);
    const paris=await send(environment(),{page:'ec1/b0940/c0817',tile:'1_1',quality:'full'},{state:{plan}});
    assert.equal(paris.status,409);assert.match(paris.body.error,/LiDAR/);
  }
  // A tile built before the current trees and colour is built again.
  const tilePath=`${ROOT}/${TILE}/tile.json`;
  assert.equal((await send(environment(),{page:PAGE,tile:TILE},{state:{plan,published:{[BASE]:[tilePath]},stale:[tilePath]}})).status,202);
  const env=environment();
  assert.equal((await send(env,{page:PAGE,tile:TILE},{state:{plan,githubStatus:500}})).status,502);
  assert.equal((await send(env,{page:PAGE,tile:TILE})).status,202,'released after a failed dispatch');
}
{
  // Hourly limits: per visitor, then for the whole Worker.
  const env=environment({PER_VISITOR_PER_HOUR:'2',GLOBAL_PER_HOUR:'3'});
  const ask=(tile,ip)=>send(env,{page:PAGE,tile},{ip});
  assert.equal((await ask('1_1','198.51.100.1')).status,202);
  assert.equal((await ask('2_2','198.51.100.1')).status,202);
  const limited=await ask('3_3','198.51.100.1');
  assert.equal(limited.status,429);assert.ok(Number(limited.headers.get('Retry-After'))>0);
  assert.equal((await ask('3_3','198.51.100.2')).status,202);
  assert.equal((await ask('4_4','198.51.100.3')).status,429);
}
{
  assert.throws(()=>checkPackedRegion(new Uint8Array(10)),UploadError);
  assert.equal(checkPackedRegion(packedRegion()).chunks,1);
  // Packed by scripts/region_pack.py from the Water Tower region with its free sectors zeroed.
  const {readFileSync}=await import('node:fs');
  const real=new Uint8Array(readFileSync(new URL('./fixtures/gateway/water-tower-clean-r.0.0.mcp',import.meta.url)));
  assert.deepEqual(checkPackedRegion(real),{chunks:9,decodedBytes:45056});
}
{
  // Pages: a page nobody planned is handed to the Plan atlas page workflow once; known pages are not.
  const env=environment({PAGES_PER_VISITOR_PER_HOUR:'2',PAGES_PER_HOUR:'4'}),runs=[],dispatched=[];
  const ask=async(body,{state={},ip='198.51.100.7',origin=SITE,environmentOverride=env,path='/v1/pages'}={})=>{
    const result=await send(environmentOverride,body,{path,state,ip,origin,dispatched:runs});
    dispatched.length=0;dispatched.push(...runs.filter(r=>r.workflow==='plan-page.yml').map(({workflow,...r})=>r));
    return result;
  };
  const first=await ask({page:PAGE,lonlat:[3.3947,6.4541]});
  assert.deepEqual([first.status,first.body.status],[202,'planning']);
  assert.deepEqual(dispatched,[{ref:'main',inputs:{page:PAGE,lonlat:'3.394700 6.454100'}}]);
  // Asked again while it is planned: no second workflow run, and no visitor quota spent.
  assert.deepEqual([(await ask({page:PAGE})).status,dispatched.length],[202,1]);
  // Already planned, already skipped, or in the runner's ledger: nothing to start.
  assert.equal((await ask({page:'ec1/b0865/c0310'},{state:{published:{[SHARD2]:['tiles/atlas/v3/ec1/b0865/c0310/plan.json']}}})).body.status,'planned');
  assert.equal((await ask({page:'ec1/b0865/c0311'},{state:{published:{[BASE]:['tiles/atlas/v3/ec1/b0865/c0311/skip.json']}}})).body.status,'planned');
  assert.equal((await ask({page:'ec1/b0865/c0312'},{state:{ledger:{pages:{'ec1/b0865/c0312':{state:'complete'}}}}})).body.status,'known');
  assert.equal(dispatched.length,1);
  // A plan made before the current trees and colour (ec1/b0896/c0488, Detroit) is planned again.
  const stalePage='ec1/b0865/c0316',stalePath=`tiles/atlas/v3/${stalePage}/plan.json`;
  const fresh=environment(),staleRuns=[];
  const replanned=await send(fresh,{page:stalePage},{path:'/v1/pages',state:{published:{[SHARD2]:[stalePath]},stalePlan:true},dispatched:staleRuns});
  assert.deepEqual([replanned.body.status,staleRuns.length],['planning',1]);
  assert.equal((await send(fresh,{page:stalePage},{path:'/v1/pages',state:{published:{[SHARD2]:[stalePath]}},ip:'198.51.100.11'})).body.status,'planned');
  // Bad input, other origins, no token.
  assert.equal((await ask({page:'ec1/b0000/c0001'})).status,422);
  assert.equal((await ask({page:PAGE,lonlat:[500,1]})).status,422);
  assert.equal((await ask({page:'ec1/b0865/c0313'},{origin:'https://evil.example'})).status,403);
  assert.equal((await ask({page:'ec1/b0865/c0313'},{environmentOverride:{...env,GH_TOKEN:''}})).status,503);
  // A refused dispatch releases the page so it can be asked for again (the attempt still counts).
  assert.equal((await ask({page:'ec1/b0865/c0313'},{state:{githubStatus:404}})).status,502);
  assert.equal((await ask({page:'ec1/b0865/c0313'},{ip:'198.51.100.8'})).status,202);
  // Hourly limits for pages, separate from tiles.
  assert.equal((await ask({page:'ec1/b0865/c0314'},{ip:'198.51.100.8'})).status,202);
  assert.equal((await ask({page:'ec1/b0865/c0315'},{ip:'198.51.100.8'})).status,429);
  assert.equal((await ask({page:'ec1/b0865/c0315'},{ip:'198.51.100.9'})).status,429,'global page limit');
  assert.equal((await ask({page:PAGE,tile:TILE},{path:'/v1/tiles',state:{plan},ip:'198.51.100.8'})).status,202,'tiles count apart');
}
{
  // The Worker bundles these site modules, so a change to one has to deploy it: a gateway on older versions refuses
  // every tile built with the current ones.
  const {readdirSync,readFileSync}=await import('node:fs'),at=path=>new URL(`../${path}`,import.meta.url);
  const bundled=new Set(readdirSync(at('gateway/src')).flatMap(name=>[...readFileSync(at(`gateway/src/${name}`),'utf8').matchAll(/from '\.\.\/\.\.\/(dashboard\/[\w-]+\.mjs)'/g)].map(m=>m[1])));
  const deploy=readFileSync(at('.github/workflows/gateway-deploy.yml'),'utf8');
  assert.ok(bundled.has('dashboard/atlas-versions.mjs'));
  for(const path of bundled)assert.ok(deploy.includes(`- ${path}\n`),`gateway-deploy.yml does not run when ${path} changes`);
}
console.log('gateway passed');
