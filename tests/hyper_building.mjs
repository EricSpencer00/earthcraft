// Hyper building checks: geometry, roofs, materials, records and photo registration on synthetic input,
// then a full plan of the Chicago Water Tower on the committed 9-chunk fixture with a recorded Overpass answer.
//   node tests/hyper_building.mjs
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import * as H from '../dashboard/hyper-building.mjs';
import {overpassQuery,bbox} from '../dashboard/hyper-sources.mjs';
import {parseHeader,readNBT,readChunkPayload,decodeChunk,chunkIndex,SECTOR} from '../dashboard/anvil.mjs';
import {BlockWorld,BlockRegistry,prepareChunk,setBlockId,refreshTops,copyChunk} from '../dashboard/chunk-mesh.mjs';
import {frameInverse,frameForward} from '../dashboard/frame.mjs';
import {FRAME} from '../dashboard/atlas-lookup.mjs';

// Geometry.
const rect=[[0,0],[10,0],[10,6],[0,6],[0,0]];
assert.equal(H.cellsInRings([rect]).length,60);
assert.equal(H.cellsInRings([rect,[[2,2],[4,2],[4,4],[2,4]]]).length,56,'inner ring cuts a hole');
assert.ok(H.insideRings([rect],5,3)&&!H.insideRings([rect],11,3));
const rot=a=>([x,z])=>[x*Math.cos(a)-z*Math.sin(a),x*Math.sin(a)+z*Math.cos(a)];
const box=H.orientedBox(rect.slice(0,4).map(rot(.5)));
assert.ok(Math.abs(box.halfL-5)<1e-9&&Math.abs(box.halfW-3)<1e-9,'oriented box finds the rotated rectangle');
const es=H.edges([rect]);assert.equal(es.length,4);
assert.ok(es.every(e=>!H.insideRings([rect],e.ax+e.ux*e.len/2+e.nx,e.az+e.uz*e.len/2+e.nz)),'edge normals face out');
assert.equal(H.stitch([[[0,0],[1,0],[1,1]],[[1,1],[0,1],[0,0]]]).length,1,'open ways join into one ring');

// Roofs: a gable peaks on the ridge and meets the eave on the long sides; a hip also falls to the short ends.
const cells=H.cellsInRings([rect]),at=(p,x,z)=>p[cells.findIndex(c=>c[0]===x&&c[1]===z)];
const gable=H.roofProfile('gabled',cells,[rect],3);
assert.ok(at(gable,5,2)>2&&at(gable,5,0)<.6&&Math.abs(at(gable,0,2)-at(gable,5,2))<1e-9,'gable: ridge along the long side, gable ends full height');
const hip=H.roofProfile('hipped',cells,[rect],3);
assert.ok(at(hip,0,2)<.7&&at(hip,5,2)>2,'hip: falls to the short ends too');
const across=H.roofProfile('gabled',cells,[rect],3,{orientation:'across'});
assert.ok(at(across,5,0)>2&&at(across,0,2)<.6,'roof:orientation=across turns the ridge');
const skill=H.roofProfile('skillion',cells,[rect],2,{direction:180});
assert.ok(at(skill,5,0)>at(skill,5,5),'skillion falls toward roof:direction (south)');
for(const shape of H.ROOF_SHAPES){const p=H.roofProfile(shape,cells,[rect],4);assert.ok(p.every(v=>v>=0&&v<=4),shape);}

// Colour.
assert.deepEqual(H.parseColour('#84817b'),[132,129,123]);assert.deepEqual(H.parseColour('#fff'),[255,255,255]);assert.deepEqual(H.parseColour('Light Grey'),[196,196,192]);assert.equal(H.parseColour('plaid'),null);
assert.equal(H.nearestPair([150,97,83],H.WALLS.brick).a.name,'minecraft:bricks');
assert.match(H.nearestPair([82,162,132],H.ROOFS).a.name,/oxidized_cut_copper/);
const mix=H.nearestPair([138,110,92],H.WALLS.brick);assert.ok(mix.error<=H.nearestPair([138,110,92],[mix.a]).error,'dither is never worse than one block');

// Records.
const cook=H.cookFacts({pin:'1',year:'2026',char_type_resd:'2 Story',char_ext_wall:'Frame + Masonry',char_roof_cnst:'Shingle + Asphalt',char_porch:'Frame Enclosed',char_frpl:'1',char_attic_type:'Full',char_yrblt:'1912'});
assert.deepEqual([cook.levels,cook.wall,cook.roof,cook.porch,cook.fireplaces,cook.attic,cook.built],[2,'frame_masonry','shingle',true,1,true,1912]);
assert.equal(H.cookFacts({char_roof_cnst:'Tar + Gravel'}).roofShape,'flat');
assert.equal(H.plutoFacts({numfloors:'6.5',bbl:'1'}).levels,7);
const wd=H.wikidataFacts({claims:{P1101:[{mainsnak:{datavalue:{value:{amount:'+70'}}}}],P2048:[{mainsnak:{datavalue:{value:{amount:'+843',unit:'http://www.wikidata.org/entity/Q3710'}}}}]}});
assert.equal(wd.levels,70);assert.ok(Math.abs(wd.height-256.95)<.01,'feet become metres');
assert.match(overpassQuery(bbox(-87.62,41.9,50)),/way\["building"\]\(41\.89955\d*,-87\.62060\d*,41\.90044\d*,-87\.61939\d*\)/);

