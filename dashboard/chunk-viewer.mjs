// 3D chunk viewer: reads Anvil region files over HTTP Range (anvil.mjs), meshes
// them (chunk-mesh.mjs) and draws with the vendored three.js build.
// blocks.html?base=<…/world/region/>&chunk=cx,cz&radius=r&view=orbit|iso|top|street&yaw=deg
// area=X,Z,size (blocks, as the map gives a cell or tile) loads exactly that square instead of chunk and radius.
// qa=1 adds a fixed-size, chrome-free deterministic capture that sets window.__earthcraftRender.
import * as THREE from './assets/vendor/three/three.module.min.js';
import {RegionClient,HF_REPO,hfRegionBase,chunkRegion,PINNED_REVISION,VIEW_CACHES} from './anvil.mjs?v=tiles-2';
import {BlockWorld,BlockRegistry,prepareChunk,meshChunk,raycast,setBlockId,refreshTops,copyChunk} from './chunk-mesh.mjs?v=blocks-3';
import {pageEnvelope,pageProjection,pageInverse,pageId} from './atlas.mjs?v=atlas-7';
import {frameInverse,frameForward} from './frame.mjs?v=frame-3';
import {FRAME} from './atlas-lookup.mjs?v=lookup-13';
import {CHICAGO} from './layers.mjs?v=layers-4';
import {archiveFetch} from './atlas-range.mjs';

export const WATER_TOWER_BLOCK=[32,33];// Inherited frame: easting 0, northing 0 → X 32, Z 33.
export const MAX_RADIUS=16,VIEWS=['orbit','iso','top','street'];
const ISO_PITCH=35.264,D2R=Math.PI/180,SKY=0xc9d9e3;
const DEFAULT_PITCH={orbit:40,iso:ISO_PITCH,top:90,street:-10};
const DEFAULT_YAW={orbit:45,iso:45,top:0,street:0};
// The atlas dimension spans Y -2032..2031; high-ground pages drop sea level to Y -2048 to fit, so their ground lies far below -64.
export const MIN_Y=-2032,MAX_Y=2031;
// With no place in the URL the viewer opens on a full-detail tiles/v2 tile (scans, trees, facades,
// ground cover) instead of the original Water Tower capture.
export const FEATURED={tile:'-6_-23',block:[-2680,-11380],radius:5,view:'iso',yaw:200};
export const tileBase=id=>`https://huggingface.co/datasets/${HF_REPO}/resolve/main/${CHICAGO}/${id}/region/`;

export function parseViewerParams(search,href=globalThis.location?.href||'http://localhost/'){
  const q=new URLSearchParams(search),pair=name=>{const v=q.get(name);if(v===null||v==='')return null;const parts=v.split(',').map(s=>s.trim());if(parts.length!==2||!parts.every(s=>/^-?\d{1,8}$/.test(s)))throw Error(`${name} must be two integers, such as ${name}=2,2.`);return parts.map(Number);};
  const number=(name,lo,hi)=>{const v=q.get(name);if(v===null||v==='')return null;const n=Number(v);if(!Number.isFinite(n))throw Error(name+' must be a number.');return Math.max(lo,Math.min(hi,n));};
  const featured=!['base','revision','layout','region','chunk','block','area'].some(name=>q.get(name));
  const revision=q.get('revision')||PINNED_REVISION,custom=featured?tileBase(FEATURED.tile):q.get('base');
  const base=custom?new URL(custom,href).href:hfRegionBase(revision);
  const layout=featured?'flat-auto':q.get('layout')||'bucketed';
  if(!['bucketed','flat','flat-packed','flat-auto'].includes(layout))throw Error('Unknown region layout.');
  const region=pair('region'),chunk=pair('chunk'),block=pair('block'),areaText=q.get('area');
  let center,area=null;
  if(areaText){
    const parts=areaText.split(',').map(s=>s.trim());
    if(parts.length!==3||!parts.every(s=>/^-?\d{1,8}$/.test(s))||Number(parts[2])<1)throw Error('area must be block X, block Z and a size, such as area=-65280,-1536,256.');
    area=areaWindow(parts.map(Number));
  }
  if(area)center=windowCenter(area);
  else if(chunk){
    center=chunk;
    // chunk is absolute; a 0–31 pair outside the named region is read as an offset inside it.
    if(region&&(chunk[0]>>5!==region[0]||chunk[1]>>5!==region[1])&&chunk.every(v=>v>=0&&v<32))center=[region[0]*32+chunk[0],region[1]*32+chunk[1]];
  }else if(block)center=[block[0]>>4,block[1]>>4];
  else if(region)center=[region[0]*32+16,region[1]*32+16];
  else center=[FEATURED.block[0]>>4,FEATURED.block[1]>>4];
  // part=<v4 page part URL>&tile=X_Z: this tile's region is read from its stored member of the part (issue #157).
  const partUrl=q.get('part');let archive=null;
  if(partUrl){
    const url=new URL(partUrl,href);
    if(url.protocol!=='https:'||url.username||url.password)throw Error('part must be an https URL without credentials.');
    if(!/^-?\d{1,8}_-?\d{1,8}$/.test(q.get('tile')||''))throw Error('tile must be a tile id, such as tile=10_1.');
    archive={url:url.href,tile:q.get('tile')};
  }
  const hyper=(q.get('hyper')||'').split(';').filter(Boolean).slice(0,8).map(t=>{const p=t.split(',').map(s=>s.trim());if(p.length!==2||!p.every(s=>/^-?\d{1,8}$/.test(s)))throw Error('hyper must be block X,Z pairs, such as hyper=-2680,-11380.');return p.map(Number);});
  const frame=q.get('frame')||null;if(frame&&!/^(chicago|b\d{4}\/c\d{4})$/.test(frame))throw Error('frame must be chicago or an atlas page such as b0865/c0309.');
  const qa=q.get('qa')==='1',viewName=q.get('view'),view=VIEWS.includes(viewName)?viewName:featured?FEATURED.view:qa?'iso':'orbit';
  const radius=Math.round(number('radius',0,MAX_RADIUS)??(featured?FEATURED.radius:qa?2:3)),floor=number('floor',MIN_Y,MAX_Y);
  const yaw=number('yaw',-3600,3600)??(featured&&view===FEATURED.view?FEATURED.yaw:DEFAULT_YAW[view]);
  return {base,layout,custom:!!custom,revision,center,block,radius,area,archive,view,yaw,pitch:number('pitch',-89,90),
    width:Math.round(number('w',64,4096)??960),height:Math.round(number('h',64,4096)??640),qa,floor:floor===null?null:Math.round(floor),hyper,frame};
}
// Block X, Z ↔ WGS84 for the blocks on show: an atlas page's chart (its folder names the page) or Chicago's
// frame (the tiles/v2 layer and the original world). null for a custom source that names neither.
export function blockFrame({base='',archive=null,custom=false,frame=null}){
  const page=text=>{const m=/\bb(\d{4})\/c(\d{4})\b/.exec(text||'');return m?{band:Number(m[1]),column:Number(m[2])}:null;};
  const source=archive?.url||base;let address=null,chicago=false;
  if(frame)chicago=frame==='chicago',address=chicago?null:page(frame);
  else if(/\/tiles\/atlas\/v[34]\/ec1\//.test(source))address=page(source.split('/ec1/')[1]);
  else chicago=!custom||/\/tiles\/v2\//.test(base);
  if(chicago)return {name:'Chicago frame',toLonLat:frameInverse(FRAME),toBlock:frameForward(FRAME)};
  if(!address)return null;
  const e=pageEnvelope(address),project=pageProjection(address),inverse=pageInverse(address);
  return {name:pageId(address),toLonLat:(x,z)=>inverse(x+e.west,e.north-z),toBlock:(lon,lat)=>{const [east,north]=project(lon,lat);return [east-e.west,e.north-north];}};
}
// Reads a region of this page from its member of a v4 part: the viewer's own tile from the archive it was given,
// and each neighbour from the part that index.json beside the parts lists for it (issue #157). A region that no
// part lists, a part that cannot answer, and a missing or unreadable index all go to the v3 folder (`base`, the
// viewer's region folder when given). Undefined when there is no part (the reader's default fetch).
export function partFetch(archive,fetcher=(...a)=>globalThis.fetch(...a),base=null){
  if(!archive)return undefined;
  const readers=new Map(),indexUrl=new URL('index.json',archive.url).href;
  let index=null;
  // The part that holds tile, or null. The index is read once, and a bad index is no index.
  const partOf=tile=>{
    if(tile===archive.tile)return archive.url;
    index??=Promise.resolve().then(()=>fetcher(indexUrl,{credentials:'omit',cache:'no-cache'})).then(r=>r.ok?r.json():null).catch(()=>null);
    return index.then(data=>{
      const part=Array.isArray(data?.parts)?data.parts.find(p=>Array.isArray(p?.tiles)&&p.tiles.includes(tile)):null;
      return part&&/^part-\d{5}\.zip$/.test(part.name)?new URL(part.name,archive.url).href:null;
    });
  };
  return async(target,init={})=>{
    const url=String(target),m=/\/region\/r\.(-?\d+)\.(-?\d+)\.mcp$/.exec(new URL(url,globalThis.location?.href).pathname);
    if(!m||(base&&!url.startsWith(base)))return fetcher(target,init);
    const tile=`${m[1]}_${m[2]}`,partUrl=await partOf(tile);
    if(!partUrl)return fetcher(target,init);
    const key=`${partUrl} ${tile}`;
    if(!readers.has(key))readers.set(key,archiveFetch({fetch:fetcher,url:partUrl,member:`${tile}/region/r.${m[1]}.${m[2]}.mcp`,matches:()=>true}));
    return readers.get(key)(target,init);
  };
}
// A window is a square of chunks: its north-west chunk x, z and its side n.
export const radiusWindow=([cx,cz],radius)=>({x:cx-radius,z:cz-radius,n:2*radius+1});
// The chunks a block square covers, as the map names a cell or tile: X, Z of its north-west corner and its size.
export function areaWindow([bx,bz,size]){
  const x=Math.floor(bx/16),z=Math.floor(bz/16),n=Math.max(Math.ceil((bx+size)/16)-x,Math.ceil((bz+size)/16)-z);
  if(n>2*MAX_RADIUS+1)throw Error(`area covers at most ${(2*MAX_RADIUS+1)*16} blocks a side.`);
  return {x,z,n};
}
export const windowCenter=w=>[w.x+(w.n>>1),w.z+(w.n>>1)];
// Every chunk in the window, nearest its middle first.
export function windowChunks({x,z,n}){
  const mx=x+(n-1)/2,mz=z+(n-1)/2,out=[];
  for(let j=0;j<n;j++)for(let i=0;i<n;i++)out.push([x+i,z+j]);
  return out.sort((a,b)=>Math.hypot(a[0]-mx,a[1]-mz)-Math.hypot(b[0]-mx,b[1]-mz)||a[1]-b[1]||a[0]-b[0]);
}
export const spiral=(center,radius)=>windowChunks(radiusWindow(center,radius));
// Surroundings: rings of RING chunks a side are added around the square asked for, up to MAX_SPAN chunks across.
export const RING=8,MAX_SPAN=128;
// Faces this browser can keep on screen. Software rendering draws only the square asked for; phones and
// small-memory machines get less than desktops. The frame-time check in grow() stops sooner on a slow GPU.
export function faceBudget(gl,nav=globalThis.navigator,coarse=globalThis.matchMedia?.('(pointer: coarse)').matches){
  const info=gl?.getExtension?.('WEBGL_debug_renderer_info'),name=info?String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)):'';
  if(/swiftshader|llvmpipe|software|basic render/i.test(name))return 0;
  const memory=nav?.deviceMemory||4;
  return coarse||memory<4?1.5e6:memory<8?4e6:8e6;
}
// Viewer bounds of a window, relative to its centre chunk's corner (the mesh origin).
export function windowBounds(w,floorY,top){
  const [cx,cz]=windowCenter(w);
  return [new THREE.Vector3((w.x-cx)*16,floorY,(w.z-cz)*16),new THREE.Vector3((w.x+w.n-cx)*16,top,(w.z+w.n-cz)*16)];
}
// Cut-away floor: a few blocks below the low (2nd percentile) surface of loaded columns.
export function autoFloor(world){
  const tops=[];for(const c of world.chunks.values())for(const t of c.tops)if(t!==-32768)tops.push(t);
  if(!tops.length)return -64;tops.sort((a,b)=>a-b);return Math.max(MIN_Y,tops[Math.floor(tops.length*.02)]-4);
}

