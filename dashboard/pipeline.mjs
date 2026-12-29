// Public metadata only: the publication feed and the atlas page ledger.
// Publications go to the newest dataset shard (scripts/hf_store.py).
import {atlasReader,LEDGER} from './atlas-lookup.mjs?v=lookup-14';
import {archiveFetch} from './atlas-range.mjs';
import {EARTH,COMMIT} from './layers.mjs?v=layers-5';
export const REPO='EricSpencer00/earthcraft';
export const HUB='https://huggingface.co';
const TILE=/^-?\d{1,6}_-?\d{1,6}$/;
const SHA=/^[a-f0-9]{40}$/;
const PAGE=/^ec2\/x-?\d{1,4}\/z-?\d{1,4}$/;
const root=repo=>`${HUB}/datasets/${repo}`;
export const feedUrl=repo=>`${HUB}/api/datasets/${repo}/commits/main?limit=100`;
export const STALL_MS=90*60000;

// Tiles in finished atlas pages, from the page ledger.
export function atlasTiles(ledger){
  const done=Object.values(ledger?.pages||{}).filter(p=>p?.state==='complete');
  return {pages:done.length,tiles:done.reduce((sum,p)=>sum+(Number.isFinite(p.tiles)?p.tiles:0),0)};
}

export function publications(value){
  const list=Array.isArray(value)?value:value?.commits;
  if(!Array.isArray(list))throw Error('Publication history is unavailable.');
  return list.flatMap(entry=>{
    const m=COMMIT.exec(entry?.title||'');
    const revision=entry.id||entry.oid,at=Date.parse(entry.date||entry.created_at);
    if(!m||!SHA.test(revision||'')||!Number.isFinite(at))return [];
    // hf_store lists the first few tiles and ends a longer list with '...'.
    const tiles=m[3].replace(/\s*\.\.\.$/,'').split(',').map(x=>x.trim()),count=Number(m[2]);
    if(!tiles.length||tiles.length>400||tiles.length>count||!tiles.every(x=>TILE.test(x)))return [];
    return [{revision,at,tiles,count,root:m[1]}];
  }).sort((a,b)=>b.at-a.at);
}

// The newest publication in the newest shard: the one meaning of "newest" the site uses. Null when none is found.
export async function newestPublication(reader=atlasReader()){
  const [repo]=await reader.repos();
  return publications(await json(feedUrl(repo)))[0]||null;
}

// Publishing or stalled, from the publication feed alone: tiles in the last hour and the newest batch.
export function pace(batches,now=Date.now(),whole=false){
  if(!batches.length)return {state:'unknown',label:'No publications',hour:0,complete:false};
  const hour=batches.filter(b=>now-b.at<=3600000).reduce((sum,b)=>sum+b.count,0);
  const complete=whole||now-batches[batches.length-1].at>3600000;  // the feed is whole or reaches back past the hour
  return now-batches[0].at>STALL_MS?{state:'stale',label:'Stalled',hour,complete}:{state:'recent',label:'Publishing',hour,complete};
}
// The page being built now and its share of finished stages, from the ledger.
export function activePage(ledger){
  const [id,entry]=Object.entries(ledger?.pages||{}).find(([id,p])=>PAGE.test(id)&&p?.state==='active')||[];
  if(!id)return null;
  const stages=entry.stages||{},total=Object.values(stages).reduce((sum,n)=>sum+(Number(n)||0),0);
  return {id,share:total?Math.floor(100*(Number(stages.complete)||0)/total):null};
}

export function tileSource(manifest,batch,tile=batch.tiles[0],{repo=REPO,folder=`${batch.root}/${tile}`}={}){
  const atlasFolder=folder.endsWith(`/${tile}`)&&PAGE.test('ec2/'+folder.slice(`${EARTH}/`.length,-tile.length-1))&&folder.startsWith(`${EARTH}/`);
  if(!SHA.test(batch.revision)||!TILE.test(tile)||!batch.tiles.includes(tile)||!atlasFolder)throw Error('Invalid tile publication.');
  const [x,z]=tile.split('_').map(Number);
  if(manifest?.schema!=='earthcraft.generated-tile.v2'||manifest.tile!==tile||manifest.region?.x!==x||manifest.region?.z!==z)throw Error('The tile manifest does not match this publication.');
  const region=manifest.files?.find(f=>f.role==='region');
  // Tiles are published packed (.mcp); ones from before packing carry a raw .mca.
  const packed=region?.path===`${folder}/region/r.${x}.${z}.mcp`;
  if(!packed&&region?.path!==`${folder}/region/r.${x}.${z}.mca`||!Number.isFinite(region.bytes)||region.bytes<=0||!/^[a-f0-9]{64}$/.test(region.sha256||''))throw Error('The published region is unavailable.');
  const base=`${root(repo)}/resolve/${batch.revision}/${folder}/region/`;
  const query=new URLSearchParams({base,layout:packed?'flat-packed':'flat',region:`${x},${z}`,radius:'3',view:'iso'});
  return {base,layout:query.get('layout'),href:`./blocks.html?${query}`,x:x*512+256,z:z*512+256,tile};
}