// Photos: equirectangular projection and heading registration against a synthetic skyline.
assert.deepEqual(H.equirect(90,0,90,360,180),[180,90],'heading is the centre column');
assert.deepEqual(H.equirect(0,45,90,360,180),[90,45]);
{
  const W=720,Hh=360,data=new Uint8ClampedArray(W*Hh*4),true_heading=37,reported=30;
  const model={elevation:new Float64Array(360),known:new Uint8Array(360).fill(1)};
  for(let b=0;b<360;b++)model.elevation[b]=10+20*Math.max(0,Math.sin(b*Math.PI/90));
  for(let u=0;u<W;u++){const bearing=((u/W-.5)*360+true_heading+360)%360,top=model.elevation[Math.floor(bearing)%360],edge=Math.round((90-top)/180*Hh);
    for(let v=0;v<Hh;v++){const i=(v*W+u)*4,sky=v<edge;data[i]=sky?120:90;data[i+1]=sky?170:80;data[i+2]=sky?230:70;data[i+3]=255;}}
  const reg=H.registerHeading(reported,H.observedSkyline({data,width:W,height:Hh}),model);
  assert.ok(reg&&Math.abs(reg.offset-(true_heading-reported))<=1,`registration recovers the heading offset (${reg?.offset})`);
}

// A synthetic street: ground at Y 64, a 10 × 6 m building measured 7 blocks tall (flat) on a road.
function synthetic(height=7){
  const solid=new Map(),k=(x,y,z)=>x+','+y+','+z;
  for(let x=-20;x<30;x++)for(let z=-20;z<30;z++){solid.set(k(x,64,z),z===9?'minecraft:gray_concrete':'minecraft:grass_block');}
  for(let x=0;x<10;x++)for(let z=0;z<6;z++)for(let y=65;y<65+height;y++)solid.set(k(x,y,z),'minecraft:stone_bricks');
  return {top(x,z){if(x<-20||x>=30||z<-20||z>=30)return null;for(let y=90;y>=64;y--)if(solid.has(k(x,y,z)))return y;return null;},name:(x,y,z)=>solid.get(k(x,y,z))||'minecraft:air',solid:(x,y,z)=>solid.has(k(x,y,z))};
}
const plan=(over={})=>H.planBuilding({rings:[rect],tags:{building:'apartments','building:levels':'2'},parts:[],entrances:[],shops:0,world:synthetic(),facts:{},seed:7,...over});
{
  const {edits,report}=plan();const names=[...edits.values()].map(e=>e[0]);
  assert.equal(report.ground,64);assert.equal(report.volumes[0].eave,7);assert.equal(report.volumes[0].storeys,2);assert.match(report.volumes[0].shape,/flat/);
  assert.ok(names.includes('minecraft:gray_stained_glass_pane'),'windows');
  assert.equal(edits.get('5,72,0')?.[0],report.walls&&edits.get('5,72,0')[0]);assert.ok(edits.has('5,72,0')&&!/air/.test(edits.get('5,72,0')[0]),'parapet above the eave');
  assert.ok(report.entrances.placed===1,'a door on the street side');
  const door=[...edits].find(([,v])=>v[0]==='minecraft:dark_oak_planks');assert.equal(door[0].split(',')[2],'5','the door faces the road at Z 9');
  const slabs=names.filter(n=>n==='minecraft:smooth_stone_slab').length;assert.ok(slabs>0,'an upper floor seen through the windows');
}
{
  const {edits,report}=plan({tags:{building:'house','roof:shape':'gabled','roof:colour':'#8a3324'}});
  assert.equal(report.volumes[0].shape,'gabled');assert.equal(report.roofColour.source,'OSM roof:colour');
  const stairs=[...edits.values()].filter(e=>/_stairs$/.test(e[0]));assert.ok(stairs.length>=10,'a pitched roof of stairs');
  assert.ok(stairs.every(e=>['north','south','east','west'].includes(e[1].facing)));
  assert.ok([...edits.keys()].some(k=>{const [x,,z]=k.split(',').map(Number);return z===-1||z===6;}),'eaves overhang the walls');
}
{
  const {edits,report}=plan({entrances:[{x:0,z:3.5,tags:{entrance:'main'}}],tags:{building:'retail'},shops:2});
  assert.equal(report.entrances.placed,1);assert.ok(edits.get('0,65,3')?.[0]==='minecraft:black_stained_glass','a mapped shop entrance on the west wall');
  assert.ok([...edits.values()].some(e=>e[0]==='minecraft:light_gray_stained_glass'),'storefront glass');
}
{
  const {edits,report}=plan({tags:{building:'house','roof:shape':'hipped'},facts:{source:'cook',levels:2,wall:'masonry',roof:'shingle',fireplaces:1,porch:true}});
  assert.ok(report.chimney&&report.porch,'assessor chimney and porch');assert.equal(report.walls.family,'brick');
  assert.ok([...edits.values()].some(e=>e[0]==='minecraft:oak_fence'));
}
{
  // The lidar slopes (a skillion fit would pass) and a tree hangs over one end; the record says tar and gravel, three storeys.
  const w=synthetic(9),base=w.name,extra=new Map();
  for(let x=0;x<10;x++)for(let z=0;z<6;z++){if(x>=5)extra.set(`${x},74,${z}`,'minecraft:stone_bricks');if(x>=7)extra.set(`${x},75,${z}`,'minecraft:stone_bricks');}
  for(let x=0;x<3;x++)for(let z=0;z<6;z++)for(let y=74;y<80;y++)extra.set(`${x},${y},${z}`,'minecraft:oak_leaves');
  const world={...w,name:(x,y,z)=>extra.get(`${x},${y},${z}`)||base(x,y,z),top(x,z){for(let y=90;y>=74;y--)if(extra.has(`${x},${y},${z}`))return y;return w.top(x,z);}};
  const {report}=plan({world,tags:{building:'yes'},facts:{source:'cook',levels:3,roofShape:'flat',roof:'tar_gravel'}});
  const v=report.volumes[0];assert.match(v.shape,/flat/,'the recorded flat roof beats a lidar fit');assert.equal(v.storeys,3);assert.ok(v.top<=11,`the canopy is not roof (top ${v.top})`);
}
assert.throws(()=>plan({rings:[[[0,0],[.2,0],[.2,.2]]]}),/covers no block/);