export class ChunkViewer{
  constructor(canvas,{qa=false}={}){
    this.canvas=canvas;this.qa=qa;
    THREE.ColorManagement.enabled=false;// Vertex colors are display sRGB already.
    this.renderer=new THREE.WebGLRenderer({canvas,antialias:true,preserveDrawingBuffer:qa,powerPreference:'high-performance'});
    this.renderer.outputColorSpace=THREE.LinearSRGBColorSpace;
    this.renderer.setPixelRatio(qa?1:Math.min(2,globalThis.devicePixelRatio||1));
    this.scene=new THREE.Scene();this.scene.background=new THREE.Color(SKY);
    this.perspective=new THREE.PerspectiveCamera(55,1,.1,4000);this.ortho=new THREE.OrthographicCamera(-1,1,1,-1,1,8000);
    this.opaque=new THREE.MeshBasicMaterial({vertexColors:true});
    this.clear=new THREE.MeshBasicMaterial({vertexColors:true,transparent:true,depthWrite:false});
    this.root=new THREE.Group();this.scene.add(this.root);this.meshes=new Map();
    this.highlight=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1.03,1.03,1.03)),new THREE.LineBasicMaterial({color:0x101410}));
    this.highlight.visible=false;this.scene.add(this.highlight);
    this.view='orbit';this.yaw=45;this.pitch=40;this.distance=160;this.zoom=1;this.orthoHeight=200;
    this.target=new THREE.Vector3(8,64,8);this.eye=new THREE.Vector3(8,66,8);
    this.bounds=new THREE.Box3(new THREE.Vector3(0,60,0),new THREE.Vector3(16,80,16));
    this.width=canvas.clientWidth||960;this.height=canvas.clientHeight||640;this.pending=false;this.onRender=null;
    this.inset=()=>({left:0,top:0,right:0,bottom:0});  // canvas pixels covered by page controls
  }
  setSize(w,h){this.width=Math.max(1,w);this.height=Math.max(1,h);this.renderer.setSize(this.width,this.height,false);this.requestRender();}
  camera(){return this.view==='iso'||this.view==='top'?this.ortho:this.perspective;}
  forward(yaw=this.yaw,pitch=this.pitch){const h=yaw*D2R,p=pitch*D2R;return new THREE.Vector3(Math.sin(h)*Math.cos(p),-Math.sin(p),-Math.cos(h)*Math.cos(p));}
  axes(){
    const dir=this.forward(),up=this.view==='top'?new THREE.Vector3(Math.sin(this.yaw*D2R),0,-Math.cos(this.yaw*D2R)):new THREE.Vector3(0,1,0);
    const right=new THREE.Vector3().crossVectors(dir,up).normalize(),screenUp=new THREE.Vector3().crossVectors(right,dir).normalize();return {dir,up,right,screenUp};
  }
  spanRadius(){return this.bounds.getSize(new THREE.Vector3()).length()/2;}
  setView(view,{yaw=this.yaw,pitch=DEFAULT_PITCH[view]}={}){this.view=view;this.yaw=yaw;this.pitch=pitch;}
  // Fit the camera to the loaded content for the current view and heading. points: optional
  // [x,y,z,…] samples of visible content in scene coordinates (falls back to the bounds corners).
  frame(street=null,points=null){
    // Fit into the part of the canvas no toolbar, panel or readout covers.
    const inset=this.inset(),w=Math.max(80,this.width-inset.left-inset.right),h=Math.max(80,this.height-inset.top-inset.bottom);
    const b=this.focus||this.bounds,center=b.getCenter(new THREE.Vector3()),size=b.getSize(new THREE.Vector3());
    if(this.view==='street'){if(street)this.eye.copy(street);return;}
    if(this.view==='orbit'){
      // Bounding-sphere fit; very tall towers count up to 1.2× the horizontal half-extent.
      const horizontal=Math.hypot(size.x,size.z)/2,height=Math.min(size.y,horizontal*1.2),t=Math.tan(this.perspective.fov*D2R/2);
      const fov=2*Math.atan(t*Math.min(h,w)/this.height);  // the open area's field of view
      this.target.set(center.x,b.min.y+height*.35,center.z);
      this.distance=Math.max(24,Math.hypot(horizontal,height/2)/Math.sin(fov/2)*.92);return;
    }
    this.zoom=1;const {right,screenUp}=this.axes();
    if(!points?.length){points=[];for(let i=0;i<8;i++)points.push(i&1?b.max.x:b.min.x,i&2?b.max.y:b.min.y,i&4?b.max.z:b.min.z);}
    let x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity;const p=new THREE.Vector3();
    for(let i=0;i<points.length;i+=3){p.set(points[i],points[i+1],points[i+2]).sub(center);const u=p.dot(right),v=p.dot(screenUp);x0=Math.min(x0,u);x1=Math.max(x1,u);y0=Math.min(y0,v);y1=Math.max(y1,v);}
    const perPixel=Math.max((y1-y0)/h,(x1-x0)/w)*1.03;  // world units per screen pixel
    this.orthoHeight=perPixel*this.height;
    // Centre the content in the open area: shift the camera by half the uneven insets.
    this.target.copy(center).addScaledVector(right,(x0+x1)/2-(inset.left-inset.right)/2*perPixel)
      .addScaledVector(screenUp,(y0+y1)/2+(inset.top-inset.bottom)/2*perPixel);
  }
  updateCamera(){
    const aspect=this.width/this.height,span=this.spanRadius();
    if(this.view==='orbit'||this.view==='street'){
      const cam=this.perspective;cam.aspect=aspect;cam.up.set(0,1,0);
      if(this.view==='orbit'){
        cam.fov=55;const dir=this.forward();cam.position.copy(this.target).addScaledVector(dir,-this.distance);cam.lookAt(this.target);
        cam.near=Math.max(.2,this.distance/400);cam.far=this.distance+span*3+200;
        this.scene.fog=new THREE.Fog(SKY,this.distance+span*.6,this.distance+span*2.6);
      }else{
        cam.fov=72;cam.position.copy(this.eye);cam.lookAt(this.eye.clone().add(this.forward()));cam.near=.1;cam.far=span*3+200;
        this.scene.fog=new THREE.Fog(SKY,Math.max(96,span*.8),Math.max(320,span*2.6));
      }
      cam.updateProjectionMatrix();
    }else{
      const cam=this.ortho,{dir,up}=this.axes(),half=this.orthoHeight/this.zoom/2;
      cam.up.copy(up);cam.position.copy(this.target).addScaledVector(dir,-(span+400));cam.lookAt(this.target);
      cam.left=-half*aspect;cam.right=half*aspect;cam.top=half;cam.bottom=-half;cam.near=1;cam.far=2*span+800;cam.updateProjectionMatrix();
      this.scene.fog=null;
    }
  }
  requestRender(){if(this.pending)return;this.pending=true;requestAnimationFrame(()=>{this.pending=false;this.renderNow();});}
  renderNow(){this.updateCamera();this.renderer.render(this.scene,this.camera());this.onRender?.();}
  setChunk(key,data){
    this.removeChunk(key);const list=[];
    for(const [buf,material,order] of [[data.opaque,this.opaque,0],[data.transparent,this.clear,1]]){
      if(!buf.vertices)continue;
      const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.BufferAttribute(buf.positions,3));g.setAttribute('color',new THREE.BufferAttribute(buf.colors,4,true));g.setIndex(new THREE.BufferAttribute(buf.indices,1));g.computeBoundingSphere();
      const mesh=new THREE.Mesh(g,material);mesh.matrixAutoUpdate=false;mesh.renderOrder=order;this.root.add(mesh);list.push(mesh);
    }
    this.meshes.set(key,list);
  }
  removeChunk(key){for(const m of this.meshes.get(key)||[]){this.root.remove(m);m.geometry.dispose();}this.meshes.delete(key);}
  clearChunks(){for(const key of [...this.meshes.keys()])this.removeChunk(key);}
  ray(clientX,clientY){
    const rect=this.canvas.getBoundingClientRect(),ndc=new THREE.Vector2((clientX-rect.left)/rect.width*2-1,-(clientY-rect.top)/rect.height*2+1);
    this.updateCamera();const caster=new THREE.Raycaster();caster.setFromCamera(ndc,this.camera());return caster.ray;
  }
  pick(world,clientX,clientY,{floorY,originX,originZ}){
    const ray=this.ray(clientX,clientY),box=this.bounds.clone().expandByScalar(1);let start=ray.origin.clone();
    if(!box.containsPoint(start)){const hit=ray.intersectBox(box,new THREE.Vector3());if(!hit)return null;start=hit.addScaledVector(ray.direction,-.01);}
    return raycast(world,[start.x,start.y,start.z],[ray.direction.x,ray.direction.y,ray.direction.z],{maxDistance:box.getSize(new THREE.Vector3()).length()+4,floorY,offsetX:originX,offsetZ:originZ});
  }
  // The square asked for, outlined at ground height and drawn over everything, once surroundings load around it.
  setOutline(box,y){
    if(this.outline){this.scene.remove(this.outline);this.outline.geometry.dispose();this.outline=null;}
    if(!box)return;
    const p=[[box.min.x,box.min.z],[box.max.x,box.min.z],[box.max.x,box.max.z],[box.min.x,box.max.z]],v=[];
    for(let i=0;i<4;i++){const a=p[i],b=p[(i+1)%4];v.push(a[0],y,a[1],b[0],y,b[1]);}
    const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(v,3));
    this.outline=new THREE.LineSegments(g,this.outlineMaterial??=new THREE.LineBasicMaterial({color:0x101410,depthTest:false,transparent:true}));
    this.outline.renderOrder=3;this.scene.add(this.outline);this.requestRender();
  }
  showHighlight(hit,originX,originZ){this.highlight.visible=!!hit;if(hit)this.highlight.position.set(hit.x-originX+.5,hit.y+.5,hit.z-originZ+.5);this.requestRender();}
  // Pointer and keyboard camera controls.
  drag(dx,dy,mode){
    if(this.view==='orbit'){
      if(mode==='rotate'){this.yaw-=dx*.3;this.pitch=Math.max(5,Math.min(89,this.pitch+dy*.3));}
      else{const {right}=this.axes(),ground=new THREE.Vector3(Math.sin(this.yaw*D2R),0,-Math.cos(this.yaw*D2R)),k=this.distance*.0016;this.target.addScaledVector(right,-dx*k).addScaledVector(ground,dy*k);}
    }else if(this.view==='street'){this.yaw-=dx*.25;this.pitch=Math.max(-85,Math.min(85,this.pitch-dy*.25));}
    else if(mode==='rotate'){this.yaw-=dx*.3;}
    else{const {right}=this.axes(),ground=new THREE.Vector3(Math.sin(this.yaw*D2R),0,-Math.cos(this.yaw*D2R)),k=this.orthoHeight/this.zoom/this.height;this.target.addScaledVector(right,-dx*k).addScaledVector(ground,dy*k/Math.max(.2,Math.sin(this.pitch*D2R)));}
    this.requestRender();
  }
  zoomBy(factor){
    if(this.view==='orbit')this.distance=Math.max(6,Math.min(4000,this.distance*factor));
    else if(this.view==='street')this.walk((1-factor)*40,0,0);
    else this.zoom=Math.max(.2,Math.min(40,this.zoom/factor));
    this.requestRender();
  }
  walk(forward,strafe,up){
    const h=this.yaw*D2R,f=new THREE.Vector3(Math.sin(h),0,-Math.cos(h)),r=new THREE.Vector3(Math.cos(h),0,Math.sin(h));
    if(this.view==='street')this.eye.addScaledVector(f,forward).addScaledVector(r,strafe).add(new THREE.Vector3(0,up,0));
    else{const k=this.view==='orbit'?this.distance/40:this.orthoHeight/this.zoom/24;this.target.addScaledVector(f,forward*k).addScaledVector(r,strafe*k);}
    this.requestRender();
  }
}

