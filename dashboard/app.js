import {installCellBrowser} from './cell-browser.mjs?v=simple-3';
import {parseCoordinates,placeIndex,searchPlaces,fold} from './location-search.mjs?v=places-1';
import {frameInverse,frameForward} from './frame.mjs?v=frame-2';
import {decodeBits} from './fresh-tiles.mjs?v=fresh-2';
import {CHICAGO,LAKE} from './layers.mjs?v=layers-1';
import {geocoder,GeocodeError} from './geocode.mjs?v=geocode-1';
import {atlasReader,lookupTile,describe,resolveUrl} from './atlas-lookup.mjs?v=lookup-11';
import {pageInverse,locate} from './atlas.mjs?v=atlas-4';
import {staleParts,lacking} from './atlas-versions.mjs?v=versions-2';
import {loadProgress,extent,sentence} from './atlas-progress.mjs?v=progress-7';
import {buildable,needsPlan,fullBuildable,buildTile,requestBuild,requestPlan,localSource,isSimple,DECOYS,SIMPLE_DECOYS,PLAN_POLL_MS,PLAN_WAIT_MS} from './contribute-tile.mjs?v=contribute-tile-6';

const $=id=>document.getElementById(id);
new ResizeObserver(entries=>{document.documentElement.style.setProperty('--tools-height',entries[0].target.getBoundingClientRect().height+'px');}).observe(document.querySelector('.map-tools'));

const number=value=>Number(value||0).toLocaleString();
const stateLabel=value=>({
  'regional-foundation':'Regional build',pending:'Not yet',running:'Building',leased:'Building',
  complete:'Done',generated:'Terrain & buildings built',styled:'Surface detail added',
  verified:'Checked in Minecraft',failed:'Needs review',unknown:'Not recorded'
}[value]||String(value||'Not recorded').replaceAll('_',' ').replaceAll('-',' '));
// Theme colours, read once (getComputedStyle per cell was 1.9 s of a mobile-class load).
const colorCache=new Map();
const color=name=>{if(!colorCache.has(name))colorCache.set(name,getComputedStyle(document.documentElement).getPropertyValue('--'+name).trim());return colorCache.get(name);};
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{colorCache.clear();cellLayerKey='';if(atlas)scheduleDraw();});
const palette=()=>['surface','gray','green','amber','rust'].map(color);
const countLabel=value=>typeof value==='number'&&Number.isFinite(value)?number(value):'Not recorded';
let cellBrowser=null;
// Per-cell detail level (256 m cells = 16x16 chunks).
// Copied from the dataset once a day by the Pages workflow (scripts/site_cache.py).
const DETAIL_URL='./progress/detail.json';
const DETAIL_LEVELS=['none','low','high','hand'];
let detail=null;
// Levels are published per 512 m tile ("r.X.Z"); a 256 m cell X_Z lies in tile r.(X>>1).(Z>>1).
function regionTile(id){
  const m=/^(-?\d+)_(-?\d+)$/.exec(id||'');
  return m?[Number(m[1])>>1,Number(m[2])>>1]:null;
}
// The AWS host's status file (status/pipeline.json, copied daily to progress/status.json) lists
// every published tiles/v2 tile and every tile with surface detail; those win over the sample.
// Per-tile flags live in atlas.tiles (see worldAtlas).
const T_V2=1,T_LAKE=2,T_PUB=4,T_DET=8,T_CELL=16,T_PLAN=32;
const live=()=>Boolean(atlas?.live);
function detailLevel(index){
  if(!atlas)return null;
  if(live()){
    const flags=atlas.tileFlag(index);
    if(flags&T_LAKE)return null;                     // open water, even where a seam tile was graded
    if(flags&T_DET)return 'high';
    if(flags&(T_V2|T_PUB))return 'low';              // a new tiles/v2 base build
    if(atlas.cells[index]===2)return 'original';     // only the original LiDAR world
    if(atlas.cells[index]===0)return 'queued';       // planned, not built yet
    return null;
  }
  const id=atlas.id(index),tile=regionTile(id);
  if(!id||!detail)return null;
  return detail.cells?.[id]||(tile&&detail.tiles?.[`r.${tile[0]}.${tile[1]}`])||null;
}
const hasDetail=()=>Boolean(detail||live());
// Cells with a published tiles/v2 package read their blocks from it, at the snapshot's
// dataset commit; others read the world/region capture the viewer pins.
const HF_DATASET='https://huggingface.co/datasets/EricSpencer00/earthcraft';
// Lake Michigan open water is drawn as water; a lake cell without a tiles/v2 package is built
// in the browser from the lake/v1 bathymetry by dashboard/lake.mjs.
function isLake(index){return Boolean(atlas?.isLake?.(index));}
function hasPackage(index){return Boolean(atlas&&atlas.tileFlag(index)&T_V2);}
function blockSource(index){
  const world=snapshot?.generated_world,tile=regionTile(atlas?.id(index));
  if(!tile||!/^[0-9a-f]{40}$/.test(world?.dataset_revision||''))return null;
  const id=tile[0]+'_'+tile[1],root=`${HF_DATASET}/resolve/${world.dataset_revision}`,flags=atlas.tileFlag(index);
  // Surface detail lands after the base tile: read those from main, which has the latest build.
  if(flags&T_DET)return {base:`${HF_DATASET}/resolve/main/${CHICAGO}/${id}/region/`,layout:'flat-auto'};
  if(flags&T_V2)return {base:`${root}/${CHICAGO}/${id}/region/`,layout:'flat-auto'};
  if(flags&T_LAKE)return {base:`${root}/${LAKE}/`,layout:'lake'};
  // Newer than the snapshot's commit: read it from main, which always has it.
  return flags&T_PUB?{base:`${HF_DATASET}/resolve/main/${CHICAGO}/${id}/region/`,layout:'flat-auto'}:null;
}
function detailColor(level){return {queued:color('amber'),none:color('gray'),original:color('gray'),low:color('amber'),high:color('green'),hand:color('rust')}[level]||color('surface');}
// With live status the layer reads as progress: new tiles drawn over the original world.
const LIVE_LEVELS=[['queued','queued'],['original','original'],['low','new'],['high','full detail']];
function renderDetailCount(){
  const box=$('detail-count');
  if(live()){
    const value={high:0,low:0,original:0,queued:0};
    for(const flags of atlas.tiles){
      if(flags&T_DET)value.high++;
      else if(flags&T_LAKE)continue;
      else if(flags&(T_V2|T_PUB))value.low++;
      else if(flags&T_CELL)value.original++;
      else if(flags&T_PLAN)value.queued++;
    }
    const parts=[];
    for(const [level,label] of LIVE_LEVELS){
      if(!value[level])continue;  // an empty category is noise
      const item=document.createElement('span'),swatch=document.createElement('i');
      swatch.className='lvl-'+level;swatch.setAttribute('aria-hidden','true');
      item.append(swatch,label+' '+number(value[level]));parts.push(item);
    }
    box.replaceChildren(...parts);box.title='512 m tiles, from the pipeline\'s latest status report.';box.hidden=false;
    return;
  }
  if(!detail){box.hidden=true;return;}
  const sampled=Number(detail.sampled)>0&&Number(detail.sampled)<1;
  const parts=[document.createTextNode('Detail:')];
  for(const level of DETAIL_LEVELS){
    const value=sampled?(detail.estimated_totals?.[level]?.estimate??0):(detail.counts?.[level]??0);
    const item=document.createElement('span'),swatch=document.createElement('i');
    swatch.className='lvl-'+level;swatch.setAttribute('aria-hidden','true');
    item.append(swatch,level+' '+(sampled&&value?'≈':'')+number(value));
    parts.push(item);
  }
  box.replaceChildren(...parts);
  box.title=sampled?'Estimated from a '+Math.round(detail.sampled*100)+'% sample of tiles. Cells not in the sample are shown plain.':'Counted over every tile.';
  box.hidden=false;
}
async function loadDetail(){
  try{
    const response=await fetch(DETAIL_URL,{signal:AbortSignal.timeout(10000)});
    if(!response.ok)return;
    const data=await response.json();
    if(data?.schema!=='earthcraft.detail-levels.v1')return;
    detail=data;renderDetailCount();
    if(atlas){scheduleDraw();if(selectedIndex!==null)renderSelection();}
  }catch{/* detail levels are optional */}
}
let snapshot=null,atlas=null,busy=false,refreshQueued=false,mapMetrics=null,zoom=1,selectedIndex=null,hoverIndex=null;
let geoMap=null,geoCells=[],geoBounds=null,geoSignature='',mapLayer='build',layerChosen=false,drawPending=false;
// Cells by 0.01-degree bucket (a 256 m cell touches 1-4), so hover and click test a handful
// of cells instead of all of them.
let geoBuckets=new Map(),geoCellIndex=new Map();
const BUCKET_DEG=0.01,bucketKey=(lng,lat)=>Math.floor(lng/BUCKET_DEG)+','+Math.floor(lat/BUCKET_DEG);
// These geographic anchors match configs/cities.json; the Minecraft frame stays unchanged.
const places={chicago:{name:'Chicago',coordinates:[-87.62443,41.8972]},elmhurst:{name:'Elmhurst',coordinates:[-87.9403418,41.8994745]},loyola:{name:'Loyola University Chicago',coordinates:[-87.65798,41.99922]},sanfrancisco:{name:'Alamo Square, San Francisco',coordinates:[-122.4347,37.7764]}};

function setPanel(open,section=document.body.dataset.section||'world'){
  const changed=section!==document.body.dataset.section;
  document.body.dataset.panel=open?'open':'closed';
  document.body.dataset.section=section;
  $('panel-toggle').setAttribute('aria-expanded',String(open));
  for(const id of ['world','cell','about','browse']){
    $(id+'-panel').hidden=id!==section;
    if(id==='world'||id==='cell')$('tab-'+id).setAttribute('aria-pressed',String(id===section));
  }
  if(changed)document.querySelector('.panel-content').scrollTop=0;
}
function scheduleDraw(){
  if(drawPending)return;
  drawPending=true;
  requestAnimationFrame(()=>{drawPending=false;if(atlas)drawAtlas();});
}
function geographic(){return document.body.dataset.map==='geographic'&&geoMap&&(geoCells.length>0||Boolean(atlas?.image));}

