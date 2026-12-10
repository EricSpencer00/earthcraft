// Builds a published atlas tile in Chromium with the site's tile worker (Pyodide) and checks that
// its chunks match the tile the runner published. Uses the live dataset, Terrarium and the Pyodide
// CDN, so it runs in the browser-build workflow, not with the offline checks.
//   node tests/tile_worker_browser.mjs SITE PAGE TILE EXPECTED_CHUNKS_SHA256
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {chromium} from '@playwright/test';
import {createRangeServer} from './range_server.mjs';

const [siteArg,page,tile,expected]=process.argv.slice(2);
const site=resolve(siteArg);
// The worker loads Pyodide from its CDN and reads the dataset, Terrarium and PyPI over HTTPS.
// Pyodide links its packages' WebAssembly libraries with eval, so the worker needs 'unsafe-eval'.
const server=createRangeServer({mounts:[{prefix:'/',dir:site}],headers:{'Content-Security-Policy':
  "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'wasm-unsafe-eval' 'unsafe-eval'; connect-src 'self' https:; worker-src 'self'"}});
await new Promise(done=>server.listen(0,'127.0.0.1',done));
const origin=`http://127.0.0.1:${server.address().port}`;
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||undefined});
try{
  const context=await browser.newContext();
  const tab=await context.newPage();
  tab.on('console',message=>console.log('[page]',message.text().slice(0,300)));
  await tab.goto(`${origin}/contribute.html`);
  const started=Date.now();
  const result=await tab.evaluate(async ({page,tile})=>{
    const {buildTile}=await import(new URL('./contribute-tile.mjs',location.href).href);
    const steps=[];
    const built=await buildTile({page,tile,revision:'ci'},text=>{steps.push(text);console.log(text);});
    return {summary:built.summary,steps,names:Object.keys(built.files),bytes:Object.values(built.files).map(b=>b.length)};
  },{page,tile});
  console.log(JSON.stringify({...result.summary,seconds:(Date.now()-started)/1000,names:result.names,bytes:result.bytes}));
  assert.equal(result.summary.chunks_sha256,expected,'the browser-built chunks differ from the published tile');
  assert.deepEqual(result.names.toSorted(),['earthcraft.json','receipts/geometry.json','receipts/sources.json',
    `region/r.${tile.replace('_','.')}.mcp`,'tile.json']);
  console.log('Tile worker build in Chromium matches the published tile');
}finally{await browser.close();server.close();}
