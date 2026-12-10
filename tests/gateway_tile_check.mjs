// Runs the gateway's upload checks on a tile folder built by scripts/browser_build.py (--export),
// so CI shows that a real browser-built tile passes what the gateway enforces.
//   node tests/gateway_tile_check.mjs DIR PAGE TILE PLAN.json
import {readFileSync,existsSync} from 'node:fs';
import {join} from 'node:path';
import {checkTile,expectedFiles,parsePage,parseTile} from '../gateway/src/checks.mjs';

const [dir,pageId,tileId,planPath]=process.argv.slice(2);
const page=parsePage(pageId),tile=parseTile(tileId);
const files=new Map(expectedFiles(tile).filter(name=>existsSync(join(dir,name))).map(name=>[name,new Uint8Array(readFileSync(join(dir,name)))]));
const result=await checkTile({page,tile,files,plan:JSON.parse(readFileSync(planPath,'utf8'))});
console.log(JSON.stringify({dir,accepted:true,chunks:result.chunks,plan_sha256:result.plan_sha256,
  files:result.files.map(f=>({path:f.path,bytes:f.bytes.length}))}));
