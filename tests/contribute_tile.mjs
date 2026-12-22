// dashboard/contribute-tile.mjs: which search results offer a build, and the two gateway calls.
import assert from 'node:assert/strict';
import {buildTile,buildable,requestPlan,requestBuild,localSource,isSimple} from '../dashboard/contribute-tile.mjs';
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
