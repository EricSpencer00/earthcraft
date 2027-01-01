// The map: every tile built on Earth in one flat layer (built-map.mjs), search, one tile's details in 3D, and the
// in-browser builder. A place is a page of the grid or the Chicago area; both draw, hover, open and count alike.
import {parseCoordinates} from './location-search.mjs?v=places-2';
import {geocoder} from './geocode.mjs?v=geocode-2';
import {frameInverse} from './frame.mjs?v=frame-3';
import {atlasReader,lookupTile,locateInFrame,describe,resolveUrl,FRAME} from './atlas-lookup.mjs?v=lookup-13';
import {pageInverse,locate} from './atlas.mjs?v=atlas-7';
import {staleParts,lacking} from './atlas-versions.mjs?v=versions-2';
import {loadProgress,tour,ago} from './atlas-progress.mjs?v=progress-10';
import {newestPublication} from './pipeline.mjs';
import {builtLayer,readArea,mercatorX,mercatorY,TILE_PX} from './built-map.mjs?v=built-1';
import {buildable,needsPlan,fullBuildable,buildTile,requestBuild,requestPlan,sendTile,localSource,isSimple,DECOYS,SIMPLE_DECOYS,PLAN_POLL_MS,PLAN_WAIT_MS} from './contribute-tile.mjs?v=contribute-tile-9';
import {buildEta,describeEta,timeLeft,loadTimes,saveTimes} from './build-eta.mjs?v=eta-1';
import {keptTiles} from './kept-tiles.mjs?v=kept-1';

const $=id=>document.getElementById(id);
new ResizeObserver(entries=>{document.documentElement.style.setProperty('--tools-height',entries[0].target.getBoundingClientRect().height+'px');}).observe(document.querySelector('.map-tools'));
const number=value=>Number(value||0).toLocaleString();
const color=name=>getComputedStyle(document.documentElement).getPropertyValue('--'+name).trim();
const calm=matchMedia('(prefers-reduced-motion: reduce)');

function setPanel(open,section=document.body.dataset.section||'cell'){
  const changed=section!==document.body.dataset.section;
  document.body.dataset.panel=open?'open':'closed';
  document.body.dataset.section=section;
  for(const id of ['cell','about'])$(id+'-panel').hidden=id!==section;
  if(changed)document.querySelector('.panel-content').scrollTop=0;
}

// What is built. The page ledger is read again every ten minutes; Chicago's tiles no longer change.
let geoMap=null,layer=null,progress=null,newest=null,chicago=null,progressTimer=0;
const PROGRESS_MS=10*60*1000,CHICAGO='chicago';
fetch('./chicago.json?v=1').then(response=>response.ok?response.json():null).then(data=>data&&readArea(data))
  .then(area=>{chicago=area;layer?.setArea(area);if(progress)renderProgress();}).catch(error=>console.warn(error));
