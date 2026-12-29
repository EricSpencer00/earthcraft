// dashboard/contribute-tile.mjs: which search results offer a build, and the two gateway calls.
import assert from 'node:assert/strict';
import {buildTile,buildable,requestPlan,requestBuild,sendTile,localSource,isSimple} from '../dashboard/contribute-tile.mjs';
import {RegionClient} from '../dashboard/anvil.mjs';
import {readFileSync} from 'node:fs';

const plan={tiles:[{id:'1_1'}]},G='https://gateway.example';
for(const [result,gateway,expected] of [
  [{status:'missing',plan},'',true],[{status:'queued',plan},'',true],[{status:'planned',plan},'',true],
  [{status:'queued',plan:null},G,false],[{status:'published'},G,false],[{status:'sea'},G,false],
  [{status:'unplanned'},'',false],[{status:'unplanned'},G,true],
])assert.equal(buildable(result,gateway),expected,JSON.stringify([result,gateway]));

const calls=[];
const fetch=async(url,init)=>{calls.push({url,init});
  if(url.endsWith('/v1/pages'))return Response.json(JSON.parse(init.body).page==='ec1/b0001/c0001'?{error:'Polar pages are not built.'}:{status:'planning'},
    {status:JSON.parse(init.body).page==='ec1/b0001/c0001'?422:202});
  return Response.json({status:'building',tiles:3,ids:['0_0','1_1','5_9']},{status:202});
};
assert.deepEqual(await requestPlan({page:'ec1/b0376/c0680',lonlat:[3.39,6.45],gateway:G+'/',fetch}),{status:'planning'});
assert.equal(calls[0].url,`${G}/v1/pages`);assert.equal(calls[0].init.credentials,'omit');
assert.deepEqual(JSON.parse(calls[0].init.body),{page:'ec1/b0376/c0680',lonlat:[3.39,6.45]});
await assert.rejects(requestPlan({page:'ec1/b0001/c0001',gateway:G,fetch}),/Polar pages/);
await assert.rejects(requestPlan({page:'ec1/b0376/c0680',gateway:'',fetch}),/not running/);
assert.deepEqual(await requestBuild({page:'p',tile:'t',gateway:''}),{status:'not-configured'});
const sent=await requestBuild({page:'ec1/b0376/c0680',tile:'1_1',simple:true,gateway:G,fetch});
assert.deepEqual(sent,{status:'building',tiles:3,ids:['0_0','1_1','5_9']});assert.equal(calls.at(-1).url,`${G}/v1/tiles`);
assert.deepEqual(JSON.parse(calls.at(-1).init.body),{page:'ec1/b0376/c0680',tile:'1_1',simple:true},'only the tile name is sent');

// The gateway refuses a tile whose page plan is out of date. The send asks for a fresh plan, waits for it and sends
// again; when none comes it says so ('waiting') and never claims the tile was sent.
{
  const STALE={error:'That page needs a fresh plan first.'},go={status:'building',tiles:17,ids:['1_1']};
  const send=async({tiles,pages={status:'planning'},ready=[true]})=>{
    const asked=[];let waits=0,polls=0;
    const answer=await sendTile({page:'ec1/b0376/c0680',tile:'1_1',simple:false,lonlat:[3.39,6.45],gateway:G,pollMs:10,waitMs:50,sleep:async()=>{},
      onWait:()=>{waits++;},planned:async()=>{polls++;const next=ready.length>1?ready.shift():ready[0];if(next instanceof Error)throw next;return next;},
      fetch:async(url,init)=>{asked.push(url.split('/').at(-1));if(url.endsWith('/pages'))return Response.json(pages,{status:202});
        const body=tiles.shift();return Response.json(body,{status:body===go?202:body.status??409});}});
    return {status:answer.status,asked:asked.join(),waits,polls};
  };
  assert.deepEqual(await send({tiles:[go]}),{status:'building',asked:'tiles',waits:0,polls:0});
  assert.deepEqual(await send({tiles:[STALE,go],ready:[false,Error('offline'),true]}),{status:'building',asked:'tiles,pages,tiles',waits:1,polls:3});
  assert.deepEqual(await send({tiles:[{error:'That page is not planned yet.'},go]}),{status:'building',asked:'tiles,pages,tiles',waits:1,polls:1});
  assert.deepEqual(await send({tiles:[STALE],ready:[false]}),{status:'waiting',asked:'tiles,pages',waits:1,polls:5});
  assert.deepEqual(await send({tiles:[STALE,STALE]}),{status:'waiting',asked:'tiles,pages,tiles',waits:1,polls:1});
  assert.deepEqual(await send({tiles:[STALE],pages:{status:'known'}}),{status:'waiting',asked:'tiles,pages',waits:0,polls:0});
  assert.deepEqual(await send({tiles:[STALE,go],pages:{status:'planned'}}),{status:'building',asked:'tiles,pages,tiles',waits:0,polls:0});
  assert.deepEqual(await send({tiles:[{error:'That tile is already built.'}]}),{status:'refused',asked:'tiles',waits:0,polls:0});
}

// The preview reads the built region from memory, through the same Range reader as the dataset.
const region=new Uint8Array(readFileSync(new URL('./fixtures/gateway/water-tower-clean-r.0.0.mcp',import.meta.url)));
const files={'tile.json':new Uint8Array(2),'region/r.0.0.mcp':region},source=localSource(files);
const client=new RegionClient(source),loaded=[];
await client.loadChunks([[1,1],[2,2],[3,3],[9,9]],{onChunk(r){loaded.push(r.cx+','+r.status);}});
assert.deepEqual(loaded.sort(),['1,ok','2,ok','3,ok','9,absent']);
assert.equal(isSimple(files),true);assert.equal(isSimple({'region/r.0.0.mcp':new Uint8Array(800*1024)}),false);

// Python dying in one worker costs a restart; a second death, or a failure of the tile itself, is reported.
{
  let made=0,stopped=0;const answers=[];  // one queue: a live worker is kept for the next tile
  const run=async(...next)=>{
    answers.push(...next);made=stopped=0;const said=[];
    const makeWorker=()=>{made++;return {terminate(){stopped++;},postMessage(){const data=answers.shift();queueMicrotask(()=>this.onmessage({data}));}};};
    const result=await buildTile({page:'p',tile:'1_1'},text=>said.push(text),makeWorker).catch(error=>error.message);
    return {result:result.type||result,made,stopped,said:said.length};
  };
  const crash={type:'error',message:'null function',crashed:true};
  assert.deepEqual(await run({type:'done'}),{result:'done',made:1,stopped:0,said:0});
  assert.deepEqual(await run(crash,crash),{result:'null function',made:1,stopped:2,said:1});
  assert.deepEqual(await run(crash,{type:'done'}),{result:'done',made:2,stopped:1,said:1});
  assert.deepEqual(await run({type:'error',message:'No such tile'}),{result:'No such tile',made:0,stopped:0,said:0});
}
console.log('contribute tile passed');
