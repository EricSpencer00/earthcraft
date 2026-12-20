import assert from 'node:assert/strict';
import {locate,locateAll} from '../dashboard/atlas.mjs';
import {atlasReader,lookupTile,describe,locateInFrame,shardRepo,v4Folder,V4_INDEX_SCHEMA,LEDGER,HUB,BASE_REPO} from '../dashboard/atlas-lookup.mjs';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';
import {buildable,needsPlan,fullBuildable} from '../dashboard/contribute-tile.mjs';

// A fake Hub: repos maps repo -> {path: content}; a path whose content is true is a file only.
function hub(repos,{log=[]}={}){
  return async(url,init={})=>{
    const u=new URL(url);log.push(`${init.method||'GET'} ${u.pathname}`);
    assert.equal(u.origin,HUB);
    assert.equal(init.credentials,'omit');
    let m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)$/);
    if(m)return {ok:m[1] in repos,status:m[1] in repos?200:401};
    m=u.pathname.match(/^\/api\/datasets\/([^/]+\/[^/]+)\/paths-info\/main$/);
    if(m){
      assert.equal(init.method,'POST');
      const asked=new URLSearchParams(init.body).getAll('paths'),files=repos[m[1]]||{};
      return {ok:true,status:200,json:async()=>asked.filter(p=>p in files).map(path=>({type:'file',path}))};
    }
    m=u.pathname.match(/^\/datasets\/([^/]+\/[^/]+)\/resolve\/main\/(.+)$/);
    if(m){
      const content=repos[m[1]]?.[m[2]];
      if(content===undefined)return {ok:false,status:404};
      return {ok:true,status:200,text:async()=>JSON.stringify(content)};
    }
    throw Error('unexpected '+url);
  };
}

const [lon,lat]=[-87.6553,41.9484];   // Wrigley Field
const at=locate(lon,lat),folder=`${at.root}/${at.tile.id}`;
assert.equal(shardRepo(1),BASE_REPO);
assert.equal(shardRepo(3),`${BASE_REPO}-shard-3`);

