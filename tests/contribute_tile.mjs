// dashboard/contribute-tile.mjs: which search results offer a build, and the two gateway calls.
import assert from 'node:assert/strict';
import {buildable,requestPlan,contributeTile} from '../dashboard/contribute-tile.mjs';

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
  return Response.json({pull_request:'https://huggingface.co/datasets/x/discussions/1'},{status:201});
};
assert.deepEqual(await requestPlan({page:'ec1/b0376/c0680',lonlat:[3.39,6.45],gateway:G+'/',fetch}),{status:'planning'});
assert.equal(calls[0].url,`${G}/v1/pages`);assert.equal(calls[0].init.credentials,'omit');
assert.deepEqual(JSON.parse(calls[0].init.body),{page:'ec1/b0376/c0680',lonlat:[3.39,6.45]});
await assert.rejects(requestPlan({page:'ec1/b0001/c0001',gateway:G,fetch}),/Polar pages/);
await assert.rejects(requestPlan({page:'ec1/b0376/c0680',gateway:'',fetch}),/not running/);
assert.deepEqual(await contributeTile({page:'p',tile:'t',files:{},gateway:''}),{status:'not-configured'});
const sent=await contributeTile({page:'ec1/b0376/c0680',tile:'1_1',files:{'tile.json':new Uint8Array(2)},gateway:G,fetch});
assert.equal(sent.status,'sent');assert.equal(calls.at(-1).url,`${G}/v1/tiles`);
console.log('contribute tile passed');