function prepareGeography(){
  const signature=atlasSignature();
  const changed=signature!==geoSignature;
  geoSignature=signature;
  geoCells=[];geoBounds=null;geoBuckets=new Map();geoCellIndex=new Map();
  if(atlas?.source!=='published'){
    document.body.dataset.map='grid';$('map-attribution').hidden=true;return;
  }
  if(atlas.image){  // the frame's projection places every cell; no per-cell objects needed
    const {left_block:x0,top_block:z0,width_cells:w,height_cells:h,cell_size_blocks:size}=atlas.area,x1=x0+w*size,z1=z0+h*size;
    const edge=[[x0,z0],[x1,z0],[x1,z1],[x0,z1],[(x0+x1)/2,z0],[(x0+x1)/2,z1],[x0,(z0+z1)/2],[x1,(z0+z1)/2]].map(([x,z])=>atlas.place(x,z));
    geoBounds=[Math.min(...edge.map(p=>p[0])),Math.min(...edge.map(p=>p[1])),Math.max(...edge.map(p=>p[0])),Math.max(...edge.map(p=>p[1]))];
    if(geoMap){document.body.dataset.map='geographic';$('map-attribution').hidden=document.body.dataset.basemap!=='ready';geoMap.resize();if(changed)fitGeography();}
    else document.body.dataset.map='grid';
    return;
  }
  for(let index=0;index<atlas.cells.length;index++){
    const record=atlas.record(index);
    if(!record||!Number.isFinite(record.latitude)||!Number.isFinite(record.longitude))continue;
    const lat=record.latitude,lon=record.longitude;
    const height=Number(record.height_deg)||atlas.area.cell_size_blocks/111320;
    const width=Number(record.width_deg)||atlas.area.cell_size_blocks/(111320*Math.cos(lat*Math.PI/180));
    if(lat<=-85||lat>=85||lon<-180||lon>180||height<=0||width<=0)continue;
    const bounds=[lon-width/2,lat-height/2,lon+width/2,lat+height/2];
    const corners=record.corners_lonlat||[[bounds[0],bounds[3]],[bounds[2],bounds[3]],[bounds[2],bounds[1]],[bounds[0],bounds[1]]];
    const exactBounds=[Math.min(...corners.map(p=>p[0])),Math.min(...corners.map(p=>p[1])),Math.max(...corners.map(p=>p[0])),Math.max(...corners.map(p=>p[1]))];
    const geoCell={index,bounds:exactBounds,corners};
    geoCells.push(geoCell);geoCellIndex.set(index,geoCell);
    for(let bx=Math.floor(exactBounds[0]/BUCKET_DEG);bx<=Math.floor(exactBounds[2]/BUCKET_DEG);bx++)
      for(let by=Math.floor(exactBounds[1]/BUCKET_DEG);by<=Math.floor(exactBounds[3]/BUCKET_DEG);by++){
        const key=bx+','+by;if(!geoBuckets.has(key))geoBuckets.set(key,[]);geoBuckets.get(key).push(geoCell);
      }
    bounds.splice(0,4,...exactBounds);
    if(!geoBounds)geoBounds=[...bounds];
    else geoBounds=[Math.min(geoBounds[0],bounds[0]),Math.min(geoBounds[1],bounds[1]),Math.max(geoBounds[2],bounds[2]),Math.max(geoBounds[3],bounds[3])];
  }
  if(geoCells.length&&geoMap){
    document.body.dataset.map='geographic';
    $('map-attribution').hidden=document.body.dataset.basemap!=='ready';
    geoMap.resize();if(changed)fitGeography();
  }else document.body.dataset.map='grid';
}

function fitGeography(){
  if(!geoMap||!geoBounds)return;
  if(atlasProgress?.pages.features.length&&!mapMoved){fitEverything();return;}
  const desktop=innerWidth>=1024,panel=desktop&&document.body.dataset.panel==='open';
  geoMap.fitBounds([[geoBounds[0],geoBounds[1]],[geoBounds[2],geoBounds[3]]],{
    padding:{top:document.querySelector('.map-tools').getBoundingClientRect().height+24,bottom:110,left:panel?$('details-panel').getBoundingClientRect().right+24:24,right:72},duration:0,maxZoom:14
  });
  for(const id of Object.keys(places))$('place-'+id).setAttribute('aria-pressed','false');
  updateZoomButtons();scheduleDraw();
}

// Whole-Earth atlas pages from the hourly runs' ledger: the overview line, and the pages on the map.
let atlasProgress=null,atlasProgressTimer=0;
const ATLAS_PROGRESS_MS=10*60*1000;
// Built with the current trees and colour: green. Built without them (atlas-versions.mjs): amber, as Chicago's
// lower detail level. Being built: gray.
const pageFill=()=>['match',['get','state'],'building',color('gray'),'basic',color('amber'),color('green')];
function drawAtlasPages(){
  if(!geoMap||!atlasProgress)return;
  if(!geoMap.isStyleLoaded()){geoMap.once('idle',drawAtlasPages);return;}
  const source=geoMap.getSource('atlas-pages');
  if(source){source.setData(atlasProgress.pages);return;}
  const labels=geoMap.getStyle().layers.find(layer=>layer.type==='symbol')?.id;
  const fill=pageFill();
  geoMap.addSource('atlas-pages',{type:'geojson',data:atlasProgress.pages});
  // Like Chicago's cells: one flat tint, no outlines or seams. The basemap's water is drawn again over it, so
  // sea and lakes inside a page stay water without reading any page's 512 m tile plan.
  // Under Chicago's cells (its lake cells are built blocks, not basemap water), above the rest of the basemap.
  const below=geoMap.getStyle().layers.find(layer=>imageIds.includes(layer.id)||layer.id==='cells-fill')?.id||labels;
  geoMap.addLayer({id:'atlas-pages-fill',type:'fill',source:'atlas-pages',paint:{'fill-color':fill,'fill-opacity':['interpolate',['linear'],['zoom'],8,.6,13,.3],'fill-antialias':false}},below);  // streets stay readable zoomed in
  const water=geoMap.getStyle().layers.find(layer=>layer.id==='water');
  if(water)geoMap.addLayer({...water,id:'atlas-water'},below);
  geoMap.addLayer({id:'atlas-pages-line',type:'line',source:'atlas-pages',paint:{'line-color':fill,'line-width':2,'line-opacity':['interpolate',['linear'],['zoom'],4,1,6,0,9,0,10,.8]}},below);  // a dot zoomed out; the built area's edge zoomed in
  geoMap.addSource('loose-tiles',{type:'geojson',data:{type:'FeatureCollection',features:[]}});
  geoMap.addLayer({id:'loose-tiles-fill',type:'fill',source:'loose-tiles',paint:{'fill-color':fill,'fill-opacity':.45,'fill-antialias':false}},below);
  geoMap.on('moveend',drawLooseTiles);drawLooseTiles();
}
// Tiles on pages the runner's ledger does not list yet (built by visitors, like downtown Detroit's), drawn tile by
// tile once zoomed in, each green or amber by the layers its tile.json declares.
let looseShown=false;
const loosePages=new Map(),LOOSE_ZOOM=10,LOOSE_TILE_READS=150;
function loosePage(located){
  if(!loosePages.has(located.id))loosePages.set(located.id,(async()=>{
    const plan=await atlasData.json(`${located.root}/plan.json`);
    if(!plan)return [];
    const names=[...await atlasData.tileFolders(located.root)],stalePlan=staleParts(plan.data).length>0;
    const states=await Promise.all(names.map((id,i)=>stalePlan||i>=LOOSE_TILE_READS?'basic'
      :atlasData.json(`${located.root}/${id}/tile.json`).then(tile=>staleParts(tile?.data?.layers).length?'basic':'built',()=>'basic')));
    return names.map((id,i)=>{const [tx,tz]=id.split('_').map(Number);
      return {...targetOutline({...located,tile:{tx,tz}}),properties:{id,state:states[i]}};});
  })().catch(()=>{loosePages.delete(located.id);return [];}));
  return loosePages.get(located.id);
}
async function drawLooseTiles(){
  const source=geoMap?.getSource('loose-tiles');
  if(!source||!atlasProgress||geoMap.getZoom()<LOOSE_ZOOM)return;
  const listed=new Set(atlasProgress.pages.features.map(f=>f.properties.id)),seen=new Map(),{width,height}=geoMap.getCanvas().getBoundingClientRect();
  for(let i=0;i<=4;i++)for(let j=0;j<=4;j++){
    const {lng,lat}=geoMap.unproject([width*i/4,height*j/4]),at=locate(lng,lat);
    if(!at.polar&&!listed.has(at.id))seen.set(at.id,at);
  }
  const features=(await Promise.all([...seen.values()].map(loosePage))).flat();
  if(features.length||looseShown)source.setData({type:'FeatureCollection',features});
  looseShown=features.length>0;
  $('legend-atlas-basic').hidden=!features.some(f=>f.properties.state==='basic')&&!atlasProgress.pages.features.some(f=>f.properties.state==='basic');
}
// The map opens on everything built (Chicago and the whole-Earth pages) until the visitor moves it.
let mapMoved=false;
function fitEverything(force=false){
  const box=atlasProgress&&extent(atlasProgress.pages);
  if(!geoMap||!box||(mapMoved&&!force))return;
  const all=geoBounds?[[Math.min(box[0][0],geoBounds[0]),Math.min(box[0][1],geoBounds[1])],[Math.max(box[1][0],geoBounds[2]),Math.max(box[1][1],geoBounds[3])]]:box;
  geoMap.fitBounds(all,{padding:48,maxZoom:9,duration:0});
}
async function refreshAtlasProgress(){
  clearTimeout(atlasProgressTimer);
  try{
    atlasProgress=await loadProgress();
    $('atlas-progress').textContent=sentence(atlasProgress.summary);
    $('atlas-show').hidden=!atlasProgress.pages.features.length;
    $('legend-atlas').hidden=!atlasProgress.pages.features.length;
    $('legend-atlas-basic').hidden=!atlasProgress.pages.features.some(f=>f.properties.state==='basic');
    const first=!geoMap?.getSource('atlas-pages');
    drawAtlasPages();
    if(first&&!new URLSearchParams(location.search).size)fitEverything();
  }catch{
    if(!atlasProgress)$('atlas-progress').textContent='Whole-Earth progress could not be read just now.';
  }
  atlasProgressTimer=setTimeout(()=>{if(document.visibilityState==='visible')refreshAtlasProgress();else document.addEventListener('visibilitychange',refreshAtlasProgress,{once:true});},ATLAS_PROGRESS_MS);
}
// Outside the Chicago map its layer tabs and counts mean nothing: only built and building pages show.
function markAway(){
  if(!geoMap||!geoBounds)return;
  const {lng,lat}=geoMap.getCenter();
  document.body.dataset.away=String(geoMap.getZoom()>7&&!(lng>=geoBounds[0]&&lng<=geoBounds[2]&&lat>=geoBounds[1]&&lat<=geoBounds[3]));
}
// A whole-Earth page under the pointer, from the drawn atlas layer.
function atlasPageAt(point){
  if(!geoMap||!atlasProgress)return false;
  const {lng,lat}=geoMap.unproject(point);
  return atlasProgress.pages.features.some(f=>{const [[w,s],,[e,n]]=f.geometry.coordinates[0];return lng>=w&&lng<=e&&lat>=s&&lat<=n;});
}
// A click on a whole-Earth page answers like a search for that spot: the tile there, in 3D.
function openAtlasTile({lng,lat}){return answerAt(lng,lat,`${lat.toFixed(4)}, ${lng.toFixed(4)}`,++searchToken);}
// Search and map clicks answer a whole-Earth spot the same way: what is there, and a built tile in 3D.
async function answerAt(lng,lat,name,token){
  showResult(name+': checking the whole-Earth atlas…');
  try{
    const result=await lookupTile(lng,lat,atlasData);
    if(token!==searchToken)return;
    if(geographic())clearSelection();
    if(result.status!=='published'&&result.located?.tile&&sentRecently(result.located)){showResult(`${name} is being added. It joins the map within the hour.`);showTarget(result.located);return;}
    showResult(describe(result,name),result.href||null,buildable(result)?{located:result.located,name,status:result.status,lonlat:[lng,lat],result}:null);
    if(['published','outdated'].includes(result.status))previewAtlasTile(result,lng,lat,name);
  }catch(error){if(token===searchToken)showResult(error.message);}
}
// Tiles this browser sent to be added: coming back before they land says so instead of offering the build again.
const SENT_KEY='earthcraft-sent',SENT_MS=3*3600e3;
const sentKey=located=>`${located.id}/${located.tile.id}`;
function sentTiles(){try{return JSON.parse(localStorage.getItem(SENT_KEY))||{};}catch{return {};}}
function sentRecently(located){return Date.now()-(sentTiles()[sentKey(located)]||0)<SENT_MS;}
function rememberSent(located){
  const all=Object.fromEntries(Object.entries(sentTiles()).filter(([,at])=>Date.now()-at<SENT_MS));
  all[sentKey(located)]=Date.now();
  try{localStorage.setItem(SENT_KEY,JSON.stringify(all));}catch{}
}
// A built whole-Earth tile in the details panel: its facts and a 3D preview, as a Chicago cell gets.
function previewAtlasTile(result,lng,lat,name){
  const {located,repo}=result,token=++cellToken;
  selectedIndex=null;
  $('selection-title').textContent=name;
  const details=$('selection-details');details.replaceChildren();
  const detail=result.full?'Full quality':result.stale?.length?'Basic, no '+lacking(result.stale).join(' or '):'Basic';
  for(const [label,value] of [['Size','512 × 512 m'],['Location',lat.toFixed(4)+'°, '+lng.toFixed(4)+'°'],['Detail',detail]]){
    const item=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=label;dd.textContent=value;item.append(dt,dd);details.append(item);
  }
  details.hidden=false;$('cell').hidden=true;$('clear-selection').hidden=false;
  $('cell-blocks').href=result.href;$('cell-actions').hidden=false;document.querySelector('.viewer-link').href=result.href;
  const full=$('full-build');full.hidden=!fullBuildable(result);full.disabled=false;full.textContent='Build in full quality';
  full.onclick=async()=>{
    full.disabled=true;full.textContent='Asking…';
    const sent=await requestBuild({page:located.id,tile:located.tile.id,quality:'full'}).catch(error=>({status:'refused',error:error.message}));
    full.textContent=sent.status==='building'?'Full quality on its way':sent.error||'Not available here.';
  };
  setPanel(true,'cell');
  // The whole tile, as the viewer link opens it.
  drawCell(token,{area:[located.tile.tx*512,located.tile.tz*512,512],base:resolveUrl(repo,`${located.root}/${located.tile.id}/region/`),layout:'flat-auto'});
}
// The details panel's 3D view of a cell or tile (area), or of the blocks around x/z. window.__earthcraftPreview reports each outcome (as
// blocks.html reports window.__earthcraftRender) so browser checks can tell a drawn view from a blank one.
let cellPreview=null,cellToken=0;
function showCell(canvas,options){
  cellPreview??=import('./cell-preview.mjs?v=area-1');
  return cellPreview.then(module=>module.showCell(canvas,{radius:2,...options}));
}
function drawCell(token,options,empty='No blocks stored here.'){
  const view=$('cell-view'),status=$('cell-view-status'),report=result=>{window.__earthcraftPreview={...result,x:options.x,z:options.z,area:options.area||null,base:options.base||null};};
  view.hidden=false;view.dataset.state='loading';status.textContent='Loading blocks…';report({status:'loading'});
  showCell($('cell-canvas'),options).then(result=>{
    if(token!==cellToken||result.status==='aborted')return;
    view.dataset.state=result.status;report(result);
    status.textContent=result.status==='empty'?empty:'';
  }).catch(error=>{
    if(token!==cellToken)return;console.warn(error);
    view.dataset.state='error';report({status:'error',error:String(error?.message||error)});
    status.textContent='The 3D view could not be drawn here. Use Open in 3D viewer.';
  });
}
function showAtlasPages(){
  const box=atlasProgress&&extent(atlasProgress.pages);
  if(!geoMap||!box)return;
  geoMap.fitBounds(box,{padding:48,maxZoom:9,duration:0});
}

