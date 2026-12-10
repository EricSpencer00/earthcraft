import assert from 'node:assert/strict';
import {geocoder,GeocodeError,NOMINATIM} from '../dashboard/geocode.mjs';

// A fake clock: sleep advances it, so the 1 s spacing is checked without waiting.
function harness(answer){
  let clock=0;const calls=[];
  const fetch=async(url,init)=>{calls.push({url:new URL(url),at:clock,init});return answer(new URL(url),calls.length);};
  const lookup=geocoder({fetch,now:()=>clock,sleep:async ms=>{clock+=ms;},language:'en-US'});
  return {lookup,calls,tick:ms=>{clock+=ms;}};
}
const json=(body,status=200)=>({ok:status>=200&&status<300,status,json:async()=>body});

{
  const {lookup,calls}=harness(url=>json([{lat:'41.9484',lon:'-87.6553',display_name:`Wrigley Field, ${url.searchParams.get('q')}`}]));
  const found=await lookup('1060 W Addison St, Chicago');
  assert.deepEqual(found.coordinates,[-87.6553,41.9484]);
  assert.equal(found.source,'nominatim');
  const url=calls[0].url;
  assert.equal(url.origin+url.pathname,NOMINATIM);
  assert.equal(url.searchParams.get('format'),'jsonv2');
  assert.equal(url.searchParams.get('limit'),'1');
  assert.equal(url.searchParams.get('accept-language'),'en-US');
  // The same query, in any case or spacing, is answered from the session cache.
  await lookup('  1060 w addison st,   chicago ');
  assert.equal(calls.length,1);
  // Two new queries submitted together go one at a time, at least 1.1 s apart.
  await Promise.all([lookup('Paris'),lookup('Lagos')]);
  assert.equal(calls.length,3);
  assert.ok(calls[2].at-calls[1].at>=1100&&calls[1].at-calls[0].at>=1100);
  // Too short to search: no request.
  assert.equal(await lookup('ab'),null);
  assert.equal(calls.length,3);
}
{
  const {lookup}=harness(()=>json([]));
  assert.equal(await lookup('nowhere at all'),null);
}
{
  const {lookup}=harness(()=>json([{lat:'95',lon:'0'}]));
  assert.equal(await lookup('bad latitude'),null);
}
{
  // 429 says busy; a failure is not cached, so the next submit asks again.
  const {lookup,calls}=harness((url,n)=>n===1?json({},429):json([{lat:'48.85',lon:'2.35',display_name:'Paris'}]));
  await assert.rejects(lookup('Paris'),error=>error instanceof GeocodeError&&/busy/.test(error.message));
  assert.deepEqual((await lookup('Paris')).coordinates,[2.35,48.85]);
  assert.equal(calls.length,2);
}
{
  const {lookup}=harness(()=>{throw TypeError('network down');});
  await assert.rejects(lookup('Paris'),error=>error instanceof GeocodeError&&/latitude, longitude/.test(error.message));
}
console.log('geocode passed');