// The tile's 3D viewer link, pointed at its v4 part when it has one (issue #157): the viewer reads this tile's
// region from the part and every other region from the v3 folder in `base`. Other sources are returned as they are.
export function withArchive(source,archive){
  if(archive?.layout!=='v4'||source.layout!=='flat-packed')return source;
  const q=new URLSearchParams(new URL(source.href,'http://localhost').search);
  q.set('part',archive.url);q.set('tile',source.tile);
  return {...source,href:`./blocks.html?${q}`};
}

async function jsonPage(url,limit=2*1024*1024){
  const response=await fetch(url,{cache:'no-cache',credentials:'omit',signal:AbortSignal.timeout(20000)});
  if(!response.ok){response.body?.cancel().catch(()=>{});throw Error(`Feed request failed (${response.status}).`);}
  const reader=response.body.getReader(),chunks=[];let length=0;
  try{
    while(true){const {done,value}=await reader.read();if(done)break;length+=value.byteLength;if(length>limit)throw Error('The feed exceeded its size limit.');chunks.push(value);}
  }catch(error){await reader.cancel().catch(()=>{});throw error;}
  const bytes=new Uint8Array(length);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
  return {data:JSON.parse(new TextDecoder().decode(bytes)),link:response.headers.get('Link')||''};
}
async function json(url,limit){return (await jsonPage(url,limit)).data;}

export const dateLabel=at=>new Date(at).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'});
export function ageLabel(at,now=Date.now()){
  const minutes=Math.max(0,Math.floor((now-at)/60000));
  return minutes<1?'just now':minutes<60?`${minutes} min ago`:minutes<1440?`${Math.floor(minutes/60)} h ago`:`${Math.floor(minutes/1440)} d ago`;
}
const count=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value.toLocaleString():'Unavailable';