async function initializeBasemap(){
  try{
    // Loaded after the map data has been requested (index.html modulepreloads it), not before.
    const styleRequest=fetch('https://tiles.openfreemap.org/styles/positron',{signal:AbortSignal.timeout(10000),credentials:'omit'});
    const maplibre=await import('./assets/vendor/maplibre/maplibre-gl.mjs');
    maplibre.setWorkerUrl(new URL('./assets/vendor/maplibre/maplibre-gl-worker.mjs',import.meta.url).href);
    maplibre.setWorkerCount(1);
    geoMap=new maplibre.Map({container:'basemap',style:{version:8,sources:{},layers:[{id:'background',type:'background',paint:{'background-color':'#ecebe3'}}]},center:places.chicago.coordinates,zoom:10.5,minZoom:2,maxZoom:18,attributionControl:false,dragRotate:false,pitchWithRotate:false,touchPitch:false,renderWorldCopies:false});
    geoMap.keyboard.disable();geoMap.touchZoomRotate.disableRotation();
    if(atlas)renderAtlas();  // the data usually arrives first now: place it on the map
    geoMap.getCanvas().tabIndex=-1;geoMap.getCanvas().setAttribute('aria-hidden','true');
    geoMap.on('move',()=>{scheduleDraw();updateZoomButtons();});
    geoMap.on('style.load',()=>{cellLayerKey='';scheduleDraw();drawAtlasPages();});
    geoMap.on('movestart',()=>{document.body.dataset.camera='moving';});
    // Idle means the cells are drawn too: the cell source is added a frame after the style
    // and tiled in a worker, and MapLibre fires another idle once it has loaded.
    geoMap.on('idle',()=>{
      if(geographic()&&!(atlas?.image?cellLayerKey:geoMap.getSource('cells')&&geoMap.isSourceLoaded('cells'))){scheduleDraw();return;}
      document.body.dataset.camera='idle';
    });
    geoMap.on('movestart',event=>{if(event.originalEvent)mapMoved=true;});
    geoMap.on('click',event=>{
      if(!geographic())return;
      const cell=cellAtLocation(event.lngLat);
      if(cell){selectIndex(cell.index);return;}
      void openAtlasTile(event.lngLat);
    });
    geoMap.on('mousemove',event=>{
      if(!geographic())return;
      const cell=cellAtLocation(event.lngLat),index=cell?.index??null;
      geoMap.getCanvas().style.cursor=cell||atlasPageAt(event.point)?'pointer':'';
      if(index!==hoverIndex){hoverIndex=index;scheduleDraw();}
    });
    geoMap.on('moveend',()=>{if(document.body.dataset.section==='browse')cellBrowser?.refresh();markAway();});
    geoMap.on('mouseout',()=>{hoverIndex=null;scheduleDraw();});
    geoMap.on('error',()=>{
      document.body.dataset.basemap='unavailable';
      $('basemap-state').hidden=false;
      $('basemap-state').textContent='Street map unavailable. Build cells are still shown.';
    });
    const response=await styleRequest;
    if(!response.ok)throw Error('Basemap unavailable');
    const style=await response.json();
    // MapLibre's style API takes RGB colors; keep geography quiet under build cells.
    for(const layer of style.layers){
      if(layer.type==='background')layer.paint['background-color']='#ecebe3';
      if(layer.id==='water')layer.paint['fill-color']='#c9dce1';
      if(layer.type==='symbol'&&layer.layout?.['text-field']){
        layer.paint={...layer.paint,'text-color':layer.id.startsWith('place_')?'#414d47':'#617069','text-halo-color':'#f6f3eb','text-halo-width':1};
      }
    }
    // A full swap, never a diff: a diff drops the build layers without firing style.load, which re-adds them.
    geoMap.setStyle(style,{diff:false});
    geoMap.once('idle',()=>{
      document.body.dataset.basemap='ready';$('basemap-state').hidden=true;
      $('map-attribution').hidden=!geographic();scheduleDraw();
    });
  }catch{
    document.body.dataset.basemap='unavailable';
    if(atlas&&!geoMap)renderAtlas();  // no map library: fall back to the flat grid
    $('basemap-state').hidden=false;
    $('basemap-state').textContent=geoMap?'Street map unavailable. Build cells are still shown.':'Street map unavailable. Showing the generation grid.';
  }
}

function cellAtLocation({lng,lat}){
  if(atlas?.image){
    const [x,z]=atlas.forward(lng,lat),a=atlas.area,size=a.cell_size_blocks;
    const column=Math.floor((x-a.left_block)/size),row=Math.floor((z-a.top_block)/size);
    if(column<0||row<0||column>=a.width_cells||row>=a.height_cells)return null;
    const index=row*a.width_cells+column;
    return atlas.cells[index]>=0?{index}:null;
  }
  return (geoBuckets.get(bucketKey(lng,lat))||[]).find(({bounds:[west,south,east,north],corners})=>{
    if(lng<west||lng>east||lat<south||lat>north)return false;
    let inside=false;
    for(let i=0,j=3;i<4;j=i++){
      const a=corners[i],b=corners[j];
      if((a[1]>lat)!==(b[1]>lat)&&lng<(b[0]-a[0])*(lat-a[1])/(b[1]-a[1])+a[0])inside=!inside;
    }
    return inside;
  });
}

