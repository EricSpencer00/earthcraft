// dashboard/atlas.mjs against pyproj (tests/fixtures/atlas/points.json, from tests/atlas_fixture.py).
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {BAND_COUNT,addressFor,locate,pageBounds,pageEnvelope,pageId,pageRoot} from '../dashboard/atlas.mjs';

const fixture=JSON.parse(readFileSync(new URL('./fixtures/atlas/points.json',import.meta.url)));
assert.equal(BAND_COUNT,fixture.band_count);
let worstBlock=0,worstDegree=0;
for(const point of fixture.points){
  const [lon,lat]=point.lonlat,address=addressFor(lon,lat),label=point.name;
  assert.deepEqual(address,{band:point.band,column:point.column},label);
  assert.equal(pageId(address),point.page,label);
  assert.equal(pageRoot(address),point.root,label);
  const bounds=pageBounds(address);
  for(const key of Object.keys(point.bounds))worstDegree=Math.max(worstDegree,Math.abs(bounds[key]-point.bounds[key]));
  assert.deepEqual(pageEnvelope(address),point.envelope,label);
  const found=locate(lon,lat);
  worstBlock=Math.max(worstBlock,Math.abs(found.x-point.x),Math.abs(found.z-point.z));
  assert.equal(found.tile.id,point.tile,label);
}
assert.ok(worstDegree<1e-9,`page bounds within 1e-9 degrees (worst ${worstDegree})`);
assert.ok(worstBlock<1e-3,`page-local X/Z within a millimetre (worst ${worstBlock} m)`);
assert.equal(locate(0,89.99).polar,true);
assert.equal(locate(15.6356,86).polar,true);
assert.equal(locate(-122.4194,37.7749).polar,false);
assert.throws(()=>locate(0,91));
assert.throws(()=>locate(Number.NaN,0));
console.log(`atlas addressing passed (${fixture.points.length} points; worst ${worstBlock.toExponential(1)} m, ${worstDegree.toExponential(1)} deg)`);