export function installPipeline(doc=document){
  const $=id=>doc.getElementById(id);
  let busy=false,current=null,preview=null,drawGeneration=0,shown='',repo=REPO;
  const reader=atlasReader();
  const text=(id,value)=>{$(id).textContent=value;};
  const link=(id,href)=>{$(id).href=href;$(id).hidden=false;};
  function progress(batches,ledger,whole){
    const health=pace(batches,Date.now(),whole);
    text('worker-state',health.label);$('worker-state').dataset.state=health.state;
    text('rate-hour',(health.complete?'':'At least ')+count(health.hour));
    const page=activePage(ledger);
    text('active-page',page?`${page.id}${page.share===null?'':` · ${page.share}%`}`:'Between pages');
  }
  async function draw(source){
    const generation=++drawGeneration;
      $('preview-retry').hidden=true;text('preview-status','Reading the published blocks…');
      try{
        preview??=await import('./cell-preview.mjs?v=area-5');
        if(generation!==drawGeneration)return;
        // A tile in a v4 part is read from the part's stored member; the v3 region is the fallback.
        const [rx,rz]=source.tile.split('_');
        const fetch=source.archive?.layout==='v4'&&source.layout==='flat-packed'?archiveFetch({url:source.archive.url,member:`${source.tile}/region/r.${rx}.${rz}.mcp`,
          matches:url=>new URL(url,globalThis.location?.href).pathname.endsWith(`/region/r.${rx}.${rz}.mcp`)}):undefined;
        const result=await preview.showCell($('tile-canvas'),{...source,radius:2,fetch});
        if(generation!==drawGeneration)return;
        text('preview-status',result.status==='done'?'80 × 80 m excerpt · drag to turn · scroll to zoom':result.status==='empty'?'This excerpt has no stored chunks. Open the tile to explore another area.':'Preview interrupted.');
      }catch{if(generation===drawGeneration){text('preview-status','The block preview could not load. Tile details and source receipts are still available.');$('preview-retry').hidden=false;}}
  }
  function history(batches){
    const list=$('recent-publications');list.replaceChildren();
    for(const batch of batches.slice(0,6)){
      const li=doc.createElement('li'),a=doc.createElement('a'),name=doc.createElement('span'),time=doc.createElement('time');
      a.href=`${root(repo)}/commit/${batch.revision}`;name.textContent=`${batch.count} tile${batch.count===1?'':'s'} · ${batch.tiles[0]}${batch.count>1?' + more':''}`;
      time.dateTime=new Date(batch.at).toISOString();time.textContent=ageLabel(batch.at);time.title=dateLabel(batch.at);a.append(name,time);li.append(a);list.append(li);
    }
  }
  async function refresh(){
    if(busy)return;busy=true;$('pipeline-refresh').disabled=true;$('pipeline-error').hidden=true;
    try{
      const [commits,ledgerRead]=await Promise.allSettled([reader.repos().then(([newest])=>{repo=newest;$('all-publications').href=`${root(repo)}/commits/main`;return json(feedUrl(repo));}),reader.json(LEDGER)]);
      if(commits.status==='rejected')throw Error('Publication history could not be loaded. Try Refresh in a moment.');
      const ledger=ledgerRead.status==='fulfilled'?ledgerRead.value:null;
      const batches=publications(commits.value),feed=Array.isArray(commits.value)?commits.value:commits.value?.commits||[];
      history(batches);progress(batches,ledger?.data,feed.length<100);
      if(!batches.length)throw Error('No recent tile publication was found in this feed.');
      const latest=batches[0],tile=latest.tiles[0];
      const total=ledger?atlasTiles(ledger.data).tiles:null;
      text('publication-state',`Newest publication: ${latest.count} tile${latest.count===1?'':'s'}, ${ageLabel(latest.at)}.${total===null?'':` ${count(total)} tiles published in all.`}`);
      if(shown!==latest.revision){
        const folder=`${latest.root}/${tile}`;
        const manifest=await json(`${root(repo)}/resolve/${latest.revision}/${folder}/tile.json`,512*1024);
        current=tileSource(manifest,latest,tile,{repo,folder});shown=latest.revision;
        // Atlas tiles in a finished page's v4 part (null when none): the preview reads them from there.
        current.archive=await reader.tilePart(folder);
        current=withArchive(current,current.archive);
        const atlas=atlasTiles(ledger?.data);
        text('published-tiles',ledger?count(atlas.tiles):'Unavailable');
        text('published-basis',`Tiles in ${count(atlas.pages)} finished pages.`);
        text('tile-id',tile);text('tile-published',dateLabel(latest.at));
        text('tile-description',`An excerpt from tile ${tile} of page ${folder.split('/').slice(3,6).join('/')} in the newest publication. Each tile covers 512 × 512 m; this view shows its centre.`);
        text('tile-quality',({LQ:'Base terrain','scan-roof':'LiDAR roofs','scan-points-and-roof':'LiDAR points & roofs','classified-scan-points':'Classified LiDAR points'})[manifest.quality]||'Not recorded');
        const seconds=manifest.generator?.seconds;text('tile-duration',Number.isFinite(seconds)?`${(seconds/60).toFixed(1)} min`:'Not recorded');
        link('tile-open',current.href);link('tile-manifest',`${root(repo)}/blob/${latest.revision}/${folder}/tile.json`);link('tile-commit',`${root(repo)}/commit/${latest.revision}`);
        $('tile-canvas').setAttribute('aria-label',`Minecraft blocks from tile ${tile}. Drag to turn and scroll to zoom.`);
        // Metadata refresh does not wait for the renderer or repeatedly reload an unchanged tile.
        void draw(current);
      }
      text('checked-at',`Checked ${dateLabel(Date.now())}. Updates every two minutes while this page is visible.`);
    }catch(error){text('pipeline-error',error.message);$('pipeline-error').hidden=false;if(!current)text('preview-status','Tile preview is waiting for publication data.');}
    finally{busy=false;$('pipeline-refresh').disabled=false;doc.querySelector('.latest-tile').setAttribute('aria-busy','false');}
  }
  $('pipeline-refresh').addEventListener('click',refresh);
  $('preview-retry').addEventListener('click',()=>{if(current)void draw(current);});
  void refresh();
  const timer=setInterval(()=>{if(!doc.hidden)void refresh();},120000);
  globalThis.addEventListener('pagehide',()=>clearInterval(timer),{once:true});
}
if(typeof document!=='undefined'&&document.getElementById('pipeline'))installPipeline();
