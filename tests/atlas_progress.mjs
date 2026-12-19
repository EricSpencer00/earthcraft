import assert from 'node:assert/strict';
import {address,summarize,pagesGeoJSON,extent,sentence,loadProgress,mergeLedgers} from '../dashboard/atlas-progress.mjs';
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

const summary=summarize(ledger);
assert.equal(summary.built,2);
assert.equal(summary.building,1);
assert.equal(summary.skipped,2);
assert.equal(summary.tiles,1964);   // built pages only
assert.equal(summary.current,1);
assert.equal(summary.latest.id,'ec1/b0881/c1542');

const pages=pagesGeoJSON(ledger);
assert.deepEqual(pages.features.map(f=>[f.properties.id,f.properties.state]).sort(),
  [['ec1/b0620/c1927','building'],['ec1/b0881/c1541','built'],['ec1/b0881/c1542','basic']]);
const b=pageBounds({band:881,column:1541}),ring=pages.features.find(f=>f.properties.id==='ec1/b0881/c1541').geometry.coordinates[0];
assert.deepEqual(ring[0],[b.west,b.south]);
assert.deepEqual(ring.at(-1),ring[0]);
const [[w,s],[e,n]]=extent(pages);
assert.ok(w<e&&s<n);
assert.equal(extent({features:[]}),null);

const now=Date.parse('2026-12-11T19:00:00Z');
assert.equal(sentence(summary,now),'Whole Earth: 2 pages built (1,964 tiles), 1 with trees and colour, 1 page in progress. Last page finished 15 min ago.');
assert.equal(sentence(summarize({pages:{}}),now),'Whole Earth: no atlas pages finished yet.');
assert.match(sentence({...summary,latest:{id:'x',at:now-5*3600e3}},now),/5 h ago\.$/);

// Reads the newest shard's ledger.
const reader={json:async path=>{if(path!==LEDGER)return null;return {repo:shardRepo(2),data:ledger};}};
const loaded=await loadProgress(reader);
assert.equal(loaded.summary.built,2);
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
assert.equal(empty.summary.built,0);
assert.ok(HUB&&BASE_REPO);
console.log('Atlas progress summary, page outlines and panel line passed');
