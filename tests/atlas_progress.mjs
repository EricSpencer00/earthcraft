import assert from 'node:assert/strict';
import {address,pagesGeoJSON,tour,ago,loadProgress,mergeLedgers} from '../dashboard/atlas-progress.mjs';
import {pageBounds} from '../dashboard/atlas.mjs';
import {LEDGER,HUB,BASE_REPO,shardRepo} from '../dashboard/atlas-lookup.mjs';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';

const ledger={pages:{
  'ec1/b0881/c1541':{state:'complete',tiles:1064,updated_utc:'2026-12-09T17:40:00Z',...VERSIONS},
  // Built before the current trees and colour, as 330 of 333 pages were on Dec 19: basic, not plain built.

  'ec1/b0881/c1542':{state:'complete',tiles:900,updated_utc:'2026-12-11T18:45:00Z'},
  'ec1/b0620/c1927':{state:'active',tiles:700,stages:{complete:10,pending:1390}},
  'ec1/b0001/c0001':{state:'deferred',reason:'polar'},
  'ec1/b0500/c0100':{state:'sea'},
  'not-a-page':{state:'complete',tiles:5}}};

assert.deepEqual(address('ec1/b0881/c1541'),{band:881,column:1541});
assert.equal(address('ec1/b881/c1541'),null);

const pages=pagesGeoJSON(ledger);
assert.deepEqual(pages.features.map(f=>[f.properties.id,f.properties.state]).sort(),
  [['ec1/b0620/c1927','building'],['ec1/b0881/c1541','built'],['ec1/b0881/c1542','basic']]);
const b=pageBounds({band:881,column:1541}),ring=pages.features.find(f=>f.properties.id==='ec1/b0881/c1541').geometry.coordinates[0];
assert.deepEqual(ring[0],[b.west,b.south]);
assert.deepEqual(ring.at(-1),ring[0]);
// The tour: newest first, pages still being built last.
assert.deepEqual(tour(pages).map(p=>p.id),['ec1/b0881/c1542','ec1/b0881/c1541','ec1/b0620/c1927']);
// The page of the newest publication flies first, even when an older page is newer in the ledger; a page being built stays last.
assert.deepEqual(tour(pages,'ec1/b0881/c1541').map(p=>p.id),['ec1/b0881/c1541','ec1/b0881/c1542','ec1/b0620/c1927']);
assert.deepEqual(tour(pages,'ec1/b0620/c1927').map(p=>p.id),['ec1/b0881/c1542','ec1/b0881/c1541','ec1/b0620/c1927']);
const now=Date.parse('2026-12-11T19:00:00Z');
assert.deepEqual([15,300,5000].map(m=>ago(now-m*60000,now)),['15 min ago','5 h ago','3 days ago']);

// Reads the newest shard's ledger.
const reader={json:async path=>{if(path!==LEDGER)return null;return {repo:shardRepo(2),data:ledger};}};
const loaded=await loadProgress(reader);
assert.equal(loaded.pages.features.length,3);
{
  // Breadth jobs' pages join the runner's: the runner wins unless its entry is out of date and breadth's is current.
  const current={state:'complete',tiles:9,...VERSIONS},old={state:'complete',tiles:9};
  const runner={pages:{'ec1/b0100/c0001':current,'ec1/b0100/c0002':old,'ec1/b0100/c0003':{state:'active'},'ec1/b0100/c0004':old}};
  const breadth={pages:{'ec1/b0100/c0001':{...current,tiles:1},'ec1/b0100/c0002':current,'ec1/b0100/c0003':current,
    'ec1/b0100/c0004':{state:'partial',...VERSIONS},'ec1/b0100/c0005':{state:'partial',...VERSIONS}}};
  const pages=mergeLedgers(runner,breadth).pages;
  assert.deepEqual(Object.keys(pages).sort().map(id=>pages[id].state+(pages[id]===breadth.pages[id]?'*':'')),
    ['complete','complete*','active','complete','partial*']);
  const loaded=await loadProgress({json:async path=>path.endsWith('breadth-ledger.json')?{data:breadth}:{data:runner}});
  assert.equal(loaded.pages.features.find(f=>f.properties.id==='ec1/b0100/c0005').properties.state,'building');
}
const empty=await loadProgress({json:async()=>null});
assert.deepEqual(empty.pages.features,[]);
assert.ok(HUB&&BASE_REPO);
console.log('Atlas progress summary, page outlines and tour passed');