export function installControls(viewer,canvas,{onHover,onTap,onKey}){
  const pointers=new Map();let mode='rotate',moved=0,last=null,pinch=null,hoverPending=null;
  canvas.addEventListener('contextmenu',e=>e.preventDefault());
  canvas.addEventListener('pointerdown',e=>{
    canvas.setPointerCapture?.(e.pointerId);pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});moved=0;
    mode=e.button===2||e.shiftKey?'pan':viewer.view==='iso'||viewer.view==='top'?'pan':'rotate';
    if(e.button===2&&(viewer.view==='iso'||viewer.view==='top'))mode='rotate';
    if(pointers.size===2){const [a,b]=[...pointers.values()];pinch={d:Math.hypot(a.x-b.x,a.y-b.y),x:(a.x+b.x)/2,y:(a.y+b.y)/2};}
  });
  canvas.addEventListener('pointermove',e=>{
    const p=pointers.get(e.pointerId);
    if(!p){if(e.pointerType==='mouse'){last=e;if(!hoverPending)hoverPending=requestAnimationFrame(()=>{hoverPending=null;onHover(last.clientX,last.clientY);});}return;}
    const dx=e.clientX-p.x,dy=e.clientY-p.y;p.x=e.clientX;p.y=e.clientY;moved+=Math.abs(dx)+Math.abs(dy);
    if(pointers.size===1)viewer.drag(dx,dy,mode);
    else if(pointers.size===2&&pinch){const [a,b]=[...pointers.values()],d=Math.hypot(a.x-b.x,a.y-b.y),x=(a.x+b.x)/2,y=(a.y+b.y)/2;if(d>0)viewer.zoomBy(pinch.d/d);if(viewer.view!=='street')viewer.drag(x-pinch.x,y-pinch.y,'pan');pinch={d,x,y};}
  });
  const end=e=>{if(!pointers.has(e.pointerId))return;pointers.delete(e.pointerId);if(pointers.size<2)pinch=null;if(moved<5&&pointers.size===0)onTap(e.clientX,e.clientY);};
  canvas.addEventListener('pointerup',end);canvas.addEventListener('pointercancel',e=>{pointers.delete(e.pointerId);pinch=null;});
  canvas.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse'&&!pointers.size)onHover(null);});
  canvas.addEventListener('wheel',e=>{e.preventDefault();viewer.zoomBy(Math.pow(1.0015,Math.max(-400,Math.min(400,e.deltaY*(e.deltaMode===1?33:1)))));},{passive:false});
  canvas.addEventListener('keydown',e=>{
    if(e.metaKey||e.ctrlKey||e.altKey)return;
    const k=e.key.length===1?e.key.toLowerCase():e.key,fast=e.shiftKey?4:1,v=viewer.view;let handled=true;
    if(onKey(k))handled=true;
    else if(v==='street'){
      if(k==='w'||k==='ArrowUp')viewer.walk(2*fast,0,0);else if(k==='s'||k==='ArrowDown')viewer.walk(-2*fast,0,0);else if(k==='a')viewer.walk(0,-2*fast,0);else if(k==='d')viewer.walk(0,2*fast,0);
      else if(k==='ArrowLeft')viewer.drag(40,0);else if(k==='ArrowRight')viewer.drag(-40,0);else if(k==='e')viewer.walk(0,0,fast);else if(k==='q')viewer.walk(0,0,-fast);
      else if(k==='PageUp')viewer.drag(0,20);else if(k==='PageDown')viewer.drag(0,-20);else handled=false;
    }else{
      if(k==='w')viewer.walk(fast,0,0);else if(k==='s')viewer.walk(-fast,0,0);else if(k==='a')viewer.walk(0,-fast,0);else if(k==='d')viewer.walk(0,fast,0);
      else if(k==='ArrowLeft')v==='orbit'?viewer.drag(-30,0,'rotate'):viewer.walk(0,-fast,0);else if(k==='ArrowRight')v==='orbit'?viewer.drag(30,0,'rotate'):viewer.walk(0,fast,0);
      else if(k==='ArrowUp')v==='orbit'?viewer.drag(0,15,'rotate'):viewer.walk(fast,0,0);else if(k==='ArrowDown')v==='orbit'?viewer.drag(0,-15,'rotate'):viewer.walk(-fast,0,0);
      else if(k==='q')viewer.drag(-50,0,'rotate');else if(k==='e')viewer.drag(50,0,'rotate');
      else if(k==='+'||k==='=')viewer.zoomBy(1/1.25);else if(k==='-'||k==='_')viewer.zoomBy(1.25);else handled=false;
    }
    if(handled)e.preventDefault();
  });
}

