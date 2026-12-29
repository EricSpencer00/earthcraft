// dashboard/kept-tiles.mjs: a built tile is kept until it is sent or discarded, within a byte cap.
import assert from 'node:assert/strict';
import {keptTiles} from '../dashboard/kept-tiles.mjs';

const memory=()=>{const map=new Map();return {map,put:async r=>void map.set(r.key,structuredClone(r)),get:async k=>map.get(k),delete:async k=>void map.delete(k),all:async()=>[...map.values()]};};
const tile=(id,bytes=10)=>({located:{id:'ec1/b0001/c0002',tile:{id}},name:id,files:{'region/r.0.0.mcp':new Uint8Array(bytes)}});
const page='ec1/b0001/c0002',store=memory();

const first=keptTiles({store,maxBytes:100});
assert.equal(await first.keep(tile('1_1',60)),true);
assert.equal(await first.keep(tile('2_2',30)),true,'building elsewhere drops nothing');
// Another visit: a new page over the same store.
const later=keptTiles({store,maxBytes:100});
assert.equal((await later.find(page,'1_1')).files['region/r.0.0.mcp'].length,60);
assert.equal((await later.find(page,'1_1')).stored,true);
assert.equal(await later.find(page,'9_9'),null);
// No room: nothing older is dropped, and the new tile stays in this tab, which is told so.
assert.equal(await later.keep(tile('3_3',30)),false);
assert.equal((await later.find(page,'3_3')).stored,false);
assert.deepEqual((await later.list()).map(t=>t.name).sort(),['1_1','2_2','3_3']);
assert.deepEqual([...store.map.keys()].sort(),[`${page}/1_1`,`${page}/2_2`]);
// Building the same tile again replaces its own copy and does not count it twice.
assert.equal(await later.keep(tile('1_1',65)),true);
// Only remove (after a send, or a discard) lets one go.
await later.remove(page,'1_1');
assert.equal(await later.find(page,'1_1'),null);assert.equal(store.map.has(`${page}/1_1`),false);assert.ok(await later.find(page,'2_2'));
// A browser with no such store still keeps the tile for the tab.
{
  const warn=console.warn;console.warn=()=>{};
  const none=async()=>{throw Error('no IndexedDB');},tab=keptTiles({store:{put:none,get:none,delete:none,all:none}});
  assert.equal(await tab.keep(tile('4_4')),false);assert.equal((await tab.find(page,'4_4')).name,'4_4');
  assert.equal(await tab.find(page,'5_5'),null);await tab.remove(page,'4_4');assert.deepEqual(await tab.list(),[]);
  console.warn=warn;
}
console.log('kept tiles passed');
