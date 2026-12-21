import assert from 'node:assert/strict';
import {publications,pace,activePage,tileSource,withArchive,ageLabel,publishedTileCount,tileFolders,atlasTiles,feedUrl} from '../dashboard/pipeline.mjs';
import {RegionClient} from '../dashboard/anvil.mjs';
import {parseViewerParams,partFetch,autoFloor,MIN_Y,areaWindow,windowChunks,windowCenter,spiral} from '../dashboard/chunk-viewer.mjs';

const revision='a'.repeat(40),date='2026-10-18T12:00:00Z';
const batches=publications([
  {id:'b'.repeat(40),date:'2026-10-18T11:00:00Z',title:'Generate tiles/v2: 1 tile(s) 1_2: batch 1 (8 files) [hf_store]'},
  {id:revision,date,title:'Generate tiles/v2: 2 tile(s) -136_68, -130_68: batch 1 (16 files) [hf_store]'},
  {id:'c'.repeat(40),date,title:'Update status'},
  {id:revision,date,title:'Generate tiles/v2: 1 tile(s) ../../private: batch 1'},
]);
assert.equal(batches.length,2);assert.equal(batches[0].revision,revision);assert.deepEqual(batches[0].tiles,['-136_68','-130_68']);
assert.deepEqual(publications([{id:revision,date,title:'Generate tiles/v2: 7 tile(s) 27_30, 1_12 ...: batch 1 (35 files, 3.7 MiB) [hf_store]'}]).map(b=>[b.count,b.tiles]),[[7,['27_30','1_12']]]);
assert.deepEqual(publications({commits:[]}),[]);assert.throws(()=>publications({oops:[]}),/unavailable/);
const now=Date.parse(date);
assert.deepEqual(pace(batches,now),{state:'recent',label:'Publishing',hour:3,complete:false});
assert.equal(pace(batches,now+3*3600000).state,'stale');
assert.equal(pace(batches,now+3*3600000).hour,0);
assert.equal(pace([],now).state,'unknown');
assert.equal(pace(batches,now+3700000).complete,true);
assert.deepEqual(activePage({pages:{'ec1/b0881/c1540':{state:'active',stages:{complete:2100,pending:78}},'ec1/b0881/c1541':{state:'complete'}}}),{id:'ec1/b0881/c1540',share:96});
assert.equal(activePage({pages:{'ec1/b0881/c1541':{state:'complete'}}}),null);
assert.equal(ageLabel(now,now+120000),'2 min ago');
const manifest={schema:'earthcraft.generated-tile.v2',tile:'-136_68',region:{x:-136,z:68},files:[{role:'region',path:'tiles/v2/-136_68/region/r.-136.68.mca',bytes:4202496,sha256:'f'.repeat(64)}]};
const source=tileSource(manifest,batches[0]);assert.deepEqual([source.x,source.z],[-69376,35072]);
assert.ok(source.base.includes(revision));assert.ok(source.href.includes('layout=flat'));
assert.throws(()=>tileSource({...manifest,region:{x:1,z:2}},batches[0]),/match/);
assert.throws(()=>tileSource({...manifest,files:[{...manifest.files[0],path:'../../private'}]},batches[0]),/unavailable/);
const flat=new RegionClient({base:source.base,layout:'flat'}),bucketed=new RegionClient({base:source.base});
assert.ok(flat.url(-136,68).endsWith('/region/r.-136.68.mca'));
assert.ok(bucketed.url(-136,68).endsWith('/region/-9/r.-136.68.mca'));
assert.throws(()=>new RegionClient({base:source.base,layout:'other'}),/layout/);
const q=parseViewerParams(new URL(source.href,'http://localhost').search);
assert.equal(q.layout,'flat');assert.deepEqual(q.center,[-136*32+16,68*32+16]);
assert.throws(()=>parseViewerParams('?layout=unknown'),/layout/);
const packedSource=tileSource({...manifest,files:[{...manifest.files[0],path:'tiles/v2/-136_68/region/r.-136.68.mcp',bytes:501564}]},batches[0]);
assert.equal(parseViewerParams(new URL(packedSource.href,'http://localhost').search).layout,'flat-packed');
assert.equal(packedSource.layout,'flat-packed');  // the in-page preview reads the same packed file
assert.equal(source.layout,'flat');
// The "Open tile" link points at the v4 part when the tile has one, and at the v3 folder otherwise (issue #157).
const partUrl='https://huggingface.co/datasets/EricSpencer00/earthcraft-shard-3/resolve/main/tiles/atlas/v4/ec1/b0865/c0310/part-00000.zip';
const viaPart=withArchive(packedSource,{layout:'v4',url:partUrl});
const pq=parseViewerParams(new URL(viaPart.href,'http://localhost').search);
assert.deepEqual(pq.archive,{url:partUrl,tile:'-136_68'});assert.equal(pq.layout,'flat-packed');assert.equal(pq.base,packedSource.base);
assert.equal(withArchive(packedSource,null),packedSource);
assert.equal(withArchive(source,{layout:'v4',url:partUrl}),source);  // only packed regions are in parts
assert.equal(parseViewerParams(new URL(packedSource.href,'http://localhost').search).archive,null);
assert.throws(()=>parseViewerParams('?part=http://example.org/a.zip&tile=1_2'),/https/);
assert.throws(()=>parseViewerParams(`?part=${encodeURIComponent(partUrl)}&tile=../x`),/tile must be/);
// The viewer reads the tile's region from the part; when the part cannot be read it falls back to the v3 folder.
assert.equal(partFetch(null),undefined);
{
  const seen=[];
  const fetcher=async(target)=>{seen.push(String(target));return new Response('v3 bytes',{status:200});};
  const region=`${packedSource.base}r.-136.68.mcp`;
  const read=partFetch({url:partUrl,tile:'-136_68'},fetcher);
  assert.equal(await (await read(region,{headers:{Range:'bytes=0-2'}})).text(),'v3 bytes');
  assert.equal(await (await read(`${packedSource.base}r.-135.68.mcp`,{})).text(),'v3 bytes');
  assert.ok(seen.includes(region) && seen.includes(partUrl));
}
// A neighbour that the page index lists is read from its own part; an unlisted one, a region outside the
// viewer's folder and a read the part cannot answer all go to the v3 folder (issue #157).
{
  const seen=[],indexUrl=new URL('index.json',partUrl).href,neighbourPart=new URL('part-00001.zip',partUrl).href;
  const sha='0'.repeat(64),index={schema:'earthcraft-atlas-v4-index-1',page:'ec1/b0865/c0310',tiles:2,bytes:2,parts:[
    {name:'part-00000.zip',tiles:['-136_68'],members:1,bytes:1,sha256:sha},{name:'part-00001.zip',tiles:['-135_68'],members:1,bytes:1,sha256:sha}]};
  const fetcher=async target=>{seen.push(String(target));return String(target)===indexUrl?new Response(JSON.stringify(index),{status:200}):new Response('v3 bytes',{status:200});};
  const read=partFetch({url:partUrl,tile:'-136_68'},fetcher,packedSource.base);
  assert.equal(await (await read(`${packedSource.base}r.-135.68.mcp`,{})).text(),'v3 bytes');
  assert.ok(seen.includes(indexUrl) && seen.includes(neighbourPart));
  seen.length=0;
  assert.equal(await (await read(`${packedSource.base}r.-130.68.mcp`,{})).text(),'v3 bytes');
  assert.ok(!seen.some(u=>u.includes('/part-')));  // the index is read once per viewer, so it is not fetched again
  seen.length=0;
  assert.equal(await (await read('https://example.org/other/region/r.-135.68.mcp',{})).text(),'v3 bytes');
  assert.ok(!seen.some(u=>u.includes('/part-')));
}
assert.ok(new RegionClient({base:packedSource.base,layout:'flat-packed'}).url(-136,68).endsWith('/region/r.-136.68.mcp'));
assert.throws(()=>tileSource({...manifest,files:[{...manifest.files[0],path:'tiles/v2/-136_68/region/r.-136.68.mcz'}]},batches[0]),/unavailable/);
const countPrefix=`https://huggingface.co/api/datasets/EricSpencer00/earthcraft/tree/${revision}/tiles/v2`;
let pages=0;
const actual=await publishedTileCount(revision,async()=>++pages===1?{data:[{type:'directory',path:'tiles/v2/1_2'},{type:'file',path:'tiles/v2/not-a-tile'}],link:`<${countPrefix.replace('/tiles/v2','/tiles%2Fv2')}?cursor=next>; rel="next"`}:{data:[{type:'directory',path:'tiles/v2/-3_4'},{type:'directory',path:'tiles/v2/1_2'}],link:''});
assert.deepEqual(actual,{count:2,complete:true});assert.equal(pages,2);
const bounded=await publishedTileCount(revision,async()=>({data:[{type:'directory',path:'tiles/v2/1_2'}],link:`<${countPrefix}?cursor=next>; rel="next"`}));
assert.deepEqual(bounded,{count:1,complete:false});
await assert.rejects(publishedTileCount(revision,async()=>({data:[],link:'<https://example.com/>; rel="next"'})),/continuation/);
// Atlas tiles live in page folders on the newest shard.
const ledger={pages:{'ec1/b0886/c1074':{state:'complete',tiles:1089,updated_utc:'2026-12-14T16:40:00+00:00'},'ec1/b0886/c1078':{state:'active',tiles:1089,updated_utc:'2026-12-14T17:00:00+00:00'},
  'ec1/b0001/c0001':{state:'complete',tiles:5,updated_utc:'2026-12-10T00:00:00+00:00'},'ec1/b0002/c0002':{state:'deferred'},'../x':{state:'active'}}};
