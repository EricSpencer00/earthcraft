// Runs scripts/browser_build.py under Pyodide (the browser's Python) in Node and prints what it
// produced, for the workflow to compare with the same command run natively.
//   node tests/pyodide_parity.mjs plan --page ec1/b0940/c0817 --cache DIR --out plan.json
//   node tests/pyodide_parity.mjs build --page P --tile X_Z --cache DIR --palette palette.json [--export DIR] [--control DIR]
import {loadPyodide} from 'pyodide';
import {execFileSync} from 'node:child_process';
import {mkdirSync,mkdtempSync,readFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {resolve,dirname,join} from 'node:path';
import {fileURLToPath} from 'node:url';

const tmp=mkdtempSync(join(tmpdir(),'pyodide-fetch-'));
const root=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const args=process.argv.slice(2),flag=name=>{const i=args.indexOf('--'+name);return i<0?null:args[i+1];};
export const PACKAGES=['numpy','pyproj','shapely','pillow','rasterio','affine','scipy','micropip'];

export async function pyodideWith({cache}){
  const started=Date.now(),step=name=>console.error(JSON.stringify({event:name,seconds:(Date.now()-started)/1000}));
  const py=await loadPyodide();
  step('pyodide_loaded');
  await py.loadPackage(PACKAGES,{messageCallback:()=>{},errorCallback:message=>console.error(message)});
  step('packages_loaded');
  const micropip=py.pyimport('micropip');
  await micropip.install('nbtlib==2.0.4');
  step('nbtlib_installed');
  py.FS.mkdirTree('/repo');py.FS.mount(py.FS.filesystems.NODEFS,{root},'/repo');
  if(cache){mkdirSync(cache,{recursive:true});py.FS.mkdirTree('/cache');py.FS.mount(py.FS.filesystems.NODEFS,{root:resolve(cache)},'/cache');}
  // Node has no synchronous fetch; curl stands in for the worker's synchronous XMLHttpRequest.
  py.globals.set('fetch_sync',url=>{
    const body=join(tmp,'body');
    let status=599;
    try{status=Number(execFileSync('curl',['-sSL','--max-time','120','-o',body,'-w','%{http_code}',url],
                                    {stdio:['ignore','pipe','pipe']}).toString().trim())||599;}
    catch(error){console.error(String(error.stderr||error.message).slice(0,300));}
    // toPy traps ("divide by zero") on a Node Buffer, so copy it into a plain Uint8Array.
    const data=status===200?new Uint8Array(readFileSync(body)):undefined;
    rmSync(body,{force:true});
    return py.toPy([status,{},data]);
  });
  py.runPython("import sys; sys.path.insert(0, '/repo/scripts'); import browser_build; browser_build.install_fetch(fetch_sync)");
  console.error(JSON.stringify({event:'pyodide_ready',version:py.version,seconds:(Date.now()-started)/1000}));
  return py;
}

// A failure inside Pyodide otherwise prints a line of its 1 MB minified source and hides the cause.
process.on('uncaughtException',error=>{console.error(String(error?.message||error).slice(0,8000));process.exit(1);});
process.on('unhandledRejection',error=>{console.error(String(error?.message||error).slice(0,8000));process.exit(1);});

if(import.meta.url===`file://${process.argv[1]}`){
  const command=args[0];
  const py=await pyodideWith({cache:flag('cache')});
  if(command==='plan'){
    const out=flag('out');
    py.globals.set('page',flag('page'));py.globals.set('out_path',out?'/repo/'+out:null);
    py.runPython(`
import json
plan, skip = browser_build.plan(page, '/cache')
if out_path:
    open(out_path, 'w').write(json.dumps(plan if plan is not None else skip, sort_keys=True))
print(json.dumps({'page': page, 'skip': skip, 'tiles': len(plan['tiles']) if plan else 0,
                  'plan_sha256': browser_build.digest(plan) if plan else None}))
`);
  }else if(command==='build'){
    // The work folder stays in memory (MEMFS), as it does in a browser; only the cache is on disk.
    // --control DIR: a page planned locally (atlas_page.py prepare --dry-run), copied into the work folder.
    for(const name of ['page','tile','palette','revision','export','control'])py.globals.set(name,flag(name));
    py.runPython(`
import json, shutil, time
from pathlib import Path
started = time.monotonic()
if control:
    shutil.copytree('/repo/' + control, '/work/control')
package = browser_build.build_tile(page, tile, '/work', '/cache', revision=revision or 'browser',
                                   palette_path=('/repo/' + palette) if palette else None)
region = next(item for item in package.items if item['path'].endswith('.mcp'))
if export:
    browser_build.export(package, '/repo/' + export)
print(json.dumps({'tile': tile, 'quality': package.manifest['quality'], 'bytes': package.bytes,
                  'files': [{k: item[k] for k in ('path', 'bytes', 'sha256')} for item in package.items],
                  **browser_build.chunk_summary(Path(region['local']).read_bytes()),
                  'seconds': round(time.monotonic() - started, 1)}))
`);
  }else throw Error('unknown command '+command);
}
