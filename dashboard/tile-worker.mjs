// Builds one atlas tile in this browser: Pyodide (CPython compiled to WebAssembly) runs the same
// scripts the runner uses (scripts/browser_build.py build_tile), from the same published inputs.
// A tile built here matches the runner's chunk for chunk; CI checks that on a published tile
// (.github/workflows/browser-build.yml). Nothing here holds a token or writes to the dataset.
//
// Messages in:  {page, tile, revision}
// Messages out: {type:'progress', text, phase} (phase: boot, building, or the PHASES that just ended), {type:'stage',
// name, meta, bytes} (the tile taking shape: ground, roads, buildings, trees, chunks; browser_build.watcher),
// {type:'done', files:{name: Uint8Array}, summary}, {type:'error', message, crashed}
// (crashed: Python itself died; this worker is finished and a new one can build the tile)
export const PYODIDE_VERSION='314.0.8';
export const PYODIDE_URL=`https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;
export const PACKAGES=['numpy','pyproj','shapely','pillow','rasterio','affine','scipy','micropip'];
const SCRIPTS='./py/earthcraft-py.zip',PALETTE='./py/texture-palette.json';

const post=(message,transfer)=>self.postMessage(message,transfer||[]);
const progress=(text,phase)=>post({type:'progress',text,phase});

// Python's urllib cannot open sockets in WebAssembly; browser_build.install_fetch routes it here.
// Synchronous XMLHttpRequest is allowed in workers, which keeps the generator's code unchanged.
function fetchSync(py,url){
  const xhr=new XMLHttpRequest();
  xhr.open('GET',url,false);
  xhr.responseType='arraybuffer';
  try{xhr.send();}catch{return py.toPy([599,{},undefined]);}
  const ok=xhr.status===200&&xhr.response;
  return py.toPy([xhr.status||599,{},ok?new Uint8Array(xhr.response):undefined]);
}

let ready=null;
async function boot(){
  const started=performance.now(),seconds=()=>Math.round((performance.now()-started)/1000);
  progress('Loading Python in this browser…','boot');
  const {loadPyodide}=await import(`${PYODIDE_URL}pyodide.mjs`);
  const py=await loadPyodide({indexURL:PYODIDE_URL});
  progress('Loading the geometry libraries…');
  await py.loadPackage(PACKAGES,{messageCallback:()=>{}});
  await py.pyimport('micropip').install('nbtlib==2.0.4');
  const [scripts,palette]=await Promise.all([SCRIPTS,PALETTE].map(async url=>{
    const response=await fetch(url);
    if(!response.ok)throw Error(`${url} answered ${response.status}.`);
    return new Uint8Array(await response.arrayBuffer());
  }));
  py.unpackArchive(scripts,'zip',{extractDir:'/earthcraft'});
  py.FS.writeFile('/earthcraft/texture-palette.json',palette);
  py.globals.set('fetch_sync',url=>fetchSync(py,url));
  py.runPython("import sys; sys.path.insert(0, '/earthcraft'); import browser_build; browser_build.install_fetch(fetch_sync)");
  progress(`Python is ready (${seconds()} s).`);
  return py;
}

const PHASES={inputs_ready:'Fetched the page plan, its map index and the world templates.',
  sources:'Fetched elevation and shaped the water and roads.',lq_build:'Placed the blocks.',
  verify:'Checked the world.',package:'Packed the region file.'};

self.onmessage=async({data})=>{
  try{
    ready??=boot();
    const py=await ready;
    progress(`Building tile ${data.tile} of page ${data.page}…`,'building');
    py.globals.set('page',String(data.page));py.globals.set('tile',String(data.tile));
    py.globals.set('revision',String(data.revision||'browser'));
    py.globals.set('stage',(name,meta,data)=>{
      // to_js hands over a typed array; copy it out of the WebAssembly heap before transferring it.
      const bytes=ArrayBuffer.isView(data)?new Uint8Array(data):data?.toJs?data.toJs():new Uint8Array(0);data?.destroy?.();
      post({type:'stage',name,meta:JSON.parse(meta),bytes},[bytes.buffer]);
    });
    py.globals.set('report',text=>{
      try{const event=JSON.parse(text);const phase=PHASES[event.event]?event.event:event.name;if(PHASES[phase])progress(PHASES[phase],phase);}catch{}
    });
    const result=py.runPython(`
import json, shutil
from pathlib import Path
from pyodide.ffi import to_js
def log(text, **_):
    report(str(text))
def send(name, meta, data):
    stage(name, json.dumps(meta), to_js(memoryview(bytes(data))) if data else None)
shutil.rmtree('/work', ignore_errors=True)
package = browser_build.build_tile(page, tile, '/work', '/cache', revision=revision,
                                   palette_path='/earthcraft/texture-palette.json', log=log,
                                   watch=browser_build.watcher(send))
files = browser_build.package_files(package)
region = next(name for name in files if name.endswith('.mcp'))
json.dumps({'names': sorted(files), 'bytes': package.bytes, **browser_build.chunk_summary(files[region])})
`);
    const summary=JSON.parse(result),files={};
    for(const name of summary.names){
      py.globals.set('name',name);
      const proxy=py.runPython('files[name]');
      files[name]=proxy.toJs();proxy.destroy?.();
    }
    py.runPython("del files, package; shutil.rmtree('/work', ignore_errors=True)");
    post({type:'done',files,summary},Object.values(files).map(bytes=>bytes.buffer));
  }catch(error){
    post({type:'error',crashed:Boolean(error?.pyodide_fatal_error),message:String(error?.message||error).split('\n').filter(Boolean).at(-1)?.slice(0,400)||'The build failed.'});
  }
};