{
  // Published in shard 2: newest shard first, link to its region folder, centred on the block.
  const log=[];
  const reader=atlasReader({fetch:hub({[BASE_REPO]:{},[shardRepo(2)]:{[`${folder}/tile.json`]:{layers:VERSIONS}}},{log})});
  assert.deepEqual(await reader.repos(),[shardRepo(2),BASE_REPO]);
  const result=await lookupTile(lon,lat,reader);
  assert.equal(result.status,'published');
  assert.equal(result.repo,shardRepo(2));
  const href=new URL(result.href,'https://example.org/earthcraft/');
  assert.equal(href.pathname,'/earthcraft/blocks.html');
  assert.equal(href.searchParams.get('base'),`${HUB}/datasets/${shardRepo(2)}/resolve/main/${folder}/region/`);
  assert.equal(href.searchParams.get('layout'),'flat-auto');
  // Exactly the tile: its north-west block and 512 m side (32 x 32 chunks, the square the map outlines).
  assert.equal(href.searchParams.get('area'),`${at.tile.tx*512},${at.tile.tz*512},512`);
  assert.equal(href.searchParams.get('radius'),null);
  assert.match(describe(result,'Wrigley Field'),/is built/);
  // Shards are found once per reader.
  await lookupTile(lon,lat,reader);
  assert.equal(log.filter(line=>line.startsWith('GET /api/datasets/')).length,2);
}
{
  // The ledger is read from the newest shard that has it; the plan decides land or sea.
  const ledger=state=>({pages:{[at.id]:{state,reason:'ground too high'}}});
  const plan=ids=>({...VERSIONS,tiles:ids.map(id=>({id}))});
  const cases=[
    [{[BASE_REPO]:{}},'unplanned'],
    // Planned on a visitor's request (atlas_page.py prepare), before the runner reaches it.
    [{[BASE_REPO]:{},[shardRepo(2)]:{[`${at.root}/plan.json`]:plan([at.tile.id])}},'planned'],
    [{[BASE_REPO]:{[`${at.root}/plan.json`]:plan(['0_0'])}},'sea'],
    [{[BASE_REPO]:{[`${at.root}/skip.json`]:{state:'sea'}}},'sea'],
    [{[BASE_REPO]:{[`${at.root}/skip.json`]:{state:'deferred',reason:'ground too high'}}},'deferred'],
    [{[BASE_REPO]:{[LEDGER]:ledger('sea')}},'sea'],
    [{[BASE_REPO]:{[LEDGER]:ledger('deferred')}},'deferred'],
    [{[BASE_REPO]:{[LEDGER]:ledger('active'),[`${at.root}/plan.json`]:plan([at.tile.id])}},'queued'],
    [{[BASE_REPO]:{[LEDGER]:ledger('active')}},'queued'],
    [{[BASE_REPO]:{[LEDGER]:ledger('complete'),[`${at.root}/plan.json`]:plan([at.tile.id])}},'missing'],
    [{[BASE_REPO]:{[LEDGER]:ledger('complete'),[`${at.root}/plan.json`]:plan(['0_0'])}},'sea'],
    // An old 'sea' ledger in the base repo, a newer 'active' one in shard 2: the newer one counts.
    [{[BASE_REPO]:{[LEDGER]:ledger('sea')},[shardRepo(2)]:{[LEDGER]:ledger('active'),[`${at.root}/plan.json`]:plan([at.tile.id])}},'queued'],
  ];
  // Planned before the current trees and colour (Detroit, ec1/b0896/c0488): asked for again, never built from.
  const stale={...plan([at.tile.id]),canopy:null,colour:null};
  cases.push([{[BASE_REPO]:{[`${at.root}/plan.json`]:stale}},'unplanned']);
  cases.push([{[BASE_REPO]:{[LEDGER]:ledger('complete'),[`${at.root}/plan.json`]:stale}},'queued']);
  for(const [repos,status] of cases){
    const result=await lookupTile(lon,lat,atlasReader({fetch:hub(repos)}));
    if(repos[BASE_REPO]?.[`${at.root}/plan.json`]===stale)assert.ok(!buildable(result,null),'a stale plan is never built from');
    assert.equal(result.status,status,JSON.stringify(repos));
    assert.equal(result.href,undefined);
    assert.ok(describe(result,'Wrigley Field').startsWith('Wrigley Field'));
  }
}
{
  // Beyond 85 degrees: no request at all.
  const result=await lookupTile(0,88,atlasReader({fetch:()=>{throw Error('no requests');}}));
  assert.equal(result.status,'deferred');
}
{
  // A Hub error other than "no such repository" is an error, not an empty answer.
  const reader=atlasReader({fetch:async()=>({ok:false,status:503})});
  await assert.rejects(lookupTile(lon,lat,reader),/503/);
}
{
  // The Chicago metric frame: a published tiles/v2 tile answers first, with absolute block X/Z, and the
  // atlas is not read. Elmhurst is tile -52_-1 at block (-26182.7, -267.9); Chicago is tile 0_0.
  const elmhurst=[-87.9403418,41.8994745],chicago=[-87.62443,41.8972];
  const at=locateInFrame(...elmhurst);
  assert.equal(at.tile.id,'-52_-1');
  assert.ok(Math.abs(at.x+26182.702)<0.01&&Math.abs(at.z+267.896)<0.01,JSON.stringify(at));
  assert.equal(locateInFrame(...chicago).tile.id,'0_0');
  const log=[];
  const repos={[BASE_REPO]:{'tiles/v2/-52_-1/tile.json':{},'tiles/v2/0_0/tile.json':{}}};
  const found=await lookupTile(...elmhurst,atlasReader({fetch:hub(repos,{log})}));
  assert.equal(found.status,'published');
  assert.equal(found.repo,BASE_REPO);
  const href=new URL(found.href,'https://example.org/earthcraft/');
  assert.equal(href.searchParams.get('base'),`${HUB}/datasets/${BASE_REPO}/resolve/main/tiles/v2/-52_-1/region/`);
  assert.equal(href.searchParams.get('area'),'-26624,-512,512');
  assert.equal(href.searchParams.get('layout'),'flat-auto');
  assert.equal(describe(found,'Elmhurst'),'Elmhurst is built.');
  assert.ok(!log.some(line=>line.includes('/tiles/atlas/')),'the atlas is read only when no frame tile is published');
  // Chicago's frame tile is published here, so it answers too.
  assert.equal((await lookupTile(...chicago,atlasReader({fetch:hub(repos)}))).status,'published');
  // A frame tile that is not published falls through to the atlas, as before.
  const unpublished=await lookupTile(...chicago,atlasReader({fetch:hub({[BASE_REPO]:{}})}));
  assert.equal(unpublished.status,'unplanned');
  assert.equal(unpublished.located.id,locate(...chicago).id);
  // Far from the frame, or beyond 85 degrees, the frame is not consulted.
  assert.equal(locateInFrame(2.3522,48.8566),null);
  assert.equal(locateInFrame(-87.6,88),null);
}
{
  // A published shard list replaces probing the Hub; a missing or malformed one falls back to probing.
  const list=[shardRepo(3),shardRepo(2),BASE_REPO],calls=[];
  const site=answer=>async url=>{calls.push(url);return url==='https://site/shards.json'?answer:{ok:false,status:404};};
  assert.deepEqual(await atlasReader({fetch:site({ok:true,status:200,json:async()=>list}),shardList:'https://site/shards.json'}).repos(),list);
  assert.deepEqual(calls,['https://site/shards.json']);
  assert.deepEqual(await atlasReader({fetch:site({ok:true,status:200,json:async()=>['evil/repo']}),shardList:'https://site/shards.json'}).repos(),[BASE_REPO]);
}
console.log('atlas lookup passed');