async function refreshProgress(){
  clearTimeout(progressTimer);
  try{
    [progress,newest]=await Promise.all([loadProgress(),newestPublication().catch(()=>null)]);
    layer?.setPages(progress.pages.features);
    renderProgress();void drawLooseTiles();
    document.body.dataset.feed='ready';
  }catch{
    if(!progress){document.body.dataset.feed='error';$('progress-line').textContent='Progress could not be read just now.';}
  }
  progressTimer=setTimeout(()=>{if(document.visibilityState==='visible')refreshProgress();else document.addEventListener('visibilitychange',refreshProgress,{once:true});},PROGRESS_MS);
}
// The progress card: places built across the Earth, and a tour that flies to each, newest first.
let stops=[],stop=-1;
const lngOf=x=>x*360-180,latOf=y=>Math.atan(Math.sinh(Math.PI*(1-2*y)))*180/Math.PI;
function renderProgress(){
  // The page's id in the ledger (ec1/bBBBB/cCCCC) from its publication root (tiles/atlas/v3/ec1/bBBBB/cCCCC).
  stops=tour(progress.pages,newest?newest.root.replace(/^tiles\/atlas\/v3\//,''):null).map(place=>({...place,zoom:11}));
  if(chicago){
    const [w,n,e,s]=chicago.bounds,place={id:CHICAGO,state:'built',tiles:chicago.tiles,at:chicago.time,center:[lngOf((w+e)/2),latOf((n+s)/2)],zoom:8.5};
    const next=stops.findIndex(other=>other.state==='building'||other.at<place.at);stops.splice(next<0?stops.length:next,0,place);
  }
  const built=stops.filter(place=>place.state!=='building'),tiles=built.reduce((sum,place)=>sum+place.tiles,0),building=stops.length-built.length;
  $('progress-count').textContent=`${number(built.length)} place${built.length===1?'':'s'} built`;
  $('progress-line').textContent=[`${number(tiles)} tiles`,building?`${number(building)} building now`:'',newest?`newest ${ago(newest.at)}`:''].filter(Boolean).join(' · ');
  for(const id of ['tour-go','tour-prev','tour-next'])$(id).disabled=!stops.length;
}
// Tiles on pages the runner's ledger does not list yet (built by visitors, like downtown Detroit's), drawn tile by
// tile once zoomed in, each green or amber by the layers its tile.json declares.
let looseKey='';
const loosePages=new Map(),LOOSE_ZOOM=10,LOOSE_TILE_READS=150;
function loosePage(located){
  if(!loosePages.has(located.id))loosePages.set(located.id,(async()=>{
    const plan=await atlasData.json(`${located.root}/plan.json`);
    if(!plan)return [];
    const names=[...await atlasData.tileFolders(located.root)],stalePlan=staleParts(plan.data).length>0;
    const states=await Promise.all(names.map((id,i)=>stalePlan||i>=LOOSE_TILE_READS?'basic'
      :atlasData.json(`${located.root}/${id}/tile.json`).then(tile=>staleParts(tile?.data?.layers).length?'basic':'built',()=>'basic')));
    return names.map((id,i)=>{const [tx,tz]=id.split('_').map(Number);
      return {...outline({...located,tile:{tx,tz}}),properties:{id,state:states[i]}};});
  })().catch(()=>{loosePages.delete(located.id);return [];}));
  return loosePages.get(located.id);
}
async function drawLooseTiles(){
  if(!layer||!progress||geoMap.getZoom()<LOOSE_ZOOM)return;
  const listed=new Set(progress.pages.features.map(f=>f.properties.id)),seen=new Map(),{width,height}=geoMap.getCanvas().getBoundingClientRect();
  for(let i=0;i<=4;i++)for(let j=0;j<=4;j++){
    const {lng,lat}=geoMap.unproject([width*i/4,height*j/4]),at=locate(lng,lat);
    if(!at.polar&&!listed.has(at.id))seen.set(at.id,at);
  }
  const features=(await Promise.all([...seen.values()].map(loosePage))).flat();
  const key=features.map(f=>f.properties.id).join();
  if(key!==looseKey){looseKey=key;layer.setTiles(features);}
}
// The nearest place name the street map shows around a point, or null.
function placeLabel(lng,lat){
  // isStyleLoaded() is false while tiles load; the labels already drawn are enough.
  let features=[];
  try{features=geoMap.queryRenderedFeatures({layers:geoMap.getStyle().layers.filter(l=>/^label_(other|village|town|city)/.test(l.id)).map(l=>l.id)});}catch{return null;}
  const at=geoMap.project([lng,lat]);let best=null,distance=Infinity;
  for(const feature of features){
    const name=feature.properties['name:en']||feature.properties['name:latin']||feature.properties.name,c=feature.geometry.coordinates;
    if(!name||feature.geometry.type!=='Point')continue;
    const p=geoMap.project(c),d=Math.hypot(p.x-at.x,p.y-at.y);
    if(d<distance){distance=d;best=name;}
  }
  return distance<240?best:null;
}
const coordinates=(lng,lat)=>`${Math.abs(lat).toFixed(3)}° ${lat<0?'S':'N'}, ${Math.abs(lng).toFixed(3)}° ${lng<0?'W':'E'}`;
function tourTo(index){
  if(!stops.length||!geoMap)return;
  stop=(index+stops.length)%stops.length;
  const place=stops[stop];
  $('tour-go').textContent=`${stop+1} of ${number(stops.length)}`;
  $('tour-note').textContent=place.state==='building'?'Building now…':'Flying…';
  geoMap.flyTo({center:place.center,zoom:place.zoom,duration:calm.matches?0:2200,essential:true});
  geoMap.once('idle',()=>{
    if(stops[stop]!==place)return;
    const name=place.id===CHICAGO?chicago.name:placeLabel(...place.center)||coordinates(...place.center);
    $('tour-note').textContent=`${name} · ${place.state==='building'?'building now':`${number(place.tiles)} tiles · ${ago(place.at)}`}`;
  });
}
$('tour-go').onclick=()=>tourTo(stop<0?0:stop);
$('tour-prev').onclick=()=>tourTo(stop-1);
$('tour-next').onclick=()=>tourTo(stop+1);

// The built place at a point, within a few pixels when it is only a few pixels wide: its tour stop, or null.
function placeAt({lng,lat}){
  const x=mercatorX(lng),y=mercatorY(lat),slack=3/(TILE_PX*2**geoMap.getZoom());
  if(chicago&&(geoMap.getZoom()<7?x>chicago.bounds[0]-slack&&x<chicago.bounds[2]+slack&&y>chicago.bounds[1]-slack&&y<chicago.bounds[3]+slack:chicago.at(lng,lat)))
    return stops.find(place=>place.id===CHICAGO)||null;
  const page=progress?.pages.features.find(feature=>{const [[w,s],,[e,n]]=feature.geometry.coordinates[0];
    return x>mercatorX(w)-slack&&x<mercatorX(e)+slack&&y>mercatorY(n)-slack&&y<mercatorY(s)+slack;});
  return page?stops.find(place=>place.id===page.properties.id):null;
}
// The square tile a point is in: Chicago's where it is built, else the grid's.
const tileAt=(lng,lat)=>chicago?.at(lng,lat)?locateInFrame(lng,lat):locate(lng,lat);
function outline(located){
  const {tx,tz}=located.tile,size=512,at=located.frame?frameInverse(FRAME):pageInverse(located.page);
  const corner=located.frame?(x,z)=>at((tx+x)*size,(tz+z)*size):(x,z)=>at(located.envelope.west+(tx+x)*size,located.envelope.north-(tz+z)*size);
  return {type:'Feature',properties:{},geometry:{type:'Polygon',coordinates:[[corner(0,0),corner(1,0),corner(1,1),corner(0,1),corner(0,0)]]}};
}
// Squares drawn over the map: the tile under the pointer, the one open in the panel, the ones being built,
// and the ones built here and not added yet.
const SQUARES={hover:{'line-color':'ink','line-width':1.5},chosen:{'line-color':'ink','line-width':2.5},target:{'line-color':'amber','line-width':2.5,'line-dasharray':[2,1]},kept:{'line-color':'green','line-width':2.5,'line-dasharray':[2,1]}};
const squares={hover:[],chosen:[],target:[],kept:[]};
function square(id,tiles){
  if(!tiles.length&&!squares[id].length)return;
  squares[id]=tiles.map(outline);
  drawSquares();
}
function drawSquares(){
  if(!layer||!geoMap.getSource('built'))return;
  for(const [id,paint] of Object.entries(SQUARES)){
    const data={type:'FeatureCollection',features:squares[id]};
    if(geoMap.getSource(id)){geoMap.getSource(id).setData(data);continue;}
    geoMap.addSource(id,{type:'geojson',data});
    if(id==='target')geoMap.addLayer({id:'target-fill',type:'fill',source:id,paint:{'fill-color':color('amber'),'fill-opacity':.18}});
    geoMap.addLayer({id,type:'line',source:id,paint:{...paint,'line-color':color(paint['line-color'])}});
  }
}

const atlasData=atlasReader();
// A click and a search answer the same way: what is there, and a built tile in 3D.
function openTile({lng,lat}){$('map-tip').hidden=true;return answerAt(lng,lat,`${lat.toFixed(4)}, ${lng.toFixed(4)}`,++searchToken,true);}
async function answerAt(lng,lat,name,token,clicked=false){
  showResult(clicked?'':name+': checking…');
  try{
    const result=await lookupTile(lng,lat,atlasData);
    if(token!==searchToken)return;
    closeTile();
    // A tile built here and not added yet is offered as it is, whatever the map says about the place.
    const mine=result.located?.tile&&!result.located.frame&&!building?await kept.find(result.located.id,result.located.tile.id):null;
    if(token!==searchToken)return;
    if(result.status!=='published'&&!mine&&result.located?.tile&&sentRecently(result.located)){showResult(`${name} is being added. It joins the map within the hour.`);showTarget(result.located);return;}
    const shown=['published','outdated'].includes(result.status),build=mine||buildable(result)?{located:result.located,name:/^-?\d/.test(name)&&placeLabel(lng,lat)||name,status:result.status,lonlat:[lng,lat],result,mine}:null;
    // A click on a built tile answers in the panel alone; a search also answers under the box.
    if(clicked&&shown&&!build)showResult('');else showResult(describe(result,name),result.href||null,build);
    if(shown)showTile(result,lng,lat,name);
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
// A built tile in the details panel: where it is, how detailed, and its blocks.
function showTile(result,lng,lat,name){
  const {located,repo}=result,token=++cellToken;
  square('chosen',[located]);
  $('selection-title').textContent=/^-?\d/.test(name)?placeLabel(lng,lat)||coordinates(lng,lat):name;
  const level=result.full?'Full quality':result.stale?.length?'Basic, no '+lacking(result.stale).join(' or ')
    :located.frame&&chicago?.at(lng,lat)?.state==='basic'?'Basic':'Detailed';
  $('selection-sub').textContent=`512 × 512 m tile · ${level}`;
  facts([['Location',coordinates(lng,lat)],['Tile',located.tile.id.replace('_',', ')]]);
  $('cell-blocks').href=document.querySelector('.viewer-link').href=result.href;
  const full=$('full-build');full.hidden=!fullBuildable(result);full.disabled=false;full.textContent='Build in full quality';
  full.onclick=async()=>{
    full.disabled=true;full.textContent='Asking…';
    const sent=await requestBuild({page:located.id,tile:located.tile.id,quality:'full'}).catch(error=>({status:'refused',error:error.message}));
    full.textContent=sent.status==='building'?'Full quality on its way':sent.error||'Not available here.';
  };
  setPanel(true,'cell');
  // On a small screen the panel is a sheet over the map's lower half: keep the tile in the part still showing.
  if(innerWidth<1024&&geoMap)geoMap.easeTo({center:[lng,lat],offset:[0,-$('details-panel').getBoundingClientRect().height/2],duration:calm.matches?0:250});
  // The whole tile, as the viewer link opens it.
  drawCell(token,{area:[located.tile.tx*512,located.tile.tz*512,512],base:resolveUrl(repo,`${located.root}/${located.tile.id}/region/`),layout:'flat-auto'});
}
function closeTile(){
  cellToken++;square('chosen',[]);
  document.querySelector('.viewer-link').href='./blocks.html';
  if(document.body.dataset.section==='cell')setPanel(false);
}
// The details panel's 3D view of a tile (area). window.__earthcraftPreview reports each outcome (as
// blocks.html reports window.__earthcraftRender) so browser checks can tell a drawn view from a blank one.
let cellPreview=null,cellToken=0;
function facts(rows){
  const details=$('selection-details');details.replaceChildren();
  for(const [label,value] of rows){
    const item=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=label;dd.textContent=value;item.append(dt,dd);details.append(item);
  }
}
function showCell(canvas,options){
  cellPreview??=import('./cell-preview.mjs?v=area-5');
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
    status.textContent='The 3D view could not be drawn here. Use Open in 3D.';
  });
}


// The map opens on the inhabited world and stays there: nothing that loads later moves it.
const WORLD=[[-168,-56],[179,74]],MIN_ZOOM=1;
const reach=map=>{const box=map.getContainer().getBoundingClientRect();return Math.max(MIN_ZOOM,Math.log2(Math.max(box.width/TILE_PX,box.height/TILE_PX/.75)));};
function distanceLabel(metres){return metres>=1000?`${number(Math.round(metres/1000))} km`:`${number(Math.round(metres))} m`;}
function updateControls(){
  $('zoom-in').disabled=geoMap.getZoom()>=18;$('zoom-out').disabled=geoMap.getZoom()<=geoMap.getMinZoom();
  const {width,height}=geoMap.getContainer().getBoundingClientRect(),a=geoMap.unproject([width/2,height/2]),b=geoMap.unproject([width/2+68,height/2]);
  $('map-scale').textContent=distanceLabel(a.distanceTo(b));
}
const TILE_ZOOM=10;  // a 512 m tile is big enough to aim at
let hovered='';
function hover(lngLat){
  const at=lngLat&&geoMap.getZoom()>=TILE_ZOOM?tileAt(lngLat.lng,lngLat.lat):null,key=at&&!at.polar?`${at.id}/${at.tile.id}`:'';
  if(key===hovered)return;
  hovered=key;square('hover',key?[at]:[]);
}
async function startMap(){
  try{
    const styleRequest=fetch('https://tiles.openfreemap.org/styles/positron',{signal:AbortSignal.timeout(10000),credentials:'omit'});
    styleRequest.catch(()=>{});
    const maplibre=await import('./assets/vendor/maplibre/maplibre-gl.mjs');
    maplibre.setWorkerUrl(new URL('./assets/vendor/maplibre/maplibre-gl-worker.mjs',import.meta.url).href);
    maplibre.setWorkerCount(1);
    const background={id:'background',type:'background',paint:{'background-color':'#ecebe3'}};
    geoMap=new maplibre.Map({container:'map',style:{version:8,sources:{},layers:[background]},bounds:WORLD,minZoom:MIN_ZOOM,maxZoom:18,attributionControl:false,dragRotate:false,pitchWithRotate:false,touchPitch:false,renderWorldCopies:false});
    geoMap.setMinZoom(reach(geoMap));
    window.__earthcraftMap=geoMap;  // for the browser checks, like __earthcraftPreview
    geoMap.keyboard.disable();geoMap.touchZoomRotate.disableRotation();
    const canvas=geoMap.getCanvas();canvas.tabIndex=-1;canvas.setAttribute('aria-hidden','true');canvas.removeAttribute('role');
    layer=builtLayer(maplibre,geoMap,{colors:()=>({built:color('green'),basic:color('amber'),building:color('gray')}),
      opacity:['interpolate',['linear'],['zoom'],5,.85,8,.6,13,.3]});  // solid far out, where a place is a few pixels; streets stay readable close up
    if(progress)layer.setPages(progress.pages.features);
    if(chicago)layer.setArea(chicago);
    geoMap.on('style.load',()=>{layer.add();drawSquares();});
    geoMap.on('move',updateControls);
    geoMap.on('resize',()=>{geoMap.setMinZoom(reach(geoMap));updateControls();});
    geoMap.on('movestart',()=>{document.body.dataset.camera='moving';});
    geoMap.on('idle',()=>{document.body.dataset.camera='idle';});
    geoMap.on('moveend',()=>{void drawLooseTiles();});
    geoMap.on('error',event=>{if(event.sourceId!=='built')mapTrouble();});
    geoMap.on('click',({lngLat})=>{
      // Far out a click on a built place flies in to it. Closer, it opens the tile there.
      const place=geoMap.getZoom()<9&&placeAt(lngLat);
      if(!place)void openTile(lngLat);
      else if(place.id===CHICAGO)geoMap.flyTo({center:lngLat,zoom:11,duration:calm.matches?0:1600,essential:true});
      else tourTo(stops.indexOf(place));
    });
    geoMap.on('mousemove',({lngLat,point})=>{
      const place=placeAt(lngLat),far=geoMap.getZoom()<9,tip=$('map-tip');
      canvas.style.cursor=place?'pointer':'';
      hover(lngLat);
      tip.hidden=!place||!far;
      if(!tip.hidden){
        tip.textContent=place.state==='building'?'Building now':`${place.id===CHICAGO?chicago.name+' · ':''}${number(place.tiles)} tiles · ${ago(place.at)}`;
        tip.style.transform=`translate(${point.x+14}px,${point.y+14}px)`;
      }
    });
    geoMap.on('mouseout',()=>{$('map-tip').hidden=true;hover(null);});
    updateControls();
    const response=await styleRequest;
    if(!response.ok)throw Error('Street map unavailable');
    const style=await response.json();
    for(const item of style.layers){  // quiet geography under the built tiles
      if(item.type==='background')item.paint['background-color']='#ecebe3';
      if(item.id==='water')item.paint['fill-color']='#c9dce1';
      if(item.type==='symbol'&&item.layout?.['text-field'])
        item.paint={...item.paint,'text-color':item.id.startsWith('place_')?'#414d47':'#617069','text-halo-color':'#f6f3eb','text-halo-width':1};
    }
    // A full swap, never a diff: a diff drops the built layer without firing style.load, which adds it again.
    geoMap.setStyle(style,{diff:false});
    geoMap.once('idle',()=>{document.body.dataset.basemap='ready';$('basemap-state').hidden=true;$('map-attribution').hidden=false;});
  }catch(error){console.warn(error);mapTrouble();}
}
function mapTrouble(){
  if(document.body.dataset.basemap==='ready')return;
  document.body.dataset.basemap='unavailable';$('basemap-state').hidden=false;
  $('basemap-state').textContent=geoMap?'Street map unavailable. Built places are still shown.':'The map could not be loaded here. Search still works.';
}

// Coordinates answer at once; anything else is asked of OpenStreetMap's Nominatim.
const geocode=geocoder();
async function findLocation(query){
  const point=parseCoordinates(query);
  if(point)return point;
  if(!query.trim())throw new Error('Enter a place, an address or latitude, longitude.');
  const found=await geocode(query);
  if(found)return found;
  throw new Error('No place called “'+query.trim()+'” was found.');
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
// The tile being built, or with ids the whole set going in with it (its decoys and further batches).
function showTarget(located,ids=[]){
  square('target',!located?[]:ids.length?[...new Set(ids)].map(id=>{const [tx,tz]=id.split('_').map(Number);return {...located,tile:{tx,tz}};}):[located]);
}
function openBuildCard(build){
  if(building)return;
  pendingBuild=build;
  $('build-card').hidden=false;$('build-eta').hidden=true;$('build-steps').replaceChildren();
  showTarget(build.located);
  if(geoMap&&build.located){const [lng,lat]=build.lonlat;geoMap.easeTo({center:[lng,lat],zoom:Math.max(geoMap.getZoom(),13),duration:300});}
  if(build.mine)return showBuilt(build.mine,build.result.status==='published');
  const {name,status}=build;
  const outdated=status==='outdated';
  $('build-title').textContent=name;
  $('build-lede').textContent=outdated?`Built without ${lacking(build.result.stale).join(' or ')}. Your browser can rebuild it with them.`
    :'Not built yet. Your browser can build it now.';
  $('build-result').hidden=true;$('build-start').hidden=false;$('build-start').disabled=false;$('build-start').textContent=outdated?'Rebuild it':'Build it';builtTile=null;
}
// Tiles built here stay on this device until they are added or discarded (kept-tiles.mjs).
const kept=keptTiles();
const drawKept=async()=>square('kept',(await kept.list()).map(tile=>tile.located));
// A finished tile, just built or kept from before: its blocks, and the choice to add it or discard it.
function showBuilt(tile,published=false){
  builtTile=tile;
  const send=$('build-send'),discard=$('build-discard');
  $('build-title').textContent=tile.name;
  $('build-lede').textContent=published?'This place is in the world now. Your own build is still here.':'Only you can see this.';
  $('build-privacy').textContent=published?'':`Adding it publishes it with ${tile.simple?SIMPLE_DECOYS:DECOYS} random tiles from across this area, so it cannot be traced to you.`;
  $('build-kept').textContent=tile.stored===false?'Kept only while this tab is open: this browser has no room to store it.':'Kept on this device until you add it or discard it.';
  send.hidden=published;send.disabled=false;send.textContent='Add to the world';
  discard.hidden=false;discard.disabled=false;discard.textContent='Discard this tile';delete discard.dataset.sure;
  $('build-start').hidden=true;$('build-more').hidden=true;$('build-result').hidden=false;
  const {tx,tz}=tile.located.tile;
  // The whole tile, the same square the map outlines.
  showCell($('build-preview'),{area:[tx*512,tz*512,512],...localSource(tile.files)}).catch(error=>console.warn(error));
}
function closeBuildCard(){if(building)return;pendingBuild=null;$('build-card').hidden=true;showTarget(null);}
let liveModule=null;
const liveView=()=>liveModule??=import('./build-live.mjs?v=live-3');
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
  building=true;builtTile=null;let finished=null;$('build-start').hidden=true;$('build-close').disabled=true;$('build-result').hidden=true;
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
    // The tile takes shape on screen as the generator makes each layer (build-live.mjs), with the time left.
    const canvas=$('build-live'),line=$('build-eta'),notes={ground:'Laying the ground',roads:m=>`Scanning ${number(m.count)} roads`,
      buildings:m=>`Raising ${number(m.count)} buildings`,trees:m=>m.count?`Planting ${number(m.count)} trees`:'Planting trees',chunks:m=>`Writing chunks · ${number(m.done)} of ${number(m.total)}`};
    const seconds=()=>performance.now()/1000,eta=buildEta({history:loadTimes(),now:seconds()});
    canvas.hidden=false;$('build-card').dataset.live='';
    const live=liveView().then(module=>module.liveBuild(canvas,{page:located.id,tile:located.tile.id,lonlat}))
      .catch(error=>{console.warn(error);canvas.hidden=true;delete $('build-card').dataset.live;return null;});
    const tell=()=>{const reading=eta.read(seconds());line.textContent=describeEta(reading);live.then(view=>view?.eta(timeLeft(reading)));};
    tell();line.hidden=false;const timer=setInterval(tell,500);
    const onStage=message=>{
      if(message.name==='chunks')eta.chunks(message.meta.done,message.meta.total,seconds());
      live.then(view=>view?.stage(message));
      const note=notes[message.name];if(note)step(at,'active',typeof note==='function'?note(message.meta):note);
    };
    const onProgress=(text,phase)=>{
      eta.phase(phase,seconds());step(at,'active',text);
      live.then(view=>{if(phase==='restart')view?.restart();view?.note(text);});
    };
    try{
      const built=await buildTile({page:located.id,tile:located.tile.id,onStage},onProgress);
      saveTimes(eta.times());
      // Kept before anything else can go wrong; only sending or discarding it removes it.
      finished={located,name,lonlat,simple:isSimple(built.files),files:built.files};
      finished.stored=await kept.keep(finished);void drawKept();
      step(at,'active',`${number(built.summary.chunks)} chunks`);
      // Let the last layers finish appearing before the finished blocks replace them (at most 8 s).
      await Promise.race([live.then(view=>view?.settled()),new Promise(resolve=>setTimeout(resolve,8000))]);
      step(at,'done',`${number(built.summary.chunks)} chunks`);
    }finally{clearInterval(timer);line.hidden=true;live.then(view=>view?.dispose());canvas.hidden=true;delete $('build-card').dataset.live;}
    showBuilt(finished);
  }catch(error){step(at,'failed',error.message);$('build-lede').textContent='';$('build-start').hidden=false;$('build-start').textContent='Try again';}
  finally{stop();building=false;$('build-close').disabled=false;}
};
$('build-send').onclick=async()=>{
  if(!builtTile||building)return;
  const tile=builtTile,{located,simple,lonlat}=tile;
  building=true;$('build-send').disabled=true;$('build-close').disabled=true;$('build-discard').disabled=true;
  try{
    // The page may need planning again before the gateway takes the tile: wait for that here, as a build does.
    const sent=await sendTile({page:located.id,tile:located.tile.id,simple,lonlat,
      planned:async()=>!needsPlan(await lookupTile(lonlat[0],lonlat[1],atlasData)),
      onWait:()=>{$('build-privacy').textContent='This area is being mapped again first. Your tile is added as soon as that is done, usually within minutes. Keep this tab open, or come back later: the tile stays on this device.';}});
    if(sent.status==='waiting')throw Error('This area has to be mapped again before the tile can be added. The tile stays here; come back later to add it.');
    if(sent.status!=='building')throw Error(sent.status==='not-configured'?'Adding tiles is not open yet.':sent.error);
    await kept.remove(located.id,located.tile.id);void drawKept();
    $('build-send').hidden=true;$('build-discard').hidden=true;$('build-kept').textContent='';$('build-more').hidden=false;$('build-more').disabled=false;
    $('build-lede').textContent='Being added. It joins the map within the hour.';rememberSent(located);
    $('build-privacy').textContent=sent.tiles?`Built with ${sent.tiles-1} other tiles of this area.`:'';
    tile.ids=sent.ids;showTarget(located,tile.ids);
  }catch(error){$('build-privacy').textContent=error.message;$('build-send').disabled=false;$('build-send').textContent='Try adding it again';}
  finally{building=false;$('build-close').disabled=false;$('build-discard').disabled=false;}
};
// Discarding asks once more: the tile is gone from this device after it.
$('build-discard').onclick=async()=>{
  if(!builtTile||building)return;
  const discard=$('build-discard'),{located}=builtTile;
  if(!('sure' in discard.dataset)){discard.dataset.sure='';discard.textContent='Discard it? Press again to delete it from this device';return;}
  await kept.remove(located.id,located.tile.id);void drawKept();builtTile=null;
  // Back to the offer to build it, where there is one.
  if(pendingBuild&&buildable(pendingBuild.result))openBuildCard({...pendingBuild,mine:null});else closeBuildCard();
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
let searchToken=0;
$('location-search').onsubmit=async event=>{
  event.preventDefault();
  const token=++searchToken;
  showResult('Searching…');
  try{
    const location=await findLocation($('location-query').value);
    if(token!==searchToken)return;
    const [lng,lat]=location.coordinates;
    geoMap?.jumpTo({center:[lng,lat],zoom:Math.max(geoMap.getZoom(),13)});
    await answerAt(lng,lat,shortName(location.name),token);
  }catch(error){if(token===searchToken)showResult(error.message);}
};

const zoomBy=delta=>geoMap?.zoomTo(geoMap.getZoom()+delta,{duration:calm.matches?0:200});
$('zoom-in').onclick=()=>zoomBy(1);
$('zoom-out').onclick=()=>zoomBy(-1);
$('zoom-reset').onclick=()=>geoMap?.fitBounds(WORLD,{duration:0});
$('panel-close').onclick=()=>{if(document.body.dataset.section==='cell')closeTile();else setPanel(false);$('map').focus();};
$('about-open').onclick=()=>setPanel(true,'about');
$('map').addEventListener('keydown',event=>{
  if(!geoMap||event.target!==$('map'))return;
  const pan={ArrowLeft:[-80,0],ArrowRight:[80,0],ArrowUp:[0,-80],ArrowDown:[0,80]}[event.key];
  if(pan){geoMap.panBy(pan,{duration:0});hover(geoMap.getCenter());}
  else if(event.key==='+'||event.key==='=')zoomBy(1);
  else if(event.key==='-')zoomBy(-1);
  else if(event.key==='Enter')void openTile(geoMap.getCenter());
  else if(event.key==='Escape')closeTile();
  else return;
  event.preventDefault();
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>layer?.redraw());
setPanel(false,'cell');
startMap();
refreshProgress();
void drawKept();