// Cells are a GPU fill layer under the map labels: MapLibre tiles and pans 100k+ polygons
// smoothly, where redrawing them on a canvas every frame took ~200 ms. Neighbouring cells
// share exact corners, so translucent fills meet without seams. The canvas above the map
// only outlines the hovered and selected cells.
let cellLayerKey='';
function cellStyle(index,colors,water){
  const state=atlas.image?snapshot?.generated_world?.cell_defaults?.appearance_state:atlas.record(index)?.appearance_state;
  const complete=state==='complete'||state==='verified';
  const code=mapLayer==='appearance'?(complete?2:1):atlas.cells[index];
  const level=mapLayer==='detail'?detailLevel(index):null;
  const fill=mapLayer==='detail'?detailColor(level):mapLayer==='build'&&code===2&&isLake(index)?water:colors[code]||colors[0];
  const alpha=mapLayer==='detail'?(level==='queued'?.2:level?.6:isLake(index)?0:.12):mapLayer==='appearance'?(complete?.8:.16):.28;
  return {f:fill,a:alpha,s:mapLayer==='detail'?fill:colors[code]||colors[0]};
}
// The default map draws cells as canvases, one pixel per cell, 64 x 64 cells per image placed
// by its exact corners (under 5 m off anywhere inside). That replaces 300k+ polygons: no
// GeoJSON to build or tile, and the map is ready in a fraction of the time.
const IMAGE_CELLS=64;
let imageIds=[];
const rgbCache=new Map();
function rgb(value){
  if(!rgbCache.has(value)){
    const ctx=document.createElement('canvas').getContext('2d');ctx.fillStyle=value;
    const hex=ctx.fillStyle,match=/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
    rgbCache.set(value,match?match.slice(1).map(v=>parseInt(v,16)):[128,128,128]);
  }
  return rgbCache.get(value);
}
function syncImageLayer(){
  const colors=palette(),water=color('water');
  const key=['image',geoSignature,mapLayer,detail?detail.computed_utc||1:0,live()?1:0,colors.join(),water].join('|');
  if(key===cellLayerKey&&imageIds.every(id=>geoMap.getSource(id)))return;
  for(const id of imageIds){if(geoMap.getLayer(id))geoMap.removeLayer(id);if(geoMap.getSource(id))geoMap.removeSource(id);}
  imageIds=[];
  const labels=geoMap.getStyle().layers.find(layer=>layer.type==='symbol')?.id;
  // A style swap (background -> street map) drops sources; re-add the canvases already drawn.
  if(imageCache?.key!==key)imageCache={key,items:buildCellCanvases(colors,water)};
  for(const {id,canvas,coordinates} of imageCache.items){
    geoMap.addSource(id,{type:'canvas',canvas,animate:false,coordinates});
    geoMap.addLayer({id,type:'raster',source:id,paint:{'raster-resampling':'nearest','raster-fade-duration':0}},labels);
    imageIds.push(id);
  }
  cellLayerKey=key;
}
let imageCache=null;
function buildCellCanvases(colors,water){
  const items=[];
  const {left_block:left,top_block:top,width_cells:width,height_cells:height,cell_size_blocks:size}=atlas.area;
  for(let row0=0;row0<height;row0+=IMAGE_CELLS)for(let column0=0;column0<width;column0+=IMAGE_CELLS){
    const w=Math.min(IMAGE_CELLS,width-column0),h=Math.min(IMAGE_CELLS,height-row0),image=new ImageData(w,h);
    let any=false;
    for(let r=0;r<h;r++)for(let c=0;c<w;c++){
      const index=(row0+r)*width+column0+c;
      if(atlas.cells[index]<0)continue;
      any=true;
      const style=cellStyle(index,colors,water),[R,G,B]=rgb(style.f),o=(r*w+c)*4;
      image.data[o]=R;image.data[o+1]=G;image.data[o+2]=B;image.data[o+3]=Math.round(style.a*255);
    }
    if(!any)continue;
    // A canvas source: MapLibre reads the pixels directly (no URL to fetch, nothing for a CSP to block).
    const canvas=Object.assign(document.createElement('canvas'),{width:w,height:h});canvas.getContext('2d').putImageData(image,0,0);
    const x0=left+column0*size,z0=top+row0*size,x1=x0+w*size,z1=z0+h*size,id=`cells-${row0}-${column0}`;
    items.push({id,canvas,coordinates:[atlas.place(x0,z0),atlas.place(x1,z0),atlas.place(x1,z1),atlas.place(x0,z1)]});
  }
  return items;
}
// Cell outlines once a cell is wider than ~10 px, for the cells on screen only.
function drawOutlines(ctx,cssWidth,cssHeight){
  if(geoMap.getZoom()<12.3)return;
  const a=atlas.area,size=a.cell_size_blocks,colors=palette(),water=color('water');
  const view=[[0,0],[cssWidth,0],[cssWidth,cssHeight],[0,cssHeight]].map(p=>{const ll=geoMap.unproject(p);return atlas.forward(ll.lng,ll.lat);});
  const c0=Math.max(0,Math.floor((Math.min(...view.map(p=>p[0]))-a.left_block)/size)),c1=Math.min(a.width_cells-1,Math.floor((Math.max(...view.map(p=>p[0]))-a.left_block)/size));
  const r0=Math.max(0,Math.floor((Math.min(...view.map(p=>p[1]))-a.top_block)/size)),r1=Math.min(a.height_cells-1,Math.floor((Math.max(...view.map(p=>p[1]))-a.top_block)/size));
  if(c1<c0||r1<r0||(c1-c0+1)*(r1-r0+1)>12000)return;
  const nx=c1-c0+2,points=new Float32Array(nx*(r1-r0+2)*2);
  for(let r=r0;r<=r1+1;r++)for(let c=c0;c<=c1+1;c++){
    const p=geoMap.project(atlas.place(a.left_block+c*size,a.top_block+r*size)),o=((r-r0)*nx+c-c0)*2;points[o]=p.x;points[o+1]=p.y;
  }
  const paths=new Map();
  for(let r=r0;r<=r1;r++)for(let c=c0;c<=c1;c++){
    const index=r*a.width_cells+c;
    if(atlas.cells[index]<0)continue;
    const stroke=cellStyle(index,colors,water).s;
    if(!paths.has(stroke))paths.set(stroke,new Path2D());
    const path=paths.get(stroke),v=k=>[points[k*2],points[k*2+1]],i=(r-r0)*nx+c-c0;
    path.moveTo(...v(i));path.lineTo(...v(i+1));path.lineTo(...v(i+1+nx));path.lineTo(...v(i+nx));path.closePath();
  }
  ctx.save();ctx.globalAlpha=mapLayer==='appearance'?.25:.42;ctx.lineWidth=.6;
  for(const [stroke,path] of paths){ctx.strokeStyle=stroke;ctx.stroke(path);}
  ctx.restore();
}
function syncCellLayer(){
  if(!geoMap?.isStyleLoaded())return;
  if(atlas.image){syncImageLayer();return;}
  const colors=palette(),water=color('water');
  const key=[geoSignature,geoCells.length,mapLayer,detail?detail.computed_utc||1:0,live()?1:0,colors.join(),water].join('|');
  const source=geoMap.getSource('cells');
  if(key===cellLayerKey&&source)return;
  const data={type:'FeatureCollection',features:geoCells.map(cell=>({type:'Feature',id:cell.index,
    properties:cellStyle(cell.index,colors,water),geometry:{type:'Polygon',coordinates:[[...cell.corners,cell.corners[0]]]}}))};
  if(source)source.setData(data);
  else{
    geoMap.addSource('cells',{type:'geojson',data,tolerance:0,buffer:0});
    const labels=geoMap.getStyle().layers.find(layer=>layer.type==='symbol')?.id;
    geoMap.addLayer({id:'cells-fill',type:'fill',source:'cells',paint:{'fill-color':['get','f'],'fill-opacity':['get','a'],'fill-antialias':false}},labels);
    // Outlines once a 256 m cell is wider than ~5 px.
    geoMap.addLayer({id:'cells-line',type:'line',source:'cells',minzoom:11.2,paint:{'line-color':['get','s'],'line-width':.6}},labels);
  }
  geoMap.setPaintProperty('cells-line','line-opacity',mapLayer==='appearance'?.25:.42);
  cellLayerKey=key;
}

function drawGeography(ctx,cssWidth,cssHeight){
  syncCellLayer();
  if(atlas.image)drawOutlines(ctx,cssWidth,cssHeight);
  for(const [index,strong] of [[hoverIndex,false],[selectedIndex,true]]){
    const corners=index===null?null:atlas.image?atlas.record(index)?.corners_lonlat:geoCellIndex.get(index)?.corners;
    if(!corners)continue;
    const points=corners.map(p=>geoMap.project(p));
    ctx.strokeStyle=color(strong?'ink':'green');ctx.lineWidth=strong?2.5:1.5;
    ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(p.x,p.y):ctx.moveTo(p.x,p.y));ctx.closePath();ctx.stroke();
  }
  const a=geoMap.unproject([cssWidth/2,cssHeight/2]),b=geoMap.unproject([cssWidth/2+68,cssHeight/2]);
  $('map-scale').textContent=distanceLabel(Math.round(a.distanceTo(b)));
}

function setLayer(layer){
  mapLayer=layer;
  for(const name of ['build','appearance','detail'])$('layer-'+name).setAttribute('aria-pressed',String(layer===name));
  if(atlas){renderLegend(atlas.source==='published',atlas.counts,atlas.area.id==='live');drawAtlas();}
  if(layer==='appearance'&&atlas?.source==='published'){
    const complete=atlas.appearance_done;
    setMapMessage(number(complete)+' cells with surface detail · '+number(atlas.area.tiles)+' in total');
  }else if(layer==='detail'&&atlas?.source==='published'){
    setMapMessage(live()?'Chicago tiles by detail':hasDetail()?'Detail level of each 512 m tile':'Detail levels are not available yet');
  }else if(atlas)renderAtlas();
}

function goToPlace(id){
  if(!geographic())return;
  const place=places[id];$('places-menu').open=false;
  for(const name of Object.keys(places))$('place-'+name).setAttribute('aria-pressed',String(name===id));
  geoMap.easeTo({center:place.coordinates,zoom:13,duration:0});
  const cell=cellAtLocation({lng:place.coordinates[0],lat:place.coordinates[1]});
  if(cell){showResult('');selectIndex(cell.index);setMapMessage(place.name+' · cell '+atlas.id(cell.index));}
  else{clearSelection();answerAt(...place.coordinates,place.name,++searchToken);}
}

