import assert from 'node:assert/strict';
import {pagesGeoJSON,tour,ago,loadProgress,mergeLedgers} from '../dashboard/atlas-progress.mjs';
import {pageRing} from '../dashboard/atlas.mjs';
import {LEDGER,HUB,BASE_REPO,shardRepo} from '../dashboard/atlas-lookup.mjs';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';

const ledger={pages:{
  'ec2/x324/z-654':{state:'complete',tiles:1064,updated_utc:'2026-12-09T17:40:00Z',...VERSIONS},
  // Built before the current trees and colour, as 330 of 333 pages were on Dec 19: basic, not plain built.

  'ec2/x325/z-655':{state:'complete',tiles:900,updated_utc:'2026-12-11T18:45:00Z'},
  'ec2/x355/z-380':{state:'active',tiles:700,stages:{complete:10,pending:1390}},
  'ec2/x1/z1201':{state:'deferred',reason:'polar'},
  'ec2/x1343/z333':{state:'sea'},
  'ec1/b0881/c1541':{state:'complete',tiles:5},   // a page of the archive's per-page frames
  'not-a-page':{state:'complete',tiles:5}}};

const pages=pagesGeoJSON(ledger);
assert.deepEqual(pages.features.map(f=>[f.properties.id,f.properties.state]).sort(),
  [['ec2/x324/z-654','built'],['ec2/x325/z-655','basic'],['ec2/x355/z-380','building']]);
const ring=pages.features.find(f=>f.properties.id==='ec2/x324/z-654').geometry.coordinates[0];
assert.deepEqual(ring,pageRing({x:324,z:-654}));
// The tour: newest first, pages still being built last.
assert.deepEqual(tour(pages).map(p=>p.id),['ec2/x325/z-655','ec2/x324/z-654','ec2/x355/z-380']);
// The page of the newest publication flies first, even when an older page is newer in the ledger; a page being built stays last.
assert.deepEqual(tour(pages,'ec2/x324/z-654').map(p=>p.id),['ec2/x324/z-654','ec2/x325/z-655','ec2/x355/z-380']);
assert.deepEqual(tour(pages,'ec2/x355/z-380').map(p=>p.id),['ec2/x325/z-655','ec2/x324/z-654','ec2/x355/z-380']);
const now=Date.parse('2026-12-11T19:00:00Z');
assert.deepEqual([15,300,5000].map(m=>ago(now-m*60000,now)),['15 min ago','5 h ago','3 days ago']);

// Reads the newest shard's ledger.
const reader={json:async path=>{if(path!==LEDGER)return null;return {repo:shardRepo(2),data:ledger};}};
const loaded=await loadProgress(reader);
assert.equal(loaded.pages.features.length,3);
{
  // Breadth jobs' pages join the runner's: the runner wins unless its entry is out of date and breadth's is current.
  const current={state:'complete',tiles:9,...VERSIONS},old={state:'complete',tiles:9};
  const runner={pages:{'ec2/x101/z1201':current,'ec2/x101/z1202':old,'ec2/x101/z1203':{state:'active'},'ec2/x101/z1204':old}};
  const breadth={pages:{'ec2/x101/z1201':{...current,tiles:1},'ec2/x101/z1202':current,'ec2/x101/z1203':current,
    'ec2/x101/z1204':{state:'partial',...VERSIONS},'ec2/x101/z1205':{state:'partial',...VERSIONS}}};
  const pages=mergeLedgers(runner,breadth).pages;
  assert.deepEqual(Object.keys(pages).sort().map(id=>pages[id].state+(pages[id]===breadth.pages[id]?'*':'')),
    ['complete','complete*','active','complete','partial*']);
  const loaded=await loadProgress({json:async path=>path.endsWith('breadth-ledger.json')?{data:breadth}:{data:runner}});
  assert.equal(loaded.pages.features.find(f=>f.properties.id==='ec2/x101/z1205').properties.state,'building');
}
const empty=await loadProgress({json:async()=>null});
assert.deepEqual(empty.pages.features,[]);
assert.ok(HUB&&BASE_REPO);
console.log('Atlas progress summary, page outlines and tour passed');