// The Chicago Water Tower on the committed fixture, with the Overpass answer recorded on 2026-12-29.
const region=new Uint8Array(await readFile(new URL('./fixtures/anvil/water-tower-r.0.0.region',import.meta.url)));
const header=parseHeader(region),registry=new BlockRegistry(),world=new BlockWorld(registry);
for(let cz=1;cz<=3;cz++)for(let cx=1;cx<=3;cx++){const i=chunkIndex(cx,cz),o=header.offsets[i]*SECTOR;world.set(prepareChunk(decodeChunk(readNBT(await readChunkPayload(region.subarray(o,o+header.sectors[i]*SECTOR))).value),registry));}
const reader={top:(x,z)=>world.top(x,z),name:(x,y,z)=>{const id=world.block(x,y,z);return id?registry.names[id].replace(/\[.*$/,''):'minecraft:air';},solid:(x,y,z)=>world.block(x,y,z)!==0};
const overpass=JSON.parse(await readFile(new URL('./fixtures/hyper/water-tower-overpass.json',import.meta.url),'utf8'));
const toBlock=frameForward(FRAME),[lon,lat]=frameInverse(FRAME)(32.5,33.5);
const osm=H.parseOverpass(overpass,toBlock,toBlock(lon,lat));
assert.equal(osm.tags.name,'Chicago Water Tower');assert.ok(osm.parts.length>=6,'the tower\'s mapped parts');
const tower=H.planBuilding({rings:osm.rings,tags:osm.tags,parts:osm.parts,entrances:osm.entrances,shops:osm.shops,world:reader,facts:{},seed:osm.id});
assert.ok(tower.report.volumes.some(v=>v.shape==='dome'),'the dome part');
assert.ok(tower.report.edits>500,`edits (${tower.report.edits})`);
const before=copyChunk(world.get(2,2));
let applied=0;for(const [k,[name,properties]] of tower.edits){const [x,y,z]=k.split(',').map(Number),c=world.get(x>>4,z>>4);if(!c)continue;setBlockId(c,x&15,y,z&15,registry.id({name,properties:properties||undefined}));applied++;}
for(const c of world.chunks.values())refreshTops(c);
assert.ok(applied>500);assert.ok(registry.unknown.size===0,`every block has a colour (${[...registry.unknown]})`);
assert.notDeepEqual(world.get(2,2).sections.get(4),before.sections.get(4));
assert.ok([...registry.names].some(n=>/oxidized_cut_copper|prismarine|weathered/.test(n)),'the dome takes its tagged copper colour');
console.log(`hyper building checks passed (Water Tower: ${tower.report.edits} edits, ${tower.report.volumes.length} volumes, walls ${tower.report.walls.block})`);