assert.deepEqual(tileFolders('27_30',ledger,2),['tiles/v2/27_30','tiles/atlas/v3/ec1/b0886/c1078/27_30','tiles/atlas/v3/ec1/b0886/c1074/27_30']);
assert.deepEqual(tileFolders('27_30',null),['tiles/v2/27_30']);assert.throws(()=>tileFolders('../x',ledger),/Invalid/);
assert.deepEqual(atlasTiles(ledger),{pages:2,tiles:1094});
assert.equal(feedUrl('EricSpencer00/earthcraft-shard-2'),'https://huggingface.co/api/datasets/EricSpencer00/earthcraft-shard-2/commits/main?limit=100');
const atlasBatch=publications([{id:revision,date,title:'Generate tiles/v2: 1 tile(s) 27_30: batch 1 (5 files) [hf_store]'}])[0];
const folder='tiles/atlas/v3/ec1/b0886/c1078/27_30',atlasManifest={schema:'earthcraft.generated-tile.v2',tile:'27_30',region:{x:27,z:30},files:[{role:'region',path:`${folder}/region/r.27.30.mcp`,bytes:492464,sha256:'f'.repeat(64)}]};
const atlasSource=tileSource(atlasManifest,atlasBatch,'27_30',{repo:'EricSpencer00/earthcraft-shard-2',folder});
assert.equal(atlasSource.base,`https://huggingface.co/datasets/EricSpencer00/earthcraft-shard-2/resolve/${revision}/${folder}/region/`);assert.equal(atlasSource.layout,'flat-packed');
assert.throws(()=>tileSource(atlasManifest,atlasBatch,'27_30',{folder:'tiles/atlas/v3/../27_30'}),/Invalid/);
assert.throws(()=>tileSource(atlasManifest,atlasBatch,'27_30'),/unavailable/);
console.log('Pipeline: publication ordering, invalid data, stale telemetry, pinned tile paths and flat region layout passed');