// Named places (OpenStreetMap, ODbL) load on first use; matching stays in the browser.
let placeNames=null;
function loadPlaces(){
  placeNames??=fetch('./places.json?v=places-1',{signal:AbortSignal.timeout(15000)})
    .then(response=>{if(!response.ok)throw Error('Place names could not be loaded.');return response.json();})
    .then(placeIndex).catch(error=>{placeNames=null;throw error;});
  return placeNames;
}
const geocode=geocoder(),atlasData=atlasReader();
// Coordinates and Chicago place names answer at once; anything else goes to Nominatim, with the
// local names as the fallback when Nominatim has no answer or is unreachable.
async function findLocation(query){
  const coordinates=parseCoordinates(query);
  if(coordinates)return coordinates;
  if(!query.trim())throw new Error('Enter a place, an address or latitude, longitude.');
  const key=fold(query);
  if(Object.hasOwn(places,key))return places[key];
  let found=null,failure=null;
  try{found=await geocode(query);}catch(error){if(!(error instanceof GeocodeError))throw error;failure=error;}
  if(found)return found;
  const [best]=searchPlaces(query,await loadPlaces().catch(()=>[]),1);
  if(best)return best;
  throw failure||new Error('No place called “'+query.trim()+'” was found.');
}
const shortName=name=>String(name).split(',').map(part=>part.trim()).filter(part=>part&&!/^\d[\w-]*$/.test(part)).slice(0,2).join(', ');  // no house numbers
function showResult(text,href=null,build=null){
  $('search-status').textContent=build?'':text;  // the build card says it in plain words
  const link=$('search-open');
  link.hidden=!href;
  if(href)link.href=href;
  if(build)openBuildCard(build);else if(!building)closeBuildCard();
}
// A place nobody has built yet: a card over the map offers to build it here, in this browser, and
// walks through mapping the area (new regions only) and building the blocks for a preview only this visitor sees;
// adding it to the world is a separate choice (requestBuild), which sends the tile's name, never its blocks.
let pendingBuild=null,building=false,builtTile=null;
function targetOutline(located){
  const inverse=pageInverse(located.page),w=located.envelope.west+located.tile.tx*512,n=located.envelope.north-located.tile.tz*512;
  return {type:'Feature',properties:{},geometry:{type:'Polygon',coordinates:[[inverse(w,n),inverse(w+512,n),inverse(w+512,n-512),inverse(w,n-512),inverse(w,n)]]}};
}
// The tile being built, or with ids the whole set going in with it (its decoys and further batches).
function showTarget(located,ids=[]){
  if(!geoMap?.isStyleLoaded())return;
  const tiles=!located?[]:ids.length?[...new Set(ids)].map(id=>{const [tx,tz]=id.split('_').map(Number);return {tx,tz};}):[located.tile];
  const data={type:'FeatureCollection',features:tiles.map(tile=>targetOutline({...located,tile}))};
  if(geoMap.getSource('build-target')){geoMap.getSource('build-target').setData(data);return;}
  geoMap.addSource('build-target',{type:'geojson',data});
  geoMap.addLayer({id:'build-target-fill',type:'fill',source:'build-target',paint:{'fill-color':color('amber'),'fill-opacity':.18}});
  geoMap.addLayer({id:'build-target-line',type:'line',source:'build-target',paint:{'line-color':color('amber'),'line-width':2.5,'line-dasharray':[2,1]}});
}
function openBuildCard(build){
  if(building)return;
  pendingBuild=build;
  const {name,status,located}=build;
  const outdated=status==='outdated';
  $('build-title').textContent=name;
  $('build-lede').textContent=outdated?`Built without ${lacking(build.result.stale).join(' or ')}. Your browser can rebuild it with them.`
    :'Not built yet. Your browser can build it now.';
  $('build-steps').replaceChildren();$('build-result').hidden=true;$('build-start').hidden=false;$('build-start').disabled=false;$('build-start').textContent=outdated?'Rebuild it':'Build it';builtTile=null;
  $('build-card').hidden=false;
  showTarget(located);
  if(geoMap&&located){const [lng,lat]=build.lonlat;mapMoved=true;geoMap.easeTo({center:[lng,lat],zoom:Math.max(geoMap.getZoom(),13),duration:300});}
}
function closeBuildCard(){if(building)return;pendingBuild=null;$('build-card').hidden=true;showTarget(null);}
function buildSteps(names){
  const list=$('build-steps');list.replaceChildren(...names.map(name=>{const li=document.createElement('li');li.textContent=name;li.append(document.createElement('small'));return li;}));
  return (index,state,note='')=>{const li=list.children[index];if(!li)return;li.dataset.state=state;li.querySelector('small').textContent=note;};
}
// A ticking clock on a long step, so a wait never looks frozen.
function ticking(update){
  const start=Date.now(),tick=()=>{const s=Math.floor((Date.now()-start)/1000);update(`${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`);};
  tick();const timer=setInterval(tick,1000);return ()=>clearInterval(timer);
}
$('build-close').onclick=closeBuildCard;
$('build-start').onclick=async()=>{
  if(!pendingBuild||building)return;
  let {located,name,status,lonlat,result:found}=pendingBuild;
  building=true;builtTile=null;$('build-start').hidden=true;$('build-close').disabled=true;$('build-result').hidden=true;
  const planFirst=needsPlan(found)||status==='unplanned';
  const names=planFirst?['Map the area','Build the blocks']:['Build the blocks'];
  const step=buildSteps(names);let at=0,stop=()=>{};
  $('build-lede').textContent='Keep this tab open.';
  try{
    if(planFirst){
      // Mapping runs on our runner, usually a few minutes; the clock shows it is still going.
      stop=ticking(time=>step(0,'active',`Roads, buildings and terrain · ${time}`));
      await requestPlan({page:located.id,lonlat});
      const until=Date.now()+PLAN_WAIT_MS;let result;
      do{await new Promise(resolve=>setTimeout(resolve,PLAN_POLL_MS));result=await lookupTile(lonlat[0],lonlat[1],atlasData);}
      while(needsPlan(result)&&Date.now()<until);
      stop();
      if(needsPlan(result))throw Error('Mapping is taking longer than usual. Try again later.');
      if(!buildable(result))throw Error(describe(result,name));
      located=result.located;step(0,'done');at=1;
    }
    step(at,'active','Starting…');
    const built=await buildTile({page:located.id,tile:located.tile.id},text=>step(at,'active',text));
    step(at,'done',`${number(built.summary.chunks)} chunks`);
    builtTile={located,name,simple:isSimple(built.files)};
    $('build-title').textContent=name;
    $('build-lede').textContent='Only you can see this.';
    $('build-privacy').textContent=`Adding it publishes it with ${builtTile.simple?SIMPLE_DECOYS:DECOYS} random tiles from across this area, so it cannot be traced to you.`;
    $('build-send').hidden=false;$('build-send').disabled=false;$('build-more').hidden=true;$('build-result').hidden=false;
    // The whole tile, the same square the map outlines.
    showCell($('build-preview'),{area:[located.tile.tx*512,located.tile.tz*512,512],...localSource(built.files)}).catch(error=>console.warn(error));
  }catch(error){step(at,'failed',error.message);$('build-lede').textContent='';$('build-start').hidden=false;$('build-start').textContent='Try again';}
  finally{stop();building=false;$('build-close').disabled=false;}
};
$('build-send').onclick=async()=>{
  if(!builtTile||building)return;
  const {located,simple}=builtTile;
  building=true;$('build-send').disabled=true;$('build-close').disabled=true;
  try{
    const sent=await requestBuild({page:located.id,tile:located.tile.id,simple});
    if(sent.status!=='building')throw Error(sent.status==='not-configured'?'Adding tiles is not open yet.':sent.error);
    $('build-send').hidden=true;$('build-more').hidden=false;$('build-more').disabled=false;
    $('build-lede').textContent='Being added. It joins the map within the hour.';rememberSent(located);
    $('build-privacy').textContent=sent.tiles?`Built with ${sent.tiles-1} other tiles of this area.`:'';
    builtTile.ids=sent.ids;showTarget(located,builtTile.ids);
  }catch(error){$('build-privacy').textContent=error.message;$('build-send').disabled=false;}
  finally{building=false;$('build-close').disabled=false;}
};
// Another batch of random tiles of the same page: more of the area fills in, built by a runner, not this device.
$('build-more').onclick=async()=>{
  if(!builtTile||building)return;
  building=true;$('build-more').disabled=true;
  try{
    const sent=await requestBuild({page:builtTile.located.id,more:true});
    if(sent.status!=='building')throw Error(sent.status==='not-configured'?'Adding tiles is not open yet.':sent.error);
    builtTile.extra=(builtTile.extra||0)+(sent.tiles||0);
    builtTile.ids=[...(builtTile.ids||[]),...sent.ids];showTarget(builtTile.located,builtTile.ids);
    $('build-privacy').textContent=`${number(builtTile.extra)} more tiles of this area on their way.`;
    $('build-more').disabled=false;
  }catch(error){$('build-privacy').textContent=error.message;}
  finally{building=false;}
};
let suggestToken=0;
$('location-query').addEventListener('focus',()=>{loadPlaces().catch(()=>{});},{once:true});
$('location-query').addEventListener('input',async()=>{
  const token=++suggestToken,query=$('location-query').value;
  let matches=[];
  try{matches=parseCoordinates(query)?[]:searchPlaces(query,await loadPlaces());}catch{matches=[];}
  if(token!==suggestToken)return;
  $('place-suggestions').replaceChildren(...matches.map(place=>Object.assign(document.createElement('option'),{value:place.name})));
});
let searchToken=0;
$('location-search').onsubmit=async event=>{
  event.preventDefault();
  const token=++searchToken;
  showResult('Searching…');
  try{
    const location=await findLocation($('location-query').value);
    if(token!==searchToken)return;
    const [lng,lat]=location.coordinates;
    // The Chicago map first: a built cell there is selected on the map, as before.
    const cell=geographic()?cellAtLocation({lng,lat}):null;
    if(cell){
      mapMoved=true;geoMap.easeTo({center:location.coordinates,zoom:13,duration:0});
      selectIndex(cell.index);
      showResult('');
      return;
    }
    if(geoMap){mapMoved=true;geoMap.easeTo({center:[lng,lat],zoom:Math.max(geoMap.getZoom(),10),duration:0});}
    await answerAt(lng,lat,shortName(location.name),token);
  }catch(error){if(token===searchToken)showResult(error.message);}
};
function setMapMessage(message){$('mapnote').textContent=message;}
function countCells(counts={}){return Object.values(counts).reduce((total,value)=>total+Number(value||0),0);}

function stageCode(cell){
  if(cell.state==='failed')return 4;
  if(cell.state==='running'||cell.state==='leased')return 3;
  if(['generated','styled','verified'].includes(cell.state))return 2;
  if(cell.state==='sourced')return 1;
  return 0;
}

// The default map: cells and tiles from the bitmaps in progress/world.json, in typed arrays.
// A cell's record (centre, corners) is made only when something asks for it.
async function worldAtlas(data,status){
  const world=data.generated_world,size=Number(world.cell_size_m)||256,defaults=world.cell_defaults||{};
  const [cellBits,v2,lake,published,detailed,plan]=await Promise.all(
    [world.cells_bitmap,world.v2_bitmap,world.lake_bitmap,status?.published_tiles,status?.detailed_tiles,world.plan_bitmap].map(decodeBits));
  if(!cellBits||world.projection?.method!=='transverse_mercator_wgs84')return null;
  let left=cellBits.x0,top=cellBits.z0,right=left+cellBits.width,bottom=top+cellBits.height;
  for(const m of [plan])if(m){left=Math.min(left,2*m.x0);top=Math.min(top,2*m.z0);right=Math.max(right,2*(m.x0+m.width));bottom=Math.max(bottom,2*(m.z0+m.height));}
  if(published){left=Math.min(left,2*published.x0);top=Math.min(top,2*published.z0);right=Math.max(right,2*(published.x0+published.width));bottom=Math.max(bottom,2*(published.z0+published.height));}
  const width=right-left,height=bottom-top;
  if(width*height>16e6)throw Error('Published grid is too large for this atlas');
  const tl=left>>1,tt=top>>1,tw=((right+1)>>1)-tl,th=((bottom+1)>>1)-tt,tiles=new Uint8Array(tw*th);
  const tileAt=(x,z)=>(z-tt)*tw+x-tl;
  v2?.each((x,z)=>{tiles[tileAt(x,z)]|=T_V2;});
  lake?.each((x,z)=>{tiles[tileAt(x,z)]|=T_LAKE;});
  detailed?.each((x,z)=>{if(x>=tl&&z>=tt&&x<tl+tw&&z<tt+th)tiles[tileAt(x,z)]|=T_DET;});
  const cells=new Int8Array(width*height).fill(-1),code=stageCode(defaults);
  cellBits.each((x,z)=>{cells[(z-top)*width+x-left]=code;tiles[tileAt(x>>1,z>>1)]|=T_CELL;});
  // Planned tiles nobody has built yet are queued (code 0), so the build front reads as a queue.
  plan?.each((x,z)=>{
    const t=tileAt(x,z);tiles[t]|=T_PLAN;
    if(tiles[t]&(T_CELL|T_PUB|T_LAKE))return;
    for(const [dx,dz] of [[0,0],[1,0],[0,1],[1,1]]){const i=(2*z+dz-top)*width+2*x+dx-left;if(cells[i]<0)cells[i]=0;}
  });
  // Tiles published after the snapshot add their four cells.
  published?.each((x,z)=>{
    const t=tileAt(x,z);tiles[t]|=T_PUB|T_CELL;
    for(const [dx,dz] of [[0,0],[1,0],[0,1],[1,1]]){const i=(2*z+dz-top)*width+2*x+dx-left;if(cells[i]<=0)cells[i]=2;}
  });
  const counts={white:0,gray:0,green:0,active:0,failed:0};let total=0;
  for(const c of cells){if(c<=0){if(c===0)counts.white++;continue;}total++;if(c===0)counts.white++;else if(c===1)counts.gray++;else if(c===2)counts.green++;else if(c===3)counts.active++;else if(c===4)counts.failed++;}
  const place=frameInverse(world.projection),forward=frameForward(world.projection);
  const tileFlag=index=>{const x=left+index%width,z=top+Math.floor(index/width);return tiles[tileAt(x>>1,z>>1)]|0;};
  const appearanceDone=['complete','verified'].includes(defaults.appearance_state)?total:0;
  return {
    source:'published',image:true,live:Boolean(detailed),place,forward,tiles,tileFlag,
    isLake:index=>Boolean(tileFlag(index)&T_LAKE),
    id:index=>index>=0&&index<cells.length?`${left+index%width}_${top+Math.floor(index/width)}`:null,
    record(index){
      if(!(index>=0&&index<cells.length)||cells[index]<0)return null;
      const x=left+index%width,z=top+Math.floor(index/width),x0=x*size,z0=z*size;
      const [longitude,latitude]=place(x0+size/2,z0+size/2).map(v=>Math.round(v*1e6)/1e6);
      return {...defaults,id:`${x}_${z}`,x,z,lake:Boolean(tileFlag(index)&T_LAKE),longitude,latitude,
        corners_lonlat:[place(x0,z0),place(x0+size,z0),place(x0+size,z0+size),place(x0,z0+size)]};
    },
    area:{id:'world',label:'Chicago area',left_block:left*size,top_block:top*size,width_cells:width,height_cells:height,
      width_chunks:width*size/16,height_chunks:height*size/16,cell_size_blocks:size,cell_label:'generation cell',tiles:total},
    palette:['Queued','Data ready','Terrain & buildings built','Building','Needs review'],
    cells,counts,failed_tiles:counts.failed,appearance_done:appearanceDone,updated_utc:data.updated_utc,overlays:{}
  };
}