{
  // Built before the current trees and colour: outdated, never shown as plain 'built'. Off the runner's ledger
  // a visitor rebuilds it, after a fresh plan when the page's plan is stale too.
  const plan={...VERSIONS,tiles:[{id:at.tile.id}]},tile={layers:{...VERSIONS,canopy:null,colour:null}};
  const repos=extra=>({[BASE_REPO]:{[`${folder}/tile.json`]:tile,...extra}});
  const fresh=await lookupTile(lon,lat,atlasReader({fetch:hub(repos({[`${at.root}/plan.json`]:plan}))}));
  assert.deepEqual([fresh.status,fresh.stale,fresh.replan,fresh.runner],['outdated',['canopy','colour'],false,false]);
  assert.ok(fresh.href&&buildable(fresh,null)&&!needsPlan(fresh));
  assert.equal(describe(fresh,'Ally Detroit Center'),'Ally Detroit Center is built without trees or ground colour.');
  const stalePlan=await lookupTile(lon,lat,atlasReader({fetch:hub(repos({[`${at.root}/plan.json`]:{...plan,canopy:null}}))}));
  assert.ok(stalePlan.replan&&needsPlan(stalePlan)&&buildable(stalePlan)&&!buildable(stalePlan,null));
  const runner=await lookupTile(lon,lat,atlasReader({fetch:hub(repos({[`${at.root}/plan.json`]:plan,[LEDGER]:{pages:{[at.id]:{state:'complete'}}}}))}));
  assert.ok(runner.runner&&!buildable(runner));assert.match(describe(runner,'X'),/rebuilt with them soon/);
}
{
  // Full quality is offered where LiDAR reaches (Chicago) for a tile not yet built from it; never in Lagos.
  const read=tile=>lookupTile(lon,lat,atlasReader({fetch:hub({[BASE_REPO]:{[`${folder}/tile.json`]:tile}})}));
  const lq=await read({layers:VERSIONS,quality:'LQ'}),full=await read({layers:VERSIONS,quality:'scan-points-and-roof'});
  assert.deepEqual([lq.full,lq.lidar,fullBuildable(lq),full.full,fullBuildable(full)],[false,true,true,true,false]);
  assert.equal(fullBuildable(lq,null),false);
  // An older full-quality tile is rebuilt at full quality, never by the LQ lane.
  const older=await read({layers:{...VERSIONS,canopy:null},quality:'scan-roof'});
  assert.deepEqual([older.status,buildable(older,null),buildable(older),fullBuildable(older)],['outdated',false,false,true]);
  const lagos=locate(3.3947,6.4541);
  const far=await lookupTile(3.3947,6.4541,atlasReader({fetch:hub({[BASE_REPO]:{[`${lagos.root}/${lagos.tile.id}/tile.json`]:{layers:VERSIONS,quality:'LQ'}}})}));
  assert.deepEqual([far.status,far.lidar,fullBuildable(far)],['published',false,false]);
}
{
  // Ally Detroit Center sits 25 m inside page c0487, in the halo of c0488: the tile published on c0488 answers.
  const [lon2,lat2]=[-83.0466,42.3297],pages=locateAll(lon2,lat2),[own,east]=pages;
  assert.deepEqual(pages.map(p=>`${p.id} ${p.tile.id}`),['ec1/b0896/c0487 33_12','ec1/b0896/c0488 1_12']);
  const result=await lookupTile(lon2,lat2,atlasReader({fetch:hub({[BASE_REPO]:{[`${east.root}/${east.tile.id}/tile.json`]:{layers:VERSIONS},
    [`${own.root}/plan.json`]:{...VERSIONS,tiles:[{id:own.tile.id}]}}})}));
  assert.deepEqual([result.status,result.located.id],['published',east.id]);
  assert.match(result.href,/c0488%2F1_12%2Fregion/);
  assert.equal(locateAll(-83.1,42.3).length,1);
}
console.log('Outdated tiles and stale plans passed');
{
  // v4 first (issue #157): a tile listed by its page's v4 index.json is read from that batch zip; with no
  // index, an index that does not list it, a bad index or a failing Hub, the v3 folder answers as before.
  const v4=v4Folder(folder),index=`${v4.root}/index.json`;
  assert.deepEqual(v4,{root:at.root.replace('/atlas/v3/','/atlas/v4/'),tile:at.tile.id});
  assert.equal(v4Folder('tiles/v2/3_7'),null);
  assert.equal(v4Folder(`${folder}/region`),null);
  const v3={[`${folder}/tile.json`]:{layers:VERSIONS}};
  const listed=tiles=>({schema:V4_INDEX_SCHEMA,parts:[{name:'part-00003.zip',tiles}]});
  const source=async repos=>atlasReader({fetch:hub(repos)}).tileSource(folder);
  const part=await source({[BASE_REPO]:v3,[shardRepo(2)]:{[index]:listed(['0_0',at.tile.id])}});
  assert.deepEqual(part,{layout:'v4',repo:shardRepo(2),path:`${v4.root}/part-00003.zip`,tile:at.tile.id,
    url:`${HUB}/datasets/${shardRepo(2)}/resolve/main/${v4.root}/part-00003.zip`});
  const fallback={layout:'v3',repo:BASE_REPO,folder};
  assert.deepEqual(await source({[BASE_REPO]:v3}),fallback);
  assert.deepEqual(await source({[BASE_REPO]:{...v3,[index]:listed(['0_0'])}}),fallback);
  assert.deepEqual(await source({[BASE_REPO]:{...v3,[index]:{schema:'other',parts:[{name:'part-00003.zip',tiles:[at.tile.id]}]}}}),fallback);
  assert.deepEqual(await source({[BASE_REPO]:{...v3,[index]:{schema:V4_INDEX_SCHEMA,parts:[{name:'../x.zip',tiles:[at.tile.id]}]}}}),fallback);
  assert.equal(await source({[BASE_REPO]:{}}),null);
  // The Hub failing on the index read is not a failure of the lookup.
  const fetcher=hub({[BASE_REPO]:v3});
  const flaky=atlasReader({fetch:async(url,init)=>url.endsWith('/index.json')?{ok:false,status:500}:fetcher(url,init)});
  assert.deepEqual(await flaky.tileSource(folder),fallback);
  // lookupTile itself still reads v3 (the viewer reads v3 region folders), so its answer is unchanged.
  const result=await lookupTile(lon,lat,atlasReader({fetch:hub({[BASE_REPO]:{...v3,[index]:listed([at.tile.id])}})}));
  assert.deepEqual([result.status,result.repo],['published',BASE_REPO]);
}
console.log('v4-first tile source with v3 fallback passed');