// High-ground atlas pages sit far below Y -64 (sea level at -2048): the floor follows the ground.
const world=tops=>({chunks:new Map([['0,0',{tops:Int16Array.from(tops)}]])});
assert.equal(autoFloor(world(Array(256).fill(-313))),-317);
assert.equal(autoFloor(world(Array(256).fill(70))),66);
assert.equal(autoFloor(world(Array(256).fill(-32768))),-64);
assert.equal(parseViewerParams('?floor=-400').floor,-400);
// A map cell (256 m) is exactly 16 x 16 chunks, a tile 32 x 32: never the 17 x 17 a centre and radius give.
{
  const cell=parseViewerParams('?area=-65280,-1536,256&base=/r/&layout=flat-auto');
  assert.deepEqual(cell.area,{x:-4080,z:-96,n:16});assert.deepEqual(cell.center,[-4072,-88]);
  const chunks=windowChunks(cell.area);assert.equal(chunks.length,256);
  assert.deepEqual([Math.min(...chunks.map(c=>c[0])),Math.max(...chunks.map(c=>c[0]))],[-4080,-4065]);
  assert.deepEqual([Math.min(...chunks.map(c=>c[1])),Math.max(...chunks.map(c=>c[1]))],[-96,-81]);
  assert.deepEqual(areaWindow([12288,3584,512]),{x:768,z:224,n:32});
  assert.deepEqual(windowCenter(areaWindow([0,0,16])),[0,0]);
  assert.equal(spiral([2,2],1).length,9);
  assert.throws(()=>parseViewerParams('?area=1,2'),/area must be/);
  assert.throws(()=>parseViewerParams('?area=0,0,1024'),/at most/);
}
assert.equal(parseViewerParams('?floor=-9999').floor,MIN_Y);

// Earth commits name their page root, so the tile folder needs no ledger guess.
const earth=publications([{id:revision,date,title:'Generate tiles/atlas/v3/ec1/b0885/c0544: 3 tile(s) 1_2, 3_4, 5_6: batch 1 (15 files) [hf_store]'}])[0];
assert.equal(earth.root,'tiles/atlas/v3/ec1/b0885/c0544');assert.equal(earth.count,3);
assert.deepEqual(tileFolders('1_2',null,6,earth.root),['tiles/atlas/v3/ec1/b0885/c0544/1_2']);
assert.deepEqual(publications([{id:revision,date,title:'Generate tiles/atlas/v3/ec1/../x: 1 tile(s) 1_2'}]),[]);
