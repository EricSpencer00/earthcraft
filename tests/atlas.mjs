// dashboard/atlas.mjs against global_projection.py (tests/fixtures/atlas/points.json, from tests/atlas_fixture.py).
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {CUTS,LOBES,blockAt,lobeOf,locate,pageBounds,pageId,pageRing,parsePage,placeAt} from '../dashboard/atlas.mjs';

const fixture=JSON.parse(readFileSync(new URL('./fixtures/atlas/points.json',import.meta.url)));
assert.deepEqual(CUTS,fixture.grid.cuts);
for(const [name,[projection,origin,pages]] of Object.entries(fixture.grid.lobes)){
  assert.deepEqual([LOBES[name].origin,LOBES[name].pages],[origin,pages],name);
  for(const [,key,value] of projection.matchAll(/\+(\w+)=(\S+)/g))if(key!=='k')assert.equal(String(LOBES[name][key]),value,`${name} ${key}`);
}
let worst=0,back=0;
for(const point of fixture.points){
  const [lon,lat]=point.lonlat,found=locate(lon,lat),label=point.name;
  assert.equal(lobeOf(lon,lat),point.lobe,label);
  assert.deepEqual([found.id,found.root,found.tile.id],[point.page,point.root,point.tile],label);
  worst=Math.max(worst,Math.abs(found.x-point.x),Math.abs(found.z-point.z));
  const [lon2,lat2]=placeAt(found.x,found.z);
  back=Math.max(back,Math.abs(lat2-lat)*111320,Math.abs(((lon2-lon+540)%360)-180)*111320*Math.cos(lat*Math.PI/180));
}
assert.ok(worst<1e-3,`blocks within a millimetre of PROJ (worst ${worst} m)`);
assert.ok(back<1e-3,`round trip within a millimetre (worst ${back} m)`);
// Two metres across a page edge is two blocks, in every direction.
for(const [lon,lat] of [[-99.145,19.436],[-.1276,51.5072],[139.6917,35.6895],[151.2093,-33.8688]]){
  const {page}=locate(lon,lat);
  for(const [x,z,dx,dz] of [[0,.5,1,0],[1,.5,1,0],[.5,0,0,1],[.5,1,0,1]]){
    const at=[(page.x+x)*16384,(page.z+z)*16384],a=placeAt(at[0]-dx,at[1]-dz),b=placeAt(at[0]+dx,at[1]+dz);
    assert.notEqual(locate(...a).id,locate(...b).id);
    const p=blockAt(...a),q=blockAt(...b);
    assert.ok(Math.abs(Math.hypot(q[0]-p[0],q[1]-p[1])-2)<1e-3);
  }
}
assert.deepEqual(parsePage('ec2/x-1015/z-461'),{x:-1015,z:-461});
for(const bad of ['ec1/b0741/c0518','ec2/x-01/z4','ec2/x-0/z4','ec2/x1800/z0','ec2/x1/z2/3'])assert.equal(parsePage(bad),null,bad);
const mexico=locate(-99.145,19.436),b=pageBounds(mexico.page);
assert.equal(pageId(mexico.page),mexico.id);
assert.ok(b.west<-99.145&&b.east>-99.145&&b.south<19.436&&b.north>19.436&&pageRing(mexico.page).length===5);
assert.equal(locate(0,89.99).polar,true);
assert.equal(locate(-122.4194,37.7749).polar,false);
assert.throws(()=>locate(0,91));
assert.throws(()=>locate(Number.NaN,0));
console.log(`grid passed (${fixture.points.length} points; worst ${worst.toExponential(1)} m, round trip ${back.toExponential(1)} m)`);