function publishedAtlas(data){
  const world=$('area').value==='world'?data.generated_world:null;
  const defaults=world?.cell_defaults||{};
  const size=Number(world?.cell_size_m)||256;
  // Dataset cells carry only their id; place them exactly from the frame's projection.
  const place=world?.projection?.method==='transverse_mercator_wgs84'?frameInverse(world.projection):null;
  const lake=new Set(world?.lake_tiles||[]);
  const rows=(world?.cells||data.cells||[]).map(cell=>{
    const id=String(cell.tile_id||String(cell.id||'').split('/').pop()||'');
    const match=id.match(/^(-?\d+)_(-?\d+)$/);
    if(!match)return null;
    const row={...defaults,...cell,id,x:Number(match[1]),z:Number(match[2])};
    if(lake.has(`${row.x>>1}_${row.z>>1}`))row.lake=true;
    if(place&&!Number.isFinite(row.latitude)){
      const x0=row.x*size,z0=row.z*size;
      [row.longitude,row.latitude]=place(x0+size/2,z0+size/2).map(v=>Math.round(v*1e6)/1e6);
      row.corners_lonlat=[place(x0,z0),place(x0+size,z0),place(x0+size,z0+size),place(x0,z0+size)];
    }
    return row;
  }).filter(Boolean);
  if(!rows.length)return null;
  const bounds=rows.reduce((box,row)=>({left:Math.min(box.left,row.x),top:Math.min(box.top,row.z),right:Math.max(box.right,row.x+1),bottom:Math.max(box.bottom,row.z+1)}),{left:Infinity,top:Infinity,right:-Infinity,bottom:-Infinity});
  const {left,top,right,bottom}=bounds;
  const width=right-left,height=bottom-top;
  if(!Number.isSafeInteger(width*height)||width*height>2000000)throw Error('Published grid is too large for this atlas');
  const cells=Array(width*height).fill(-1);
  const cellIds=Array(width*height).fill(null);
  const records=Array(width*height).fill(null);
  for(const row of rows){
    const index=(row.z-top)*width+row.x-left;
    cells[index]=stageCode(row);
    cellIds[index]=row.id;
    records[index]=row;
  }
  const counts={white:0,gray:0,green:0,active:0,failed:0};
  for(const code of cells){
    if(code===0)counts.white+=1;
    if(code===1)counts.gray+=1;
    if(code===2)counts.green+=1;
    if(code===3)counts.active+=1;
    if(code===4)counts.failed+=1;
  }
  const cellSize=Number(world?.cell_size_m||data.cell_grid?.cell_size_m)||256;
  const appearanceDone=records.filter(record=>['complete','verified'].includes(record?.appearance_state)).length;
  return {
    source:'published',id:index=>cellIds[index]??null,record:index=>records[index]??null,
    isLake:index=>records[index]?.lake===true,tileFlag:index=>records[index]?.lake?T_LAKE:0,appearance_done:appearanceDone,
    area:{
      id:world?'world':'published',label:'Chicago area',left_block:left*cellSize,top_block:top*cellSize,
      width_cells:width,height_cells:height,width_chunks:width*cellSize/16,height_chunks:height*cellSize/16,
      cell_size_blocks:cellSize,cell_label:'generation cell',tiles:rows.length
    },
    palette:['Queued','Data ready','Terrain & buildings built','Building','Needs review'],
    cells,cell_ids:cellIds,records,counts,failed_tiles:counts.failed,
    updated_utc:data.updated_utc,overlays:{}
  };
}

function renderSnapshot(){
  if(!snapshot)return;
  const rollup=snapshot.rollup||{},local=snapshot.local||{};
  if(snapshot.source==='public')$('area').value=atlas?.area.id==='world'?'world':'published';
  $('phase').textContent=snapshot.regions?.[0]?.label||'Chicago area';
  $('connection').textContent=snapshot.source==='local'?'Local build connected':'Published snapshot';
  document.body.dataset.feed=snapshot.source;
  $('updated').textContent=snapshot.updated_utc?(snapshot.source==='public'?'Snapshot published ':'Map updated ')+dateLabel(snapshot.updated_utc):'';
  $('rollup').textContent=stateLabel(rollup.state);
  $('geometry').textContent=countLabel(rollup.generated_tiles);
  $('sources').textContent=countLabel(local.source_tiles_complete);
  $('appearance').textContent=countLabel(local.stages?.appearance?.complete);
  const world=atlas?.area.id==='world'?snapshot.generated_world:null;
  if(world){
    $('phase').textContent='Chicago area';
    $('geometry').textContent=number(world.unique_cells);
    $('sources').textContent=number(world.scan_upgrade_parent_tiles);
    $('appearance').textContent=number(world.photo_colored_cells);
    $('rollup').textContent='Built';
  }
  $('geometry-label').textContent=world?'Cells built':'Terrain & buildings';
  $('sources-label').textContent=world?'Tiles with extra scan detail':'Data ready';
  $('appearance-label').textContent=world?'Cells with photo color':'Surface detail';
  $('record-note').textContent=world?'Saved-world footprint snapshot, separate from new AWS publications. Each cell is a '+number(world.cell_size_m||256)+' m square. Select one to see its blocks.':'Historical build record, separate from current AWS publications. Green cells have terrain and buildings.';
  $('auto-control').hidden=snapshot.source==='public';
  $('recovery').textContent=snapshot.source==='local'
    ?'Source files are reused between tiles. Interrupted work resumes from its last checkpoint.'
    :'';
  const stageNames={sources:'Map data',geometry:'Terrain & buildings',appearance:'Surface detail',game_verify:'Minecraft check'};
  $('log').textContent=Object.entries(local.stages||{}).map(([stage,counts])=>(stageNames[stage]||stateLabel(stage))+': '+(Object.entries(counts).map(([state,count])=>stateLabel(state)+' '+number(count)).join(', ')||'No jobs')).join('\n')||'No stage counts recorded';
  $('footer-state').textContent=new Date().toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
  $('warning').hidden=true;
}

function resizeCanvas(){
  if(!atlas)return;
  const canvas=$('map'),rect=canvas.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  canvas.width=Math.max(1,Math.round(rect.width*dpr));
  canvas.height=Math.max(1,Math.round(rect.height*dpr));
  if(geographic())geoMap.resize();
  drawAtlas();
}

function dateLabel(value){return new Date(value).toLocaleDateString(undefined,{day:'numeric',month:'short',year:'numeric'});}
function distanceLabel(blocks){return blocks>=1000?(blocks/1000).toFixed(1)+' km':number(blocks)+' m';}
function canvasPoint(blockX,blockZ){
  const {left,top,cell,cellSize,leftBlock,topBlock}=mapMetrics;
  return {x:left+(blockX-leftBlock)/cellSize*cell,y:top+(blockZ-topBlock)/cellSize*cell};
}

function drawAtlas(){
  if(!atlas)return;
  const canvas=$('map'),ctx=canvas.getContext('2d'),width=atlas.area.width_cells,height=atlas.area.height_cells;
  const cssWidth=canvas.clientWidth,cssHeight=canvas.clientHeight,dpr=window.devicePixelRatio||1;
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,cssWidth,cssHeight);
  if(geographic()){drawGeography(ctx,cssWidth,cssHeight);return;}
  // The map library is still loading: wait for it rather than flash the flat grid.
  if(atlas.image&&!geoMap&&document.body.dataset.basemap!=='unavailable')return;
  const margin=56,cell=Math.max(.05,Math.min((cssWidth-margin*2)/width,(cssHeight-margin*2)/height))*zoom;
  const mapWidth=cell*width,mapHeight=cell*height;
  const centerColumn=zoom>1&&selectedIndex!==null?selectedIndex%width+.5:width/2;
  const centerRow=zoom>1&&selectedIndex!==null?Math.floor(selectedIndex/width)+.5:height/2;
  const left=cssWidth/2-centerColumn*cell,top=cssHeight/2-centerRow*cell;
  mapMetrics={left,top,cell,width,height,cellSize:atlas.area.cell_size_blocks,leftBlock:atlas.area.left_block,topBlock:atlas.area.top_block};
  ctx.fillStyle=color('outside');
  ctx.fillRect(left,top,mapWidth,mapHeight);
  const colors=palette();
  for(let row=0;row<height;row++){
    for(let column=0;column<width;column++){
      let code=atlas.cells[row*width+column];
      if(code<0)continue;
      if(atlas.source==='published'&&mapLayer==='appearance')code=['complete','verified'].includes(atlas.record(row*width+column)?.appearance_state)?2:1;
      if(left+(column+1)*cell<0||left+column*cell>cssWidth||top+(row+1)*cell<0||top+row*cell>cssHeight)continue;
      ctx.fillStyle=atlas.source==='published'&&mapLayer==='detail'?detailColor(detailLevel(row*width+column)):colors[code]||colors[0];
      const gap=cell>=2?.5:0;
      ctx.fillRect(left+column*cell,top+row*cell,cell-gap,cell-gap);
    }
  }
  if(cell>=5){
    ctx.strokeStyle=color('line');
    ctx.globalAlpha=.3;
    ctx.lineWidth=1;
    ctx.beginPath();
    for(let column=0;column<=width;column++){
      const x=Math.round(left+column*cell)+.5;
      ctx.moveTo(x,top);
      ctx.lineTo(x,top+mapHeight);
    }
    for(let row=0;row<=height;row++){
      const y=Math.round(top+row*cell)+.5;
      ctx.moveTo(left,y);
      ctx.lineTo(left+mapWidth,y);
    }
    ctx.stroke();
    ctx.globalAlpha=1;
  }
  if(atlas.area.id==='queue'){
    ctx.fillStyle=color('amber');
    ctx.strokeStyle=color('amber');
    ctx.lineWidth=1;
    for(const tile of atlas.overlays?.installed?.tiles||[]){
      const a=canvasPoint(tile.x,tile.z),b=canvasPoint(tile.x+tile.size,tile.z+tile.size);
      ctx.globalAlpha=.2;
      ctx.fillRect(a.x,a.y,b.x-a.x,b.y-a.y);
      ctx.globalAlpha=1;
      ctx.strokeRect(a.x+.5,a.y+.5,b.x-a.x-1,b.y-a.y-1);
    }
    const extent=atlas.overlays?.installed;
    if(extent?.width_blocks){
      const a=canvasPoint(extent.left_block,extent.top_block),b=canvasPoint(extent.right_block,extent.bottom_block);
      ctx.strokeStyle=color('amber');
      ctx.lineWidth=2.5;
      ctx.strokeRect(a.x,a.y,b.x-a.x,b.y-a.y);
    }
  }
  const anchor=atlas.overlays?.anchor,point=anchor?canvasPoint(anchor.x,anchor.z):null;
  if(point&&point.x>=left&&point.x<=left+mapWidth&&point.y>=top&&point.y<=top+mapHeight){
    ctx.strokeStyle=color('ink');
    ctx.fillStyle=color('surface');
    ctx.lineWidth=1.5;
    ctx.beginPath();
    ctx.arc(point.x,point.y,5,0,Math.PI*2);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(point.x-8,point.y);
    ctx.lineTo(point.x+8,point.y);
    ctx.moveTo(point.x,point.y-8);
    ctx.lineTo(point.x,point.y+8);
    ctx.stroke();
    ctx.font='600 11px "Libre Franklin", sans-serif';
    ctx.fillStyle=color('ink');
    ctx.fillText(anchor.label,point.x+11,point.y-7);
  }
  for(const [index,strong] of [[hoverIndex,false],[selectedIndex,true]]){
    if(index===null||atlas.cells[index]<0)continue;
    const x=left+(index%width)*cell,y=top+Math.floor(index/width)*cell;
    ctx.strokeStyle=color(strong?'ink':'surface');ctx.lineWidth=strong?2:1;
    ctx.strokeRect(x-1,y-1,Math.max(cell+2,4),Math.max(cell+2,4));
  }
  $('map-scale').textContent=distanceLabel(68/cell*atlas.area.cell_size_blocks);
}

