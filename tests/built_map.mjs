// The one layer of built tiles (dashboard/built-map.mjs): Chicago's tile list, pixel boxes without seams, painting order.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {readArea,boxOf,boxesIn,mercatorX,mercatorY,MIN_PX,TILE_PX} from '../dashboard/built-map.mjs';
import {locateInFrame} from '../dashboard/atlas-lookup.mjs';
import {pageRing} from '../dashboard/atlas.mjs';

const data=JSON.parse(readFileSync(new URL('../dashboard/chicago.json',import.meta.url))),area=await readArea(data);
assert.equal(area.rects.length,data.tiles);assert.equal(area.rects.filter(r=>r[4]==='built').length,data.detailed_tiles);
const loop=area.at(-87.6359,41.8786);
assert.deepEqual([loop.tx,loop.tz,loop.state],[...Object.values(locateInFrame(-87.6359,41.8786).tile).slice(0,2),'built']);
assert.equal(area.at(-87.2,42.2),null,'open lake');assert.equal(area.at(2.35,48.85),null,'Paris');

// Its box on the map is the tile the point is in, to a fraction of a metre.
const x=mercatorX(-87.6359),y=mercatorY(41.8786),hit=area.rects.filter(r=>x>=r[0]&&x<r[2]&&y>=r[1]&&y<r[3]);
assert.equal(hit.length,1);assert.equal(hit[0][4],'built');

// Neighbouring tiles meet: no pixel column between them at any zoom, whichever map tile they fall in.
const row=area.rects.slice(5000,5040).filter((r,i,all)=>i&&Math.abs(r[0]-all[i-1][2])<1e-9);
assert.ok(row.length>5);
for(let z=6;z<15;z++)for(const r of row){
  const left=area.rects[area.rects.indexOf(r)-1],tx=Math.floor(r[0]*2**z),ty=Math.floor(r[1]*2**z);
  const [a]=boxesIn([left],z,tx,ty,1),[b]=boxesIn([r],z,tx,ty,1);
  if(a&&b)assert.ok(b[0]<=a[2],`gap at zoom ${z}`);
}

// Pages: seen from far out, and the better state on top.
const page=(id,state)=>({properties:{state},geometry:{coordinates:[pageRing(id)]}});
const pages=[page({x:-1133,z:-605},'built'),page({x:-1132,z:-605},'basic'),page({x:-1133,z:-606},'building')].map(boxOf);
const far=boxesIn(pages,1,0,0);
assert.equal(far.length,3);assert.ok(far.every(b=>b[2]-b[0]===MIN_PX&&b[3]-b[1]===MIN_PX));
assert.deepEqual(far.map(b=>b[4]),['building','basic','built']);
assert.equal(boxesIn(pages,1,1,1).length,0);
const near=boxesIn(pages.slice(0,1),12,Math.floor(pages[0][0]*2**12),Math.floor(pages[0][1]*2**12));
assert.ok(near[0][2]-near[0][0]>TILE_PX);
// Close in, a page is its own turned outline, and two pages share the corners of their common edge.
const zoom=12,at=[Math.floor(pages[0][2]*2**zoom),Math.floor((pages[0][1]+pages[0][3])/2*2**zoom)];
const [west,east]=[pages[0],pages[1]].map(p=>boxesIn([p],zoom,...at)[0][5]);
assert.deepEqual([west[1],west[2]],[east[0],east[3]]);assert.notEqual(west[0][1],west[1][1]);
assert.equal(far[0][5],null);
console.log('Built map: Chicago tiles, seams, far view and painting order passed');
