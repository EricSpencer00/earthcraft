import assert from 'node:assert/strict';
import {locate} from '../dashboard/atlas.mjs';
import {atlasReader,lookupTile,describe,locateInFrame,shardRepo,LEDGER,HUB,BASE_REPO} from '../dashboard/atlas-lookup.mjs';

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
  const reader=atlasReader({fetch:hub({[BASE_REPO]:{},[shardRepo(2)]:{[`${folder}/tile.json`]:{}}},{log})});
  assert.deepEqual(await reader.repos(),[shardRepo(2),BASE_REPO]);
  const result=await lookupTile(lon,lat,reader);
  assert.equal(result.status,'published');
  assert.equal(result.repo,shardRepo(2));
  const href=new URL(result.href,'https://example.org/earthcraft/');
  assert.equal(href.pathname,'/earthcraft/blocks.html');
  assert.equal(href.searchParams.get('base'),`${HUB}/datasets/${shardRepo(2)}/resolve/main/${folder}/region/`);
  assert.equal(href.searchParams.get('layout'),'flat-auto');
  // The whole tile: its middle block, radius 16 (32 x 32 chunks).
  assert.equal(href.searchParams.get('block'),`${at.tile.tx*512+256},${at.tile.tz*512+256}`);
  assert.equal(href.searchParams.get('radius'),'16');
  assert.match(describe(result,'Wrigley Field'),/is built/);
  // Shards are found once per reader.
  await lookupTile(lon,lat,reader);
  assert.equal(log.filter(line=>line.startsWith('GET /api/datasets/')).length,2);
}
{
  // The ledger is read from the newest shard that has it; the plan decides land or sea.
  const ledger=state=>({pages:{[at.id]:{state,reason:'ground too high'}}});
  const plan=ids=>({tiles:ids.map(id=>({id}))});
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
  for(const [repos,status] of cases){
    const result=await lookupTile(lon,lat,atlasReader({fetch:hub(repos)}));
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
  assert.equal(href.searchParams.get('block'),'-26368,-256');
  assert.equal(href.searchParams.get('layout'),'flat-auto');
  assert.match(describe(found,'Elmhurst'),/^Elmhurst is built: tile -52_-1 of the Chicago metric world\./);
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