function renderLegend(isPublished,counts,live){
  if(isPublished&&mapLayer==='detail'){
    for(const id of ['outside','queued','source','finished','installed','running','failed','water'])$('legend-'+id).hidden=true;
    return;
  }
  $('legend-outside').hidden=false;
  if(isPublished&&mapLayer==='appearance'){
    $('legend-outside-label').textContent='Not built yet';
    $('legend-source-label').textContent='Awaiting detail';
    $('legend-finished-label').textContent='Surface detail added';
    for(const id of ['queued','installed','running','failed','water'])$('legend-'+id).hidden=true;
    $('legend-source').hidden=false;$('legend-finished').hidden=false;
    return;
  }
  $('legend-outside-label').textContent=isPublished?'Not built yet':live?'Not imported':'Outside plan';
  $('legend-queued-label').textContent='Queued';
  $('legend-source-label').textContent='Data ready';
  $('legend-finished-label').textContent=live?'In Minecraft':'Built';
  $('legend-queued').hidden=live||!counts.white;
  $('legend-source').hidden=live||!counts.gray;
  $('legend-finished').hidden=false;
  $('legend-installed').hidden=live||isPublished;
  $('legend-running').hidden=live||!counts.active;
  $('legend-failed').hidden=live||!counts.failed;
  $('legend-water').hidden=live||!isPublished||!(snapshot?.generated_world?.lake_bitmap?.count||snapshot?.generated_world?.lake_tiles?.length);
}

function renderAtlas(){
  cellBrowser?.setData(atlas,snapshot);
  $('browse-open').disabled=!atlas;
  // The layer's own line (mapnote) heads the legend; this line only speaks when there is something to add.
  $('coverage-note').textContent=!atlas?'Map unavailable':atlas.area.id==='world'?'':'Build progress';$('coverage-note').hidden=!$('coverage-note').textContent;
  if(!atlas){
    geoSignature='';geoCells=[];document.body.dataset.map='grid';$('map-attribution').hidden=true;
    for(const id of ['place-chicago','place-elmhurst','place-loyola','layer-appearance','layer-detail'])$(id).disabled=true;
    $('grid-size').textContent='Unavailable';
    $('grid-count').textContent='This view has no map yet.';
    $('chunk-count').textContent='Unavailable';
    $('border').textContent='Unavailable';
    $('leases').textContent='Unavailable';
    setMapMessage('No map is available right now.');
    $('mapwrap').setAttribute('aria-busy','false');
    $('map').getContext('2d').clearRect(0,0,$('map').width,$('map').height);
    $('map-summary').textContent='No cells are available in this view.';
    $('map-title').textContent='No cells recorded';
    $('map-unit').textContent='Generation cells';
    $('map-caption').textContent='This snapshot has no recorded generation cells.';
    $('map-updated').textContent='';
    $('map-scale').textContent='';
    mapMetrics=null;
    $('map').setAttribute('aria-label','No generation cells recorded.');
    for(const id of ['legend-queued','legend-source','legend-finished','legend-installed','legend-running','legend-failed','legend-water'])$(id).hidden=true;
    updateZoomButtons();
    clearSelection();
    return;
  }
  const {area,counts}=atlas;
  prepareGeography();
  for(const id of ['place-chicago','place-elmhurst','place-loyola','place-sanfrancisco'])$(id).disabled=!geographic();
  $('layer-appearance').disabled=atlas.source!=='published';$('layer-detail').disabled=atlas.source!=='published';
  if(atlas.source!=='published'){
    mapLayer='build';$('layer-build').setAttribute('aria-pressed','true');$('layer-appearance').setAttribute('aria-pressed','false');$('layer-detail').setAttribute('aria-pressed','false');
  }
  const widthBlocks=area.width_chunks*16,heightBlocks=area.height_chunks*16;
  const isPublished=atlas.source==='published',live=area.id==='live',queue=area.id==='queue';
  const mapped=countCells(counts),built=Number(counts.green||0);
  if(isPublished){
    const world=area.id==='world'?snapshot.generated_world:null;
    $('grid-size').textContent=number(area.tiles)+' cells';
    $('grid-count').textContent=distanceLabel(widthBlocks)+' × '+distanceLabel(heightBlocks)+' · '+number(area.cell_size_blocks)+' m per cell.';
    $('chunk-count').textContent=number(mapped)+' cells';
    $('border').textContent='Published grid';
    $('leases').textContent='Snapshot';
    $('map-unit').textContent=number(area.cell_size_blocks)+' m cells';
    $('map-title').textContent=world?'What’s built':'Build progress';
    $('map-caption').textContent='Each square covers '+number(area.cell_size_blocks)+' × '+number(area.cell_size_blocks)+' metres. Green means terrain and buildings are built.';
    if(world){
      $('map-caption').textContent='Each square covers '+number(area.cell_size_blocks)+' × '+number(area.cell_size_blocks)+' metres of the Chicago area. Select one to see it up close or in 3D.';
      $('border').textContent='Existing world frame';
      $('chunk-count').textContent=number(world.native_tiles)+' tiles';
    }
    const detailed=atlas.appearance_done;
    setMapMessage(mapLayer==='appearance'?number(detailed)+' cells with surface detail · '+number(area.tiles)+' in total':world?number(area.tiles)+' cells built':built===area.tiles?number(built)+' cells built':number(area.tiles)+' cells · '+number(built)+' built');
  }else{
    $('grid-size').textContent=distanceLabel(widthBlocks)+' × '+distanceLabel(heightBlocks);
    $('grid-count').textContent=queue
      ?number(area.tiles)+' tiles in the Chicago plan · one square is one '+area.cell_label+'.'
      :live
        ?number(counts.green)+' chunks imported into Minecraft · one square is one '+area.cell_label+'.'
        :number(area.tiles)+' original generation tiles · one square is one '+area.cell_label+'.';
    $('chunk-count').textContent=number(mapped)+' '+area.cell_label+(mapped===1?'':'s');
    $('map-unit').textContent=number(area.cell_size_blocks)+' m '+(live?'Minecraft chunks':'generation cells');
    $('map-title').textContent=({live:'In Minecraft',queue:'Build queue',installed:'Original footprint'})[area.id]||area.label;
    const workers=atlas.active_worker_owners||0,deferred=atlas.deferred_tiles||0,oldLeases=atlas.superseded_leases||0;
    $('leases').textContent=workers
      ?number(workers)+' workers'+(deferred?' · '+number(deferred)+' deferred':'')+(oldLeases?' · '+number(oldLeases)+' expiring':'')
      :deferred?number(deferred)+' waiting':'None active';
    const border=atlas.border;
    $('border').textContent=border?(border.synced?'Matches plan':'Target '+distanceLabel(border.expected.size)):'Not checked';
    $('map-caption').textContent=live
      ?'Green chunks have been imported into the world. The Water Tower marks the coordinate origin.'
      :queue?'Build stages across the Chicago plan. Select a square for its status.'
        :'A record of the first installed area.';
    const minecraft=atlas.minecraft_import;
    setMapMessage(live&&minecraft?.needs_minecraft_relaunch
      ?number(counts.green)+' chunks imported · Minecraft import paused'
      :queue
        ?number(area.tiles)+' planned tiles · '+number(built)+' generated'
        :live?number(counts.green)+' chunks imported into Minecraft.'
          :number(area.tiles)+' original tiles across '+distanceLabel(atlas.overlays?.installed?.width_blocks||0)+' × '+distanceLabel(atlas.overlays?.installed?.height_blocks||0)+'.');
    if(live&&minecraft?.needs_minecraft_relaunch){
      $('connection').textContent='Build running · Import paused';
      $('warning').hidden=false;
      $('warning').textContent='Reopen Earthcraft in Minecraft to resume imports.';
    }
  }
  $('map-updated').textContent=atlas.updated_utc?'Updated '+dateLabel(atlas.updated_utc):'';
  $('map-summary').textContent=number(counts.white)+' queued, '+number(counts.gray)+' with data ready, '+number(counts.green)+(live?' imported':' built')+' cells, '+number(counts.active)+' in progress, '+number(counts.failed)+' needing review.';
  if(area.id==='world')$('map-summary').textContent=number(area.tiles)+' cells built, each '+number(area.cell_size_blocks)+' m square.';
  $('map').setAttribute('aria-label',`${$('map-title').textContent}. ${$('map-summary').textContent} Use arrow keys to inspect cells.`);
  $('mapwrap').setAttribute('aria-busy','false');
  renderSelection();
  renderLegend(isPublished,counts,live);
  updateZoomButtons();
  resizeCanvas();
}

async function readLocal(){
  const [earth,chunks]=await Promise.all([
    fetch('./api/earth',{cache:'no-store',signal:AbortSignal.timeout(10000)}),
    fetch('./api/chunks?area='+encodeURIComponent($('area').value),{cache:'no-store',signal:AbortSignal.timeout(10000)})
  ]);
  if(!earth.ok||!chunks.ok)throw Error('local feed unavailable');
  const [earthData,chunkData]=await Promise.all([earth.json(),chunks.json()]);
  snapshot={...earthData,source:'local'};
  atlas=chunkData;
}

// progress/world.json (the snapshot with its id lists as bitmaps) and progress/status.json (the
// pipeline's status, as of the last daily deploy) both come from GitHub Pages; together about
// 30 KB. The legacy Published view still reads progress/earth.json.
async function readPublished(){
  const worldView=$('area').value==='world';
  // Same request as index.html's preloads, so the first visit reuses them; both start at once.
  const statusRequest=worldView?fetch('./progress/status.json',{signal:AbortSignal.timeout(10000)}).then(r=>r.ok?r.json():null).catch(()=>null):null;
  let response=worldView?await fetch('./progress/world.json',{signal:AbortSignal.timeout(10000)}).catch(()=>null):null;
  const compact=Boolean(response?.ok);
  if(!compact)response=await fetch('./progress/earth.json',{cache:'no-cache',signal:AbortSignal.timeout(20000)});
  if(!response.ok)throw Error('published snapshot unavailable');
  const data={...await response.json(),source:'public'};
  let nextAtlas=null;
  if(compact&&data.generated_world?.cells_bitmap){
    nextAtlas=await worldAtlas(data,await statusRequest);
  }
  nextAtlas??=publishedAtlas(data);
  snapshot=data;
  atlas=nextAtlas;
  if(live())renderDetailCount();
}

