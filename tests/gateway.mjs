// The contribution gateway (gateway/src) against a fake Hub and an in-memory Durable Object.
import assert from 'node:assert/strict';
import {handle,Quota} from '../gateway/src/gateway.mjs';
import {checkPackedRegion,UploadError} from '../gateway/src/checks.mjs';

const SITE='https://ericspencer.us',PAGE='ec1/b0865/c0309',ROOT='tiles/atlas/v3/ec1/b0865/c0309',TILE='7_-2';
const BASE='EricSpencer00/earthcraft',SHARD2=`${BASE}-shard-2`;
const hex=async bytes=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))].map(b=>b.toString(16).padStart(2,'0')).join('');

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
const enc=value=>new TextEncoder().encode(typeof value==='string'?value:JSON.stringify(value));
async function tileFiles({tile=TILE,mutate=m=>m,region=packedRegion()}={}){
  const [tx,tz]=tile.split('_').map(Number),base=`${ROOT}/${tile}`;
  const files=new Map([['earthcraft.json',enc({spawn:[0,64,0]})],[`region/r.${tx}.${tz}.mcp`,region],
    ['receipts/sources.json',enc({tile,stage:'sources',result:'pass'})],['receipts/geometry.json',enc({tile,stage:'geometry',result:'pass'})]]);
  const listed=[];
  for(const [name,bytes] of files)listed.push({path:`${base}/${name}`,bytes:bytes.length,sha256:await hex(bytes)});
  files.set('tile.json',enc(mutate({schema:'earthcraft.generated-tile.v2',tile,region:{x:tx,z:tz},quality:'LQ',installable:true,
    files:listed,plan_sha256:'a'.repeat(64)})));
  return files;
}
function form(files,{page=PAGE,tile=TILE}={}){
  const f=new FormData();f.set('page',page);f.set('tile',tile);f.set('client','earthcraft-browser/1');
  for(const [name,bytes] of files)f.set(name,new Blob([bytes]),name.split('/').pop());
  return f;
}
async function post(env,body,{origin=SITE,ip='203.0.113.9',fetch}={}){
  const probe=new Request('https://gateway.test/v1/tiles',{method:'POST',body});
  const bytes=new Uint8Array(await probe.arrayBuffer());
  const request=new Request('https://gateway.test/v1/tiles',{method:'POST',body:bytes,
    headers:{Origin:origin,'CF-Connecting-IP':ip,'Content-Type':probe.headers.get('Content-Type'),'Content-Length':String(bytes.length)}});
  const response=await handle(request,env,{fetch});
  return {status:response.status,body:await response.json(),headers:response.headers};
}

// A fake Hub. state.published: paths per repo; state.plan; state.titles; records every call.
function fakeHub(state){
  const calls=[];
  const fetch=async(url,init={})=>{
    const u=new URL(url),auth=new Headers(init.headers||{}).get('Authorization');
    calls.push({url:u.href,method:init.method||'GET',auth,body:init.body});
    if(u.host==='s3.example.test'){assert.equal(auth,null,'the token never goes to the upload host');return new Response(null,{status:200});}
    assert.equal(u.host,'huggingface.co');
    let m;
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)$/)))return new Response('{}',{status:[BASE,SHARD2].includes(m[1])?200:401});
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/paths-info\/main$/))){
      const asked=new URLSearchParams(init.body).getAll('paths');
      return Response.json(asked.filter(p=>state.published?.[m[1]]?.includes(p)).map(path=>({type:'file',path})));
    }
    if((m=u.pathname.match(/^\/datasets\/([^/]+\/[^/]+)\/resolve\/main\/(.+)$/))){
      if(m[2]==='tiles/atlas/v3/ec1/ledger.json'&&state.ledger&&m[1]===BASE)return Response.json(state.ledger);
      return m[2]===`${ROOT}/plan.json`&&state.plan&&m[1]===BASE?Response.json(state.plan):new Response('',{status:404});
    }
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/discussions$/)))return Response.json({discussions:(state.titles||[]).map(title=>({title}))});
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/preupload\/main$/))){
      assert.equal(auth,'Bearer hf_secret');
      return Response.json({files:JSON.parse(init.body).files.map(f=>({path:f.path,uploadMode:f.path.endsWith('.mcp')?'lfs':'regular'}))});
    }
    if(u.pathname===`/datasets/${SHARD2}.git/info/lfs/objects/batch`){
      const body=JSON.parse(init.body);
      return Response.json({objects:body.objects.map(o=>({...o,actions:{upload:{href:`https://s3.example.test/${o.oid}`,header:{'x-amz-test':'1'}}}}))});
    }
    if((m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/commit\/main$/))){
      assert.equal(u.searchParams.get('create_pr'),'1');assert.equal(auth,'Bearer hf_secret');
      state.commits=(state.commits||[]).concat({repo:m[1],lines:init.body.split('\n').map(line=>JSON.parse(line))});
      return Response.json({commitOid:'c0ffee',pullRequestUrl:`https://huggingface.co/datasets/${m[1]}/discussions/7`});
    }
    throw Error('unexpected '+url);
  };
  return {fetch,calls};
}
function memoryQuota(){
  const data=new Map();
  const storage={get:async k=>structuredClone(data.get(k)),put:async(k,v)=>{data.set(k,structuredClone(v));},delete:async k=>data.delete(k),
    list:async({prefix})=>new Map([...data].filter(([k])=>k.startsWith(prefix)))};
  const object=new Quota({storage});
  return {data,ns:{idFromName:name=>name,get:()=>({fetch:(url,init)=>object.fetch(new Request(url,init))})}};
}
const plan={tile_prefix:ROOT,tiles:[{id:TILE},{id:'8_-2'}]};
const environment=(extra={})=>({HF_TOKEN:'hf_secret',IP_SALT:'salt',QUOTA:memoryQuota().ns,...extra});