const fmt=n=>Number(n).toLocaleString('en-US');
const bytes=n=>n>=1048576?(n/1048576).toFixed(2)+' MiB':(n/1024).toFixed(1)+' KiB';
const nextFrame=()=>new Promise(resolve=>requestAnimationFrame(()=>resolve()));
const COVER={loaded:'#285b3e',absent:'#ecebe3',pending:'#98691e',error:'#a24432'};

export function installBlocksPage(doc=document){
  const $=id=>doc.getElementById(id);
  let params;
  const report=value=>{window.__earthcraftRender=value;doc.body.dataset.render=value.status;};
  try{params=parseViewerParams(location.search);}catch(error){$('viewer-status').textContent=error.message;report({status:'error',error:error.message,chunks_loaded:0,blocks:0,missing:0});return;}
  const canvas=$('viewer'),wrap=$('viewer-wrap');let viewer;
  if(params.qa){canvas.style.width=params.width+'px';canvas.style.height=params.height+'px';}
  try{viewer=new ChunkViewer(canvas,{qa:params.qa});}
  catch(error){const message='WebGL is unavailable, so the 3D block view cannot be drawn.';$('viewer-status').textContent=message;wrap.setAttribute('aria-busy','false');report({status:'error',error:message,chunks_loaded:0,blocks:0,missing:0});return;}
  if(params.qa)viewer.setSize(params.width,params.height);
  // Controls float over the canvas: measure what each covers so framing uses the open area.
  if(!params.qa)viewer.inset=()=>{
    const c=canvas.getBoundingClientRect(),out={left:0,top:0,right:0,bottom:0};
    for(const el of doc.querySelectorAll('.viewer-tools,.viewer-readout,.details-panel')){
      const r=el.getBoundingClientRect();
      if(!r.width||!r.height||getComputedStyle(el).visibility==='hidden'||r.right<=c.left||r.left>=c.right||r.bottom<=c.top||r.top>=c.bottom)continue;
      if(r.height>c.height*.6&&r.left<=c.left+1)out.left=Math.max(out.left,r.right-c.left);           // side panel
      else if(r.top<=c.top+c.height/3)out.top=Math.max(out.top,r.bottom-c.top);                       // toolbar
      else out.bottom=Math.max(out.bottom,c.bottom-r.top);                                              // readout or bottom sheet
    }
    return out;
  };
  if(!params.qa){// the canvas follows its box; without this it keeps the 300 × 150 default and looks blurred
    new ResizeObserver(()=>viewer.setSize(wrap.clientWidth,wrap.clientHeight)).observe(wrap);viewer.setSize(wrap.clientWidth,wrap.clientHeight);
    new ResizeObserver(entries=>doc.documentElement.style.setProperty('--tools-height',entries[0].target.getBoundingClientRect().height+'px')).observe(doc.querySelector('.viewer-tools'));
  }
  canvas.addEventListener('webglcontextlost',e=>{e.preventDefault();$('viewer-status').textContent='The graphics context was lost. Reload the page to draw the blocks again.';});
  const client=new RegionClient({base:params.base,layout:params.layout,packs:params.custom?[]:VIEW_CACHES,fetch:partFetch(params.archive,undefined,params.base)}),registry=new BlockRegistry();
  let world=new BlockWorld(registry),state={center:params.center,radius:params.radius,win:params.area||radiusWindow(params.center,params.radius),area:Boolean(params.area),floor:params.floor,faces:0,blocks:0,loaded:0,floorY:-64,originX:0,originZ:0,statuses:new Map(),errors:[]},session=null,hover=null,pinned=null;
  viewer.setView(params.view,{yaw:params.yaw,pitch:params.pitch??DEFAULT_PITCH[params.view]});
  const setStatus=text=>{$('viewer-status').textContent=text;};
  const regionName=([rx,rz])=>client.url(rx,rz).split('/').pop();
  if(params.custom)$('source-note').textContent='Blocks are read from a custom source: '+params.base;
  else{
    const link=doc.createElement('a');link.href='https://huggingface.co/datasets/'+HF_REPO;link.textContent='Earthcraft dataset on Hugging Face';
    $('source-note').replaceChildren('Blocks are read straight from the ',link,params.revision===PINNED_REVISION?` (pinned revision ${PINNED_REVISION.slice(0,8)}), one chunk at a time; the Water Tower area comes from a byte-identical cache on this site.`:` (revision ${params.revision}), one chunk at a time.`);
  }

  function updateCamera(){
    const v=viewer,ox=state.originX,oz=state.originZ,heading=((Math.round(v.yaw)%360)+360)%360;
    $('readout-camera').textContent=v.view==='street'?`Eye X ${Math.floor(v.eye.x+ox)} · Y ${Math.floor(v.eye.y)} · Z ${Math.floor(v.eye.z+oz)} · heading ${heading}°`:`Target X ${Math.floor(v.target.x+ox)} · Z ${Math.floor(v.target.z+oz)} · heading ${heading}°`;
  }
  viewer.onRender=updateCamera;
  function describe(hit){return hit?`${hit.name} · X ${hit.x}, Y ${hit.y}, Z ${hit.z}`:'No block under the pointer';}
  function onHover(x,y){if(x===null){hover=null;if(!pinned){viewer.showHighlight(null);$('readout-block').textContent='Point at a block to name it';}return;}hover=viewer.pick(world,x,y,state);if(!pinned){viewer.showHighlight(hover,state.originX,state.originZ);$('readout-block').textContent=describe(hover);}}
  function onTap(x,y){pinned=viewer.pick(world,x,y,state);viewer.showHighlight(pinned,state.originX,state.originZ);$('readout-block').textContent=pinned?'Selected '+describe(pinned):'No block under the pointer';canvas.focus({preventScroll:true});if(hyper.on&&pinned)hyperBuild(pinned.x,pinned.z);}

  // Hyper building (docs/HYPER_BUILDING.md): one building at a time, rebuilt from its open records in this
  // browser only. The published tile is untouched; turning Hyper off restores it.
  const geo=blockFrame(params),hyper={on:false,originals:new Map(),built:[],busy:null,pending:params.hyper.slice()};
  let hyperLib=null;
  const loadHyper=()=>hyperLib??=Promise.all([import('./hyper-building.mjs?v=hyper-1'),import('./hyper-sources.mjs?v=hyper-1')]).then(([core,sources])=>({...core,...sources}));
  const reader={top:(x,z)=>world.top(x,z),name:(x,y,z)=>{const id=world.block(x,y,z);return id?registry.names[id].replace(/\[.*$/,''):'minecraft:air';},solid:(x,y,z)=>world.block(x,y,z)!==0};
  const NO_FRAME='This source names no map frame, so its buildings cannot be looked up.';
  const hyperReport=value=>{window.__earthcraftHyper=value;doc.body.dataset.hyperStatus=value.status;};
  function setHyper(on,{quiet=false}={}){
    hyper.on=on;$('hyper-toggle').setAttribute('aria-pressed',String(on));
    if(on){if(!quiet)setStatus(geo?'Select a building to rebuild it from its open records.':NO_FRAME);}
    else{hyper.busy?.abort();const had=hyper.built.length;restoreHyper();if(had)setStatus('Hyper buildings removed: the tile is as published.');}
    syncUrl();
  }
  function remeshKeys(keys){
    const all=new Set();for(const k of keys){const [cx,cz]=k.split(',').map(Number);for(let dz=-1;dz<=1;dz++)for(let dx=-1;dx<=1;dx++)all.add((cx+dx)+','+(cz+dz));}
    let top=viewer.bounds.max.y;
    for(const k of all){
      const [cx,cz]=k.split(',').map(Number),c=world.get(cx,cz);if(!c)continue;
      const m=meshChunk(world,cx,cz,{floorY:state.floorY,originX:state.originX,originZ:state.originZ});
      state.faces+=m.faces-(faceOf.get(k)?.faces||0);state.blocks+=m.blocks-(faceOf.get(k)?.blocks||0);faceOf.set(k,{faces:m.faces,blocks:m.blocks});viewer.setChunk(k,m);
      for(const t of c.tops)if(t+1>top)top=t+1;
    }
    viewer.bounds.max.y=top;viewer.requestRender();$('stat-blocks').textContent=fmt(state.blocks);$('stat-faces').textContent=fmt(state.faces);
  }
  function applyEdits(edits){
    const touched=new Set();
    for(const [k,[name,properties]] of edits){
      const [x,y,z]=k.split(',').map(Number);if(y<MIN_Y||y>MAX_Y)continue;
      const cx=x>>4,cz=z>>4,ck=cx+','+cz,chunk=world.get(cx,cz);if(!chunk)continue;
      if(!hyper.originals.has(ck))hyper.originals.set(ck,copyChunk(chunk));
      setBlockId(chunk,x&15,y,z&15,registry.id({name,properties:properties||undefined}));touched.add(ck);
    }
    for(const k of touched)refreshTops(world.get(...k.split(',').map(Number)));
    remeshKeys(touched);return touched.size;
  }
  function restoreHyper(){
    const keys=[...hyper.originals.keys()];for(const c of hyper.originals.values())world.set(c);
    hyper.originals.clear();hyper.built=[];$('hyper-panel').hidden=true;if(keys.length)remeshKeys(keys);
  }
  const buildingName=osm=>osm.tags.name||[osm.tags['addr:housenumber'],osm.tags['addr:street']].filter(Boolean).join(' ')||`OSM ${osm.type} ${osm.id}`;
  async function hyperBuild(bx,bz){
    if(!geo){setStatus(NO_FRAME);hyperReport({status:'error',error:NO_FRAME});return null;}
    hyper.busy?.abort();const controller=new AbortController(),signal=controller.signal;hyper.busy=controller;
    hyperReport({status:'building',at:[bx,bz]});
    try{
      const lib=await loadHyper(),[lon,lat]=geo.toLonLat(bx+.5,bz+.5),project=(lo,la)=>geo.toBlock(lo,la);
      setStatus(`Hyper: reading OpenStreetMap at X ${bx}, Z ${bz}…`);
      const osm=lib.parseOverpass(await lib.readOsm(lon,lat,{signal}),project,[bx+.5,bz+.5]);
      if(signal.aborted)return null;
      if(!osm){const message=`No OpenStreetMap building at X ${bx}, Z ${bz}.`;setStatus(message);hyperReport({status:'none',error:message});return null;}
      if(hyper.built.some(b=>b.osm.id===osm.id&&b.osm.type===osm.type)){setStatus(`${buildingName(osm)} is already rebuilt.`);hyperReport({...window.__earthcraftHyper,status:'done'});return null;}
      const outline=lib.cellsInRings(osm.rings),{g}=lib.survey(outline,reader);
      let cx=0,cz=0;for(const [x,z] of outline){cx+=x+.5;cz+=z+.5;}const [clon,clat]=geo.toLonLat(cx/outline.length,cz/outline.length);
      const inside=(lo,la)=>{const [x,z]=project(lo,la);return lib.insideRings(osm.rings,x,z);};
      setStatus(`Hyper: ${buildingName(osm)} · reading assessor records, Wikidata and street photos…`);
      const [assessor,wiki,photos]=await Promise.allSettled([lib.readAssessor(clon,clat,inside,{signal}),osm.tags.wikidata?lib.readWikidata(osm.tags.wikidata,{signal}):null,lib.readPhotos(clon,clat,{signal})]);
      if(signal.aborted)return null;
      const record=assessor.value||null,facts=record?.source==='cook'?lib.cookFacts(record.row):record?.source==='nyc'?lib.plutoFacts(record.row):{};
      const wikidata=wiki.value?lib.wikidataFacts(wiki.value):null;if(wikidata){facts.levels??=wikidata.levels;facts.height??=wikidata.height;}
      const pics=(photos.value||[]).map(p=>{const [x,z]=project(p.lon,p.lat);return {...p,x,z};});let measured=null,wallColour=null;
      if(pics.length){
        setStatus(`Hyper: ${buildingName(osm)} · measuring wall colour in ${pics.length} street photo${pics.length===1?'':'s'}…`);
        measured=lib.measureWallColour(pics,reader,lib.wallFaces(outline,reader,g),(x,z)=>lib.insideRings(osm.rings,x+.5,z+.5));
        if(measured.rgb)wallColour={rgb:measured.rgb,source:`Panoramax (${measured.photos.length} photo${measured.photos.length===1?'':'s'}, ${measured.samples} samples)`};
      }
      const plan=lib.planBuilding({rings:osm.rings,tags:osm.tags,parts:osm.parts,entrances:osm.entrances,shops:osm.shops,world:reader,facts,wallColour,seed:osm.id});
      applyEdits(plan.edits);
      const used=new Set((measured?.photos||[]).map(p=>p.id));
      const built={at:[bx,bz],osm:{id:osm.id,type:osm.type,tags:osm.tags,parts:osm.parts.length,entrances:osm.entrances.length},report:plan.report,facts,record:record&&{source:record.source,url:record.url,id:record.row.pin||record.row.bbl},
        wikidata:wikidata&&osm.tags.wikidata,photos:pics.filter(p=>used.has(p.id)).map(({id,author,licence,link,taken})=>({id,author,licence,link,taken})),photosRead:pics.length,
        failed:[['assessor',assessor],['Wikidata',wiki],['Panoramax',photos]].filter(([,r])=>r.status==='rejected').map(([n,r])=>`${n}: ${r.reason?.message||r.reason}`)};
      hyper.built.push(built);showHyper(built,lib);syncUrl();
      const main=plan.report.main,from=['OpenStreetMap',record&&(record.source==='cook'?'Cook County Assessor':'NYC PLUTO'),wikidata&&'Wikidata',built.photos.length&&'Panoramax'].filter(Boolean).join(', ');
      setStatus(`${buildingName(osm)} rebuilt from ${from}: ${main.storeys} storey${main.storeys===1?'':'s'}, ${main.shape} roof, ${fmt(plan.report.edits)} blocks.`+(built.failed.length?` Not read: ${built.failed.join('; ')}.`:''));
      hyperReport({status:'done',...built});
      return built;
    }catch(error){
      if(signal.aborted)return null;const message=error?.message||String(error);setStatus('Hyper build failed: '+message);hyperReport({status:'error',error:message});return null;
    }finally{if(hyper.busy===controller)hyper.busy=null;}
  }
  function showHyper(b,lib){
    const dl=$('hyper-facts'),row=(term,...parts)=>{const d=doc.createElement('div'),dt=doc.createElement('dt'),dd=doc.createElement('dd');dt.textContent=term;
      for(const p of parts){if(!p)continue;if(dd.childNodes.length)dd.append(' · ');if(typeof p==='string')dd.append(p);else{const a=doc.createElement('a');a.href=p.href;a.textContent=p.text;a.rel='noopener';dd.append(a);}}
      d.append(dt,dd);dl.append(d);};
    dl.replaceChildren();const r=b.report,main=r.main;
    row('Building',{href:`https://www.openstreetmap.org/${b.osm.type}/${b.osm.id}`,text:buildingName({...b.osm})},b.osm.parts?`${b.osm.parts} parts`:null);
    row('Storeys',r.volumes.map(v=>String(v.storeys)).join(', '),b.osm.tags['building:levels']?'OSM':b.facts.levels?(b.facts.source==='cook'?'assessor':b.facts.source==='nyc'?'PLUTO':'Wikidata'):'height');
    row('Height',`${r.volumes.map(v=>v.top).reduce((a,c)=>Math.max(a,c))} m`,main.height);
    row('Roof',r.volumes.map(v=>v.shape).join(', '),r.roofColour.block.replace(/_/g,' '),r.roofColour.source);
    row('Walls',r.walls.block.replace(/_/g,' ')+(r.walls.mix?` with ${r.walls.mix.replace(/_/g,' ')}`:''),r.walls.colour,r.walls.family);
    row('Entrances',`${r.entrances.placed} placed`,`${r.entrances.mapped} mapped`);
    if(b.record)row('Record',{href:b.record.url,text:b.record.source==='cook'?`Cook County PIN ${b.record.id}`:`NYC BBL ${b.record.id}`},b.facts.built?`built ${b.facts.built}`:null,r.chimney?'chimney':null,r.porch?'porch':null);
    if(b.wikidata)row('Wikidata',{href:`https://www.wikidata.org/wiki/${b.wikidata}`,text:b.wikidata});
    row('Photos',b.photosRead?`${b.photos.length} of ${b.photosRead} registered`:'none within reach',...b.photos.map((p,i)=>({href:p.link,text:`${i+1}: ${p.author}`})));
    const credit=[lib.LICENCES.osm,b.record&&lib.LICENCES[b.record.source],b.wikidata&&lib.LICENCES.wikidata,...new Set(b.photos.map(p=>`Panoramax photos, ${p.licence}`))].filter(Boolean);
    $('hyper-credit').textContent=credit.join(' · ')+'.';$('hyper-panel').hidden=false;
  }


  function drawCoverage(){
    const c=$('coverage'),w=state.win,n=w.n,cell=Math.max(4,Math.floor(204/n)),ctx=c.getContext('2d');c.width=c.height=n*cell;
    ctx.fillStyle='#f4f5f3';ctx.fillRect(0,0,c.width,c.height);const counts={loaded:0,absent:0,'no-region':0,error:0,pending:0};
    for(let j=0;j<n;j++)for(let i=0;i<n;i++){
      const s=state.statuses.get((w.x+i)+','+(w.z+j))||'pending',x=i*cell,y=j*cell;counts[s]=(counts[s]||0)+1;
      if(s==='no-region'){ctx.fillStyle='#ffffff';ctx.fillRect(x,y,cell,cell);ctx.strokeStyle='#8b9890';ctx.lineWidth=1;ctx.beginPath();for(let i=-cell;i<cell;i+=4){ctx.moveTo(x+Math.max(0,i),y+Math.max(0,-i));ctx.lineTo(x+Math.min(cell,i+cell),y+Math.min(cell,cell-i));}ctx.stroke();}
      else{ctx.fillStyle=COVER[s];ctx.fillRect(x,y,cell,cell);}
      ctx.strokeStyle='#ffffff';ctx.lineWidth=1;ctx.strokeRect(x+.5,y+.5,cell-1,cell-1);
    }
    const f=state.focus||w;ctx.strokeStyle='#26332c';ctx.lineWidth=2;ctx.strokeRect((f.x-w.x)*cell+1,(f.z-w.z)*cell+1,f.n*cell-2,f.n*cell-2);
    const summary=`${fmt(n*n)} chunks requested: ${fmt(counts.loaded)} loaded, ${fmt(counts.absent)} not stored, ${fmt(counts['no-region'])} without a region file, ${fmt(counts.error)} unreadable${counts.pending?', '+fmt(counts.pending)+' reading':''}.`;
    $('coverage-summary').textContent=summary;c.setAttribute('aria-label','Chunk coverage grid, north up. '+summary);return counts;
  }
  // Selecting a square moves the same window so that square is its centre.
  $('coverage').addEventListener('click',e=>{const c=$('coverage'),rect=c.getBoundingClientRect(),w=state.win,f=state.focus,i=Math.floor((e.clientX-rect.left)/rect.width*w.n),j=Math.floor((e.clientY-rect.top)/rect.height*w.n),dx=w.x+i-state.center[0],dz=w.z+j-state.center[1];if(dx||dz)load({...f,x:f.x+dx,z:f.z+dz},{area:state.area});});

  function streetEye(){
    // Stand at street level in the most open spot near the centre of the chosen chunk.
    const cx=state.center[0]*16+8,cz=state.center[1]*16+8,ground=state.floorY+5,low=(x,z)=>{const t=world.top(x,z);return t!==null&&t<=ground;};let best=null;
    for(let dz=-24;dz<=24;dz+=2)for(let dx=-24;dx<=24;dx+=2){
      if(!low(cx+dx,cz+dz))continue;let open=0;for(let j=-4;j<=4;j+=2)for(let i=-4;i<=4;i+=2)open+=low(cx+dx+i,cz+dz+j);
      const score=open-Math.hypot(dx,dz)*.25;if(!best||score>best.score)best={x:cx+dx,z:cz+dz,score};
    }
    const x=best?best.x:cx,z=best?best.z:cz,t=world.top(x,z)??ground;
    return new THREE.Vector3(x+.5-state.originX,t+1+1.62,z+.5-state.originZ);
  }
  function contentPoints(){
    // Column tops on a 4-block stride plus the floor corners, for tight orthographic framing.
    const out=[],f=state.focus||state.win,x0=f.x*16,z0=f.z*16,n=f.n*16;
    for(let z=0;z<=n;z+=4)for(let x=0;x<=n;x+=4){const t=world.top(x0+Math.min(x,n-1),z0+Math.min(z,n-1));if(t!==null)out.push(x0+x-state.originX,t+1,z0+z-state.originZ);}
    for(const c of world.chunks.values())if(c.sections.size&&c.cx>=f.x&&c.cz>=f.z&&c.cx<f.x+f.n&&c.cz<f.z+f.n)for(const [x,z] of [[0,0],[16,0],[0,16],[16,16]])out.push(c.cx*16+x-state.originX,state.floorY,c.cz*16+z-state.originZ);
    return out;
  }
  function setView(view,{reframe=true}={}){
    viewer.setView(view);doc.body.dataset.view=view;
    for(const b of doc.querySelectorAll('.view-switch button'))b.setAttribute('aria-pressed',String(b.dataset.view===view));
    if(reframe)viewer.frame(view==='street'?streetEye():null,contentPoints());viewer.requestRender();syncUrl();
  }
  function syncUrl(){
    if(params.qa)return;const q=new URLSearchParams(),w=state.focus;
    if(state.area)q.set('area',[w.x*16,w.z*16,w.n*16].join(','));else{q.set('chunk',state.center.join(','));q.set('radius',String(state.radius));}
    q.set('view',viewer.view);
    if(params.custom)q.set('base',params.base);else if(params.revision!==PINNED_REVISION)q.set('revision',params.revision);
    if(params.layout!=='bucketed')q.set('layout',params.layout);
    if(params.frame)q.set('frame',params.frame);
    const builds=hyper.built.map(b=>b.at.join(',')).concat(hyper.pending.map(p=>p.join(',')));if(builds.length)q.set('hyper',builds.join(';'));
    history.replaceState(null,'','?'+q.toString());
  }
  function stats(blocks,faces,regions){
    $('stat-center').textContent=`${state.center[0]}, ${state.center[1]} (blocks ${state.center[0]*16}, ${state.center[1]*16})`;
    $('stat-regions').textContent=regions.map(([rx,rz])=>{const h=client.headers.get(rx+','+rz);return regionName([rx,rz])+(h===null?' (not found)':h?` (${fmt(h.count)} chunks stored)`:'');}).join(', ');
    $('stat-blocks').textContent=fmt(blocks);$('stat-faces').textContent=fmt(faces);$('stat-requests').textContent=fmt(client.stats.requests);$('stat-bytes').textContent=bytes(client.stats.bytes);
    const unknown=[...registry.unknown];$('unknown-blocks').hidden=!unknown.length;$('unknown-blocks').textContent=unknown.length?'Drawn in a neutral color (no table entry): '+unknown.join(', ')+'.':'';
  }
  const faceOf=new Map();
  async function mesh(signal,{reframe=false}={}){
    viewer.clearChunks();faceOf.clear();if(reframe)viewer.setOutline(null);viewer.showHighlight(null);pinned=null;let blocks=0,faces=0,i=0;
    let top=state.floorY+8;for(const c of world.chunks.values())for(const t of c.tops)if(t+1>top)top=t+1;
    viewer.bounds.set(...windowBounds(state.win,state.floorY,top));viewer.focus=new THREE.Box3(...windowBounds(state.focus,state.floorY,top));
    if(reframe)viewer.frame(viewer.view==='street'?streetEye():null,contentPoints());  // chunks appear at their final size
    for(const [cx,cz] of windowChunks(state.win)){
      if(!world.get(cx,cz))continue;
      const m=meshChunk(world,cx,cz,{floorY:state.floorY,originX:state.originX,originZ:state.originZ});blocks+=m.blocks;faces+=m.faces;viewer.setChunk(cx+','+cz,m);faceOf.set(cx+','+cz,{faces:m.faces,blocks:m.blocks});
      if(++i%12===0&&!params.qa){viewer.requestRender();await nextFrame();if(signal?.aborted)return null;}
    }
    state.faces=faces;state.blocks=blocks;
    return {blocks,faces};
  }
  // The square in the map's terms: its north-west block X, Z and its size in metres.
  const place=()=>{const w=state.focus;return `X ${fmt(w.x*16)}, Z ${fmt(w.z*16)} · ${fmt(w.n*16)} × ${fmt(w.n*16)} m`;};
  async function load(win,{reframe=true,floor=null,area=false}={}){
    session?.abort();const controller=new AbortController(),signal=controller.signal;session=controller;
    const center=windowCenter(win),radius=win.n>>1;
    state={...state,win,focus:win,area,center,radius,floor,originX:center[0]*16,originZ:center[1]*16,statuses:new Map(),errors:[]};
    $('goto-x').value=String(center[0]);$('goto-z').value=String(center[1]);$('goto-radius').value=String(radius);
    if(![...$('goto-radius').options].some(o=>o.value===String(radius))){const o=doc.createElement('option');o.value=o.textContent=String(radius);$('goto-radius').append(o);$('goto-radius').value=String(radius);}
    const coords=windowChunks(win),regions=[...new Map(coords.map(c=>{const r=chunkRegion(...c);return [r.join(','),r];})).values()];
    for(const c of coords)state.statuses.set(c.join(','),'pending');drawCoverage();syncUrl();
    wrap.setAttribute('aria-busy','true');report({status:'loading'});
    setStatus(`Reading ${fmt(coords.length)} chunks at ${place()} from ${regions.map(regionName).join(', ')}…`);
    hyper.busy?.abort();hyper.originals.clear();hyper.built=[];$('hyper-panel').hidden=true;
    world=new BlockWorld(registry);let drawn=0;
    try{
      await client.loadChunks(coords,{signal,onChunk(r){
        if(signal.aborted)return;
        if(r.chunk)world.set(prepareChunk(r.chunk,registry));
        state.statuses.set(r.cx+','+r.cz,r.status==='ok'?'loaded':r.status);if(r.error)state.errors.push(`chunk ${r.cx}, ${r.cz}: ${r.error.message}`);
        if(++drawn%9===0)drawCoverage();
      }});
      if(signal.aborted)return;
      state.floorY=state.floor??autoFloor(world);$('floor-y').value=String(state.floorY);
      const counts=drawCoverage();
      const result=await mesh(signal,{reframe});if(!result||signal.aborted)return;
      stats(result.blocks,result.faces,regions);
      const missing=counts.absent+counts['no-region'];
      let message=counts.loaded?`${place()} · ${fmt(counts.loaded)} of ${fmt(coords.length)} chunks · ${fmt(result.blocks)} blocks above Y ${state.floorY}.`:counts['no-region']===coords.length?`No region file at this source covers ${place()}.`:`No stored chunks at ${place()}.`;
      if(missing&&counts.loaded)message+=` ${fmt(missing)} not stored.`;
      if(state.errors.length)message+=` ${fmt(state.errors.length)} could not be read (${state.errors[0]}).`;
      setStatus(message);wrap.setAttribute('aria-busy','false');
      viewer.renderNow();if(params.qa){await nextFrame();await nextFrame();}
      if(signal.aborted)return;
      state.loaded=counts.loaded;
      report({status:counts.loaded===0&&state.errors.length?'error':'done',chunks_requested:coords.length,chunks_loaded:counts.loaded,blocks:result.blocks,faces:result.faces,missing,errors:state.errors.length,
        error:state.errors[0]||null,floor_y:state.floorY,view:viewer.view,yaw:viewer.yaw,pitch:viewer.pitch,center_chunk:center,radius,window:win,regions:regions.map(regionName),base:params.base,requests:client.stats.requests,bytes:client.stats.bytes,unknown_blocks:[...registry.unknown]});
      if(hyper.pending.length&&counts.loaded){const list=hyper.pending;hyper.pending=[];setHyper(true,{quiet:true});for(const [x,z] of list){await hyperBuild(x,z);if(signal.aborted)return;}}
      if(!params.qa&&counts.loaded)await grow(signal,message);
    }catch(error){
      if(signal.aborted)return;
      const message=error?.message||String(error);setStatus('The blocks could not be read: '+message);wrap.setAttribute('aria-busy','false');drawCoverage();
      report({status:'error',error:message,chunks_requested:coords.length,chunks_loaded:0,blocks:0,missing:0});
    }finally{if(session===controller)session=null;}
  }

  // After the square asked for is drawn, surroundings fill in ring by ring while this browser has room:
  // the face budget (estimated from what is drawn so far) and the frame time on this GPU. The square stays
  // framed, outlined in the coverage grid and in the URL; the surroundings only add context.
  const budget=params.qa?0:faceBudget(viewer.renderer.getContext());
  async function grow(signal,message){
    let frameMs=0;
    // Outline the square at its median ground height.
    const tops=[];for(const [cx,cz] of windowChunks(state.focus))for(const t of world.get(cx,cz)?.tops||[])if(t!==-32768)tops.push(t);
    tops.sort((a,b)=>a-b);const groundY=(tops[tops.length>>1]??state.floorY)+1;
    while(budget&&!signal.aborted){
      const w=state.win,next={x:w.x-RING,z:w.z-RING,n:w.n+2*RING};
      const ring=windowChunks(next).filter(c=>!state.statuses.has(c.join(',')));
      if(next.n>MAX_SPAN||frameMs>28||state.faces+state.faces/Math.max(1,state.loaded)*ring.length>budget)break;
      for(const c of ring)state.statuses.set(c.join(','),'pending');
      state.win=next;drawCoverage();
      let added=0;
      await client.loadChunks(ring,{signal,onChunk(r){
        if(signal.aborted)return;
        if(r.chunk){world.set(prepareChunk(r.chunk,registry));added++;}
        state.statuses.set(r.cx+','+r.cz,r.status==='ok'?'loaded':r.status);
      }});
      if(signal.aborted)return;
      drawCoverage();
      if(!added)break;  // nothing stored around here: stop asking
      state.loaded+=added;
      let remeshed=false;
      if(!state.floor){// lower ground around the square (a river valley, the lake) would float above the cut
        const low=autoFloor(world);
        if(low<state.floorY){state.floorY=low;$('floor-y').value=String(low);const result=await mesh(signal);if(!result)return;remeshed=true;}
      }
      // The old edge is re-meshed too: its outer walls now face loaded neighbours.
      const edge=windowChunks(w).filter(([cx,cz])=>cx===w.x||cz===w.z||cx===w.x+w.n-1||cz===w.z+w.n-1);
      let i=0;
      for(const [cx,cz] of remeshed?[]:[...edge,...ring]){
        if(!world.get(cx,cz))continue;const key=cx+','+cz;
        const m=meshChunk(world,cx,cz,{floorY:state.floorY,originX:state.originX,originZ:state.originZ});
        state.faces+=m.faces-(faceOf.get(key)?.faces||0);state.blocks+=m.blocks-(faceOf.get(key)?.blocks||0);faceOf.set(key,{faces:m.faces,blocks:m.blocks});viewer.setChunk(key,m);
        if(++i%24===0){viewer.requestRender();await nextFrame();if(signal.aborted)return;}
      }
      let top=viewer.bounds.max.y;for(const [cx,cz] of ring)for(const t of world.get(cx,cz)?.tops||[])if(t+1>top)top=t+1;
      viewer.bounds.set(...windowBounds(next,state.floorY,top));
      const gl=viewer.renderer.getContext(),t0=performance.now();viewer.renderNow();gl.finish();frameMs=performance.now()-t0;
      viewer.setOutline(viewer.focus,groundY);
      setStatus(`${place()} · surroundings to ${fmt(next.n*16)} m · ${fmt(state.loaded)} chunks · ${fmt(state.blocks)} blocks above Y ${state.floorY}.`);
      $('stat-blocks').textContent=fmt(state.blocks);$('stat-faces').textContent=fmt(state.faces);
    }
    if(!signal.aborted)report({...window.__earthcraftRender,grown:{span_chunks:state.win.n,chunks_loaded:state.loaded,faces:state.faces,blocks:state.blocks,budget,frame_ms:Math.round(frameMs)}});
  }

  installControls(viewer,canvas,{onHover,onTap,onKey(k){
    const views={'1':'orbit','2':'iso','3':'top','4':'street'};
    if(views[k]){setView(views[k]);return true;}
    if(k==='r'){viewer.setView(viewer.view);setView(viewer.view);return true;}
    if(k==='Escape'){pinned=null;viewer.showHighlight(null);$('readout-block').textContent='Point at a block to name it';return true;}
    return false;
  }});
  for(const b of doc.querySelectorAll('.view-switch button'))b.onclick=()=>setView(b.dataset.view);
  $('hyper-toggle').onclick=()=>setHyper(!hyper.on);
  $('goto').addEventListener('submit',e=>{e.preventDefault();const x=Number($('goto-x').value),z=Number($('goto-z').value);if(!Number.isSafeInteger(x)||!Number.isSafeInteger(z)){setStatus('Enter whole-number chunk coordinates.');return;}load(radiusWindow([x,z],Number($('goto-radius').value)));});
  $('floor-form').addEventListener('submit',async e=>{e.preventDefault();const y=Number($('floor-y').value);if(!Number.isInteger(y)||y<MIN_Y||y>MAX_Y){setStatus(`Enter a whole-number Y between ${MIN_Y} and ${MAX_Y}.`);return;}state.floor=state.floorY=y;const result=await mesh();if(result){stats(result.blocks,result.faces,[...new Map(windowChunks(state.win).map(c=>{const r=chunkRegion(...c);return [r.join(','),r];})).values()]);viewer.frame(viewer.view==='street'?streetEye():null,contentPoints());viewer.requestRender();setStatus(`Cut away below Y ${y} · ${fmt(result.blocks)} blocks drawn.`);}});
  const setPanel=open=>{doc.body.dataset.panel=open?'open':'closed';$('panel-toggle').setAttribute('aria-expanded',String(open));};
  $('panel-toggle').onclick=()=>setPanel(doc.body.dataset.panel!=='open');$('panel-close').onclick=()=>{setPanel(false);$('panel-toggle').focus();};
  setPanel(false);
  doc.body.dataset.view=params.view;for(const b of doc.querySelectorAll('.view-switch button'))b.setAttribute('aria-pressed',String(b.dataset.view===params.view));
  load(state.win,{floor:params.floor,area:state.area});
  return {viewer,load,get world(){return world;},get state(){return state;}};
}

if(globalThis.document?.getElementById('viewer'))installBlocksPage();