async function readSnapshot(){
  if(['world','published'].includes($('area').value))return readPublished();
  try{await readLocal();}catch(localError){await readPublished();}
}

async function refresh(){
  if(busy){refreshQueued=true;return;}
  busy=true;
  $('refresh').disabled=true;
  $('refresh').dataset.busy='true';
  $('refresh').textContent='…';
  const previousView=atlasSignature();
  try{
    await readSnapshot();
    if(previousView!==atlasSignature()){
      selectedIndex=null;hoverIndex=null;zoom=1;updateZoomButtons();
    }
    renderSnapshot();
    renderAtlas();
    if(live()&&!layerChosen&&mapLayer==='build'&&atlas?.source==='published')setLayer('detail');
  }catch(error){
    document.body.dataset.feed='error';
    $('connection').textContent='Snapshot unavailable';
    $('warning').hidden=false;
    $('warning').textContent=atlas?'The map could not be updated. The last loaded map is still shown. Use Refresh to try again.':'The map could not be loaded. Check your connection and use Refresh to try again.';
    $('mapwrap').setAttribute('aria-busy','false');
    if(!snapshot){
      $('phase').textContent='Map unavailable';
      $('grid-size').textContent='Unavailable';
      $('map-title').textContent='Map unavailable';
      $('map-caption').textContent='The map will appear once it can be loaded.';
      $('map-summary').textContent='Map unavailable. Use Refresh to try again.';
      $('map').setAttribute('aria-label','Map unavailable. Use Refresh to try again.');
      for(const id of ['geometry','sources','appearance','chunk-count','border','leases','rollup'])$(id).textContent='Not recorded';
      for(const id of ['legend-queued','legend-source','legend-finished','legend-installed','legend-running','legend-failed','legend-water'])$(id).hidden=true;
      $('selection-title').textContent='No cell selected';
      $('cell').textContent='Load the map to look at cells.';
      $('log').textContent='No build details loaded';
      $('footer-state').textContent='Not loaded';
      updateZoomButtons();
    }
    if(!atlas)setMapMessage('Map unavailable. Use Refresh to try again.');
  }finally{
    busy=false;
    $('refresh').disabled=false;
    $('refresh').dataset.busy='false';
    $('refresh').textContent='↻';
    if(refreshQueued){refreshQueued=false;refresh();}
  }
}

function atlasSignature(){
  if(!atlas)return '';
  const a=atlas.area;
  return [atlas.source,a.id,a.left_block,a.top_block,a.width_cells,a.height_cells,a.cell_size_blocks].join('|');
}

function indexAtPointer(event){
  if(!atlas||!mapMetrics)return null;
  const rect=$('map').getBoundingClientRect(),x=event.clientX-rect.left,y=event.clientY-rect.top;
  const column=Math.floor((x-mapMetrics.left)/mapMetrics.cell),row=Math.floor((y-mapMetrics.top)/mapMetrics.cell);
  if(column<0||row<0||column>=mapMetrics.width||row>=mapMetrics.height)return null;
  return row*mapMetrics.width+column;
}

function renderSelection(){
  const details=$('selection-details');details.replaceChildren();
  details.hidden=true;$('clear-selection').hidden=selectedIndex===null;$('cell-actions').hidden=true;$('cell-view').hidden=true;
  document.querySelector('.viewer-link').href='./blocks.html';
  const token=++cellToken;
  if(selectedIndex===null||!atlas){
    $('selection-title').textContent='Choose a cell';
    $('cell').hidden=false;$('cell').textContent='Select a square on the map to see it up close. You can also use the arrow keys.';
    return;
  }
  const width=atlas.area.width_cells,column=selectedIndex%width,row=Math.floor(selectedIndex/width);
  const code=atlas.cells[selectedIndex],record=atlas.record?.(selectedIndex),size=atlas.area.cell_size_blocks;
  const blockX=atlas.area.left_block+column*size,blockZ=atlas.area.top_block+row*size;
  const unit=size===16?'Chunk':'Cell';
  const id=atlas.id?.(selectedIndex)||Math.floor(blockX/size)+'_'+Math.floor(blockZ/size);
  $('selection-title').textContent=unit+' '+id.replace('_',', ');
  const rows=[['Size',number(size)+' × '+number(size)+' m']];
  if(record&&Number.isFinite(record.latitude)&&Number.isFinite(record.longitude))rows.push(['Location',record.latitude.toFixed(4)+'°, '+record.longitude.toFixed(4)+'°']);
  rows.push(['World X / Z',number(blockX)+' / '+number(blockZ)]);
  if(isLake(selectedIndex)&&!hasPackage(selectedIndex))rows.push(['Built from','Lake Michigan bathymetry (NOAA)']);
  if(hasDetail()&&atlas.source==='published'){
    const level=detailLevel(selectedIndex);
    rows.push(['Detail',(live()&&Object.fromEntries(LIVE_LEVELS)[level])||level||'not checked yet']);
  }
  for(const [label,value] of rows){
    const item=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=label;dd.textContent=value;item.append(dt,dd);details.append(item);
  }
  details.hidden=false;
  if(code<0||code===0&&atlas.image){$('cell').hidden=false;$('cell').textContent='Not built yet.';return;}
  $('cell').hidden=true;
  // The viewer and the preview load exactly the square the map outlines, by the numbers shown above.
  const source=blockSource(selectedIndex),area=[blockX,blockZ,size];
  const tile=source?`&base=${encodeURIComponent(source.base)}&layout=${source.layout}`:'';
  $('cell-blocks').href=`./blocks.html?area=${area.join(',')}${tile}`;$('cell-actions').hidden=false;$('full-build').hidden=true;
  document.querySelector('.viewer-link').href=$('cell-blocks').href;
  drawCell(token,{area,...(source||{})},'Not built yet.');
}

function clearSelection(){
  selectedIndex=null;hoverIndex=null;renderSelection();
  if(document.body.dataset.section==='cell')setPanel(innerWidth>=1024,'world');
  if(atlas)drawAtlas();
}
function selectIndex(index){
  searchToken++;selectedIndex=index;renderSelection();setPanel(true,'cell');
  document.querySelector('.panel-content').scrollTop=0;
  if(geographic()){
    const record=atlas.record?.(index);
    if(record){
      const point=geoMap.project([record.longitude,record.latitude]);
      if(innerWidth<1024){
        const available=$('details-panel').getBoundingClientRect().top-$('map').getBoundingClientRect().top;
        geoMap.panBy([point.x-innerWidth/2,point.y-(available/2+28)],{duration:0});
      }else if(point.x<$('details-panel').getBoundingClientRect().right+24||point.y<0||point.x>innerWidth||point.y>$('map').clientHeight)geoMap.panTo([record.longitude,record.latitude],{duration:0});
    }
  }
  drawAtlas();
}
function updateZoomButtons(){
  $('zoom-in').disabled=!atlas||(geographic()?geoMap.getZoom()>=18:zoom>=4);
  $('zoom-out').disabled=!atlas||(geographic()?geoMap.getZoom()<=geoMap.getMinZoom():zoom<=1);
  $('zoom-reset').disabled=!atlas;
}
function changeZoom(delta){
  if(geographic())geoMap.zoomTo(Math.max(geoMap.getMinZoom(),Math.min(18,geoMap.getZoom()+delta)),{duration:0});
  else zoom=Math.max(1,Math.min(4,zoom+delta));
  updateZoomButtons();if(atlas)drawAtlas();
}

$('map').addEventListener('pointermove',event=>{
  const index=indexAtPointer(event);
  if(index!==hoverIndex){hoverIndex=index;if(atlas)drawAtlas();}
});
$('map').addEventListener('pointerleave',()=>{hoverIndex=null;if(atlas)drawAtlas();});
$('map').addEventListener('click',event=>{const index=indexAtPointer(event);if(index!==null)selectIndex(index);});
$('map').addEventListener('keydown',event=>{
  if(event.key==='Escape'){event.preventDefault();clearSelection();return;}
  if(!atlas||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;
  event.preventDefault();
  if(event.shiftKey&&geographic()){
    geoMap.panBy([event.key==='ArrowRight'?80:event.key==='ArrowLeft'?-80:0,event.key==='ArrowDown'?80:event.key==='ArrowUp'?-80:0],{duration:0});
    return;
  }
  const width=atlas.area.width_cells,height=atlas.area.height_cells;
  if(selectedIndex===null){const first=atlas.cells.findIndex(code=>code>=0);if(first>=0)selectIndex(first);return;}
  const column=selectedIndex%width,row=Math.floor(selectedIndex/width);
  const nextColumn=Math.max(0,Math.min(width-1,column+(event.key==='ArrowRight'?1:event.key==='ArrowLeft'?-1:0)));
  const nextRow=Math.max(0,Math.min(height-1,row+(event.key==='ArrowDown'?1:event.key==='ArrowUp'?-1:0)));
  selectIndex(nextRow*width+nextColumn);
});
$('zoom-in').onclick=()=>changeZoom(1);
$('zoom-out').onclick=()=>changeZoom(-1);
$('zoom-reset').onclick=()=>{if(geographic()){mapMoved=false;fitGeography();}else{zoom=1;updateZoomButtons();drawAtlas();}};
$('panel-toggle').onclick=()=>setPanel(document.body.dataset.panel!=='open');
$('panel-close').onclick=()=>{setPanel(false);$('panel-toggle').focus();};
$('about-open').onclick=()=>setPanel(true,'about');
for(const id of ['world','cell'])$('tab-'+id).onclick=()=>setPanel(true,id);
for(const id of ['build','appearance','detail'])$('layer-'+id).onclick=()=>{layerChosen=true;setLayer(id);};
for(const id of Object.keys(places))$('place-'+id).onclick=()=>goToPlace(id);
$('clear-selection').onclick=()=>{clearSelection();$('map').focus();};
$('refresh').onclick=refresh;
$('area').onchange=refresh;
$('auto').onchange=()=>{if($('auto').checked)refresh();};
window.addEventListener('resize',resizeCanvas);
document.fonts.ready.then(()=>{if(atlas)drawAtlas();});
const localHost=['localhost','127.0.0.1','[::1]'].includes(location.hostname);
$('area').value=new URLSearchParams(location.search).get('view')==='published'?'published':'world';
if(!localHost){
  // The public site keeps one way to find a place (search) and one view; the developer views,
  // the cell browser and the Chicago shortcuts stay on a local server.
  for(const option of $('area').options)if(!['world','published'].includes(option.value))option.disabled=true;
  for(const element of [$('area').closest('label'),$('browse-open'),$('places-menu')])element.hidden=true;
}
setPanel(false,'world');
initializeBasemap();
refresh();
loadDetail();
refreshAtlasProgress();
$('atlas-show').onclick=showAtlasPages;
let ticks=0;
setInterval(()=>{ticks+=1;if(snapshot?.source!=='public'&&$('auto').checked&&!document.hidden&&(!['world','published'].includes($('area').value)||ticks%6===0))refresh();},10000);


cellBrowser=installCellBrowser($('browse-panel'),{select:index=>{selectIndex(index);$('selection-title').tabIndex=-1;$('selection-title').focus({preventScroll:true});},visibleBounds:()=>{if(!geographic())return null;const bounds=geoMap.getBounds();return {west:bounds.getWest(),east:bounds.getEast(),south:bounds.getSouth(),north:bounds.getNorth()};}});
$('browse-open').onclick=()=>{setPanel(true,'browse');cellBrowser.setData(atlas,snapshot);};