{
  // CORS: the site's origin only.
  const env=environment();
  const ok=await handle(new Request('https://gateway.test/v1/tiles',{method:'OPTIONS',headers:{Origin:SITE}}),env);
  assert.equal(ok.status,204);assert.equal(ok.headers.get('Access-Control-Allow-Origin'),SITE);
  // The same routes under the site's own origin (ericspencer.us/earthcraft/api/*).
  const health=await handle(new Request('https://ericspencer.us/earthcraft/api/v1/health'),env);
  assert.equal(health.status,200);assert.equal((await health.json()).ok,true);
  const other=await post(env,form(await tileFiles()),{origin:'https://evil.example',fetch:fakeHub({plan}).fetch});
  assert.equal(other.status,403);
  assert.equal((await post({...env,HF_TOKEN:''},form(await tileFiles()),{fetch:fakeHub({plan}).fetch})).status,503);
}
{
  // A good tile: one pull request on the newest shard, the region through LFS, JSON inline.
  const state={plan},hubFake=fakeHub(state),env=environment();
  const result=await post(env,form(await tileFiles()),{fetch:hubFake.fetch});
  assert.equal(result.status,201,JSON.stringify(result.body));
  assert.equal(result.body.repo,SHARD2);
  assert.match(result.body.pull_request,/shard-2\/discussions\/7$/);
  const [commit]=state.commits;
  assert.equal(commit.repo,SHARD2);
  assert.match(commit.lines[0].value.summary,new RegExp(`${PAGE}/${TILE}`));
  assert.match(commit.lines[0].value.description,/earthcraft\.browser-contribution\.v1/);
  assert.doesNotMatch(commit.lines[0].value.description,/203\.0\.113\.9/,'no visitor IP in the dataset');
  const paths=commit.lines.slice(1).map(line=>[line.key,line.value.path]);
  assert.deepEqual(paths.map(p=>p[1]).sort(),['earthcraft.json','receipts/geometry.json','receipts/sources.json',`region/r.7.-2.mcp`,'tile.json'].map(n=>`${ROOT}/${TILE}/${n}`).sort());
  assert.equal(paths.find(p=>p[1].endsWith('.mcp'))[0],'lfsFile');
  assert.ok(hubFake.calls.some(c=>c.url.startsWith('https://s3.example.test/')&&c.method==='PUT'));
  // The same tile again is refused while its pull request is open.
  const again=await post(env,form(await tileFiles()),{fetch:fakeHub({plan}).fetch,ip:'203.0.113.10'});
  assert.equal(again.status,409);
}
{
  // Refusals: published, proposed, unplanned, not in the plan, broken region, wrong digests, wrong file set.
  const cases=[
    [{plan,published:{[BASE]:[`${ROOT}/${TILE}/tile.json`]}},await tileFiles(),{},409,/already built/],
    [{plan,titles:[`Atlas tile ${PAGE}/${TILE} (browser contribution)`]},await tileFiles(),{},409,/already proposed/],
    [{},await tileFiles(),{},409,/not planned/],
    [{plan:{tile_prefix:ROOT,tiles:[{id:'8_-2'}]}},await tileFiles(),{},422,/not a land tile/],
    [{plan},await tileFiles({region:new Uint8Array(20000)}),{},422,/packed/],
    [{plan},await tileFiles({mutate:m=>({...m,files:m.files.map(f=>({...f,sha256:'0'.repeat(64)}))})}),{},422,/sha256/],
    [{plan},await tileFiles({mutate:m=>({...m,tile:'8_-2'})}),{},422,/another tile/],
    [{plan},await tileFiles({mutate:m=>({...m,quality:'scan-roof'})}),{},422,/LQ/],
    [{plan},new Map([...(await tileFiles())].slice(0,3)),{},422,/exactly these files/],
    [{plan},await tileFiles(),{page:'ec1/b0000/c0000'},422,/Polar/],
    [{plan},await tileFiles(),{tile:'7-2'},422,/tile must/],
  ];
  for(const [state,files,where,status,message] of cases){
    const env=environment();
    const result=await post(env,form(files,where),{fetch:fakeHub(state).fetch});
    assert.equal(result.status,status,JSON.stringify(result.body));
    assert.match(result.body.error,message);
    // A refused tile is not held: a corrected upload may follow at once.
    if(status===409&&!/already/.test(result.body.error))continue;
  }
}
{
  // A refused upload releases its tile, so a corrected upload is accepted.
  const env=environment(),state={plan};
  assert.equal((await post(env,form(await tileFiles({region:new Uint8Array(20000)})),{fetch:fakeHub(state).fetch})).status,422);
  assert.equal((await post(env,form(await tileFiles()),{fetch:fakeHub(state).fetch})).status,201);
}
{
  // Hourly limits: per visitor, then for the whole Worker.
  const env=environment({PER_VISITOR_PER_HOUR:'2',GLOBAL_PER_HOUR:'3'}),state={plan:{tile_prefix:ROOT,tiles:['1_1','2_2','3_3','4_4'].map(id=>({id}))}};
  const send=(tile,ip)=>tileFiles({tile}).then(files=>post(env,form(files,{tile}),{fetch:fakeHub(state).fetch,ip}));
  assert.equal((await send('1_1','198.51.100.1')).status,201);
  assert.equal((await send('2_2','198.51.100.1')).status,201);
  const limited=await send('3_3','198.51.100.1');
  assert.equal(limited.status,429);assert.ok(Number(limited.headers.get('Retry-After'))>0);
  assert.equal((await send('3_3','198.51.100.2')).status,201);
  assert.equal((await send('4_4','198.51.100.3')).status,429);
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
  const env=environment({GH_TOKEN:'gh_secret',PAGES_PER_VISITOR_PER_HOUR:'2',PAGES_PER_HOUR:'4'}),dispatched=[];
  const github=state=>{
    const hubFetch=fakeHub(state).fetch;
    return async(url,init={})=>{
      const u=new URL(url);
      if(u.host!=='api.github.com')return hubFetch(url,init);
      assert.equal(u.pathname,'/repos/EricSpencer00/earthcraft/actions/workflows/plan-page.yml/dispatches');
      assert.equal(new Headers(init.headers).get('Authorization'),'Bearer gh_secret');
      dispatched.push(JSON.parse(init.body));
      return new Response(null,{status:state.githubStatus||204});
    };
  };
  const ask=async(body,{state={},ip='198.51.100.7',origin=SITE,environmentOverride=env}={})=>{
    const text=JSON.stringify(body);
    const response=await handle(new Request('https://gateway.test/v1/pages',{method:'POST',body:text,
      headers:{Origin:origin,'CF-Connecting-IP':ip,'Content-Type':'application/json','Content-Length':String(text.length)}}),
      environmentOverride,{fetch:github(state)});
    return {status:response.status,body:await response.json()};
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
  assert.equal((await post(env,form(await tileFiles()),{fetch:fakeHub({plan}).fetch,ip:'198.51.100.8'})).status,201,'tiles count apart');
}
console.log('gateway passed');
