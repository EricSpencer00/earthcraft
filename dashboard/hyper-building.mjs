// Hyper building: one building of a loaded tile rebuilt in the browser from every open record of it,
// on the tile's own 1 m grid. Pure functions: the viewer (chunk-viewer.mjs) supplies the world and the
// records (hyper-sources.mjs); tests/hyper_building.mjs runs them in node. docs/HYPER_BUILDING.md is the spec.
//
// Block frame: X east, Z south (north is -Z). A cell (x, z) is the block column [x, x+1) × [z, z+1).
import {blockStyle} from './block-colors.mjs?v=blocks-3';

// ---------------------------------------------------------------- geometry
const key=(x,z)=>x+','+z;
// Cells whose centres fall inside the rings, even-odd (inner rings cut holes).
export function cellsInRings(rings){
  let z0=Infinity,z1=-Infinity;for(const r of rings)for(const p of r){z0=Math.min(z0,p[1]);z1=Math.max(z1,p[1]);}
  const out=[];if(!Number.isFinite(z0))return out;
  for(let z=Math.floor(z0-.5);z<=Math.ceil(z1);z++){
    const cz=z+.5,xs=[];
    for(const r of rings)for(let i=0,n=r.length;i<n;i++){const [ax,az]=r[i],[bx,bz]=r[(i+1)%n];if((az<=cz)!==(bz<=cz))xs.push(ax+(cz-az)/(bz-az)*(bx-ax));}
    xs.sort((a,b)=>a-b);
    for(let k=0;k+1<xs.length;k+=2)for(let x=Math.ceil(xs[k]-.5);x+.5<xs[k+1];x++)out.push([x,z]);
  }
  return out;
}
export function insideRings(rings,x,z){
  let inside=false;
  for(const r of rings)for(let i=0,n=r.length;i<n;i++){const [ax,az]=r[i],[bx,bz]=r[(i+1)%n];if((az<=z)!==(bz<=z)&&x<ax+(z-az)/(bz-az)*(bx-ax))inside=!inside;}
  return inside;
}
// Every edge of the rings: start, unit direction, length and the outward normal.
export function edges(rings){
  const out=[];
  for(const r of rings)for(let i=0,n=r.length;i<n;i++){
    const a=r[i],b=r[(i+1)%n],len=Math.hypot(b[0]-a[0],b[1]-a[1]);if(len<1e-6)continue;
    const ux=(b[0]-a[0])/len,uz=(b[1]-a[1])/len,mx=(a[0]+b[0])/2,mz=(a[1]+b[1])/2;
    let nx=uz,nz=-ux;if(insideRings(rings,mx+nx*.3,mz+nz*.3)){nx=-nx;nz=-nz;}
    out.push({ax:a[0],az:a[1],ux,uz,len,nx,nz});
  }
  return out;
}
// Nearest edge to a point and the distance along it.
export function nearestEdge(list,x,z){
  let best=null;
  for(const e of list){const s=Math.max(0,Math.min(e.len,(x-e.ax)*e.ux+(z-e.az)*e.uz)),d=Math.hypot(e.ax+e.ux*s-x,e.az+e.uz*s-z);if(!best||d<best.d)best={edge:e,s,d};}
  return best;
}
function hull(points){
  const p=[...points].sort((a,b)=>a[0]-b[0]||a[1]-b[1]),cross=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]),lo=[],up=[];
  for(const q of p){while(lo.length>1&&cross(lo[lo.length-2],lo[lo.length-1],q)<=0)lo.pop();lo.push(q);}
  for(const q of p.reverse()){while(up.length>1&&cross(up[up.length-2],up[up.length-1],q)<=0)up.pop();up.push(q);}
  return lo.slice(0,-1).concat(up.slice(0,-1));
}
// Smallest rectangle around the points: u runs along its long side (the ridge of a gable).
export function orientedBox(points){
  const h=hull(points);let best=null;
  for(let i=0;i<h.length;i++){
    const a=h[i],b=h[(i+1)%h.length],len=Math.hypot(b[0]-a[0],b[1]-a[1]);if(!len)continue;
    const ux=(b[0]-a[0])/len,uz=(b[1]-a[1])/len;let u0=Infinity,u1=-Infinity,v0=Infinity,v1=-Infinity;
    for(const [x,z] of h){const u=x*ux+z*uz,v=-x*uz+z*ux;u0=Math.min(u0,u);u1=Math.max(u1,u);v0=Math.min(v0,v);v1=Math.max(v1,v);}
    const area=(u1-u0)*(v1-v0);if(!best||area<best.area-1e-9)best={area,ux,uz,u0,u1,v0,v1};
  }
  if(!best)return null;
  let {ux,uz,u0,u1,v0,v1}=best;
  if(u1-u0<v1-v0){[ux,uz]=[-uz,ux];[u0,u1,v0,v1]=[v0,v1,-u1,-u0];}
  const uc=(u0+u1)/2,vc=(v0+v1)/2;
  return {ux,uz,halfL:(u1-u0)/2,halfW:(v1-v0)/2,local:(x,z)=>[x*ux+z*uz-uc,-x*uz+z*ux-vc]};
}

// ---------------------------------------------------------------- roofs
export const ROOF_SHAPES=['flat','gabled','half-hipped','hipped','pyramidal','skillion','gambrel','mansard','saltbox','round','dome','onion','cone'];
const GAMBREL=t=>t<.5?1-.8*t:1.2*(1-t);   // t from ridge (0) to eave (1): shallow upper slope, steep lower
// Height above the eave (metres) of each cell centre for a roof shape over a footprint.
// opts: {direction (compass degrees the slope faces, skillion), orientation ('along'|'across')}.
export function roofProfile(shape,cells,rings,roofH,opts={}){
  const pts=cells.map(([x,z])=>[x+.5,z+.5]),out=new Float64Array(cells.length);
  if(!cells.length||!(roofH>0)||shape==='flat')return out;
  const corners=[];for(const r of rings)for(const p of r)corners.push(p);
  const box=orientedBox(corners.length>=3?corners:cells.flatMap(([x,z])=>[[x,z],[x+1,z+1]]));
  if(!box)return out;
  const across=opts.orientation==='across',W=Math.max(.5,across?box.halfL:box.halfW),L=Math.max(.5,across?box.halfW:box.halfL);
  const uv=(x,z)=>{const [u,v]=box.local(x,z);return across?[v,u]:[u,v];};
  let dist=null,dmax=0;
  if(['hipped','mansard'].includes(shape)){
    const es=edges(rings);dist=pts.map(([x,z])=>{const n=nearestEdge(es,x,z);return n?n.d:0;});dmax=Math.max(.5,dist.reduce((m,v)=>v>m?v:m,0));
  }
  let pmin=Infinity,pmax=-Infinity,sx=0,sz=0;
  if(shape==='skillion'){
    if(Number.isFinite(opts.direction)){const t=opts.direction*Math.PI/180;sx=Math.sin(t);sz=-Math.cos(t);}
    else{sx=-box.uz;sz=box.ux;if(across){sx=box.ux;sz=box.uz;}}
    for(const [x,z] of pts){const p=x*sx+z*sz;pmin=Math.min(pmin,p);pmax=Math.max(pmax,p);}
  }
  for(let i=0;i<pts.length;i++){
    const [x,z]=pts[i],[u,v]=uv(x,z),tv=Math.min(1,Math.abs(v)/W),r=Math.min(1.5,Math.hypot(u/L,v/W));let f;
    switch(shape){
      case 'gabled':f=1-tv;break;
      case 'half-hipped':f=Math.min(1-tv,.5+(L-Math.abs(u))/W);break;
      case 'hipped':f=dist[i]/dmax;break;
      case 'pyramidal':f=Math.min(1-tv,1-Math.min(1,Math.abs(u)/L));break;
      case 'skillion':f=(pmax-(x*sx+z*sz))/Math.max(.5,pmax-pmin);break;
      case 'gambrel':f=GAMBREL(tv);break;
      case 'mansard':f=GAMBREL(1-dist[i]/dmax);break;
      case 'saltbox':{const ridge=-.3*W,side=v<ridge?W+ridge:W-ridge;f=1-Math.min(1,Math.abs(v-ridge)/side);break;}
      case 'round':f=Math.sqrt(Math.max(0,1-tv*tv));break;
      case 'dome':f=Math.sqrt(Math.max(0,1-r*r));break;
      case 'onion':f=Math.max(.65*Math.sqrt(Math.max(0,1-r*r))*(1+.4*(1-r)),Math.max(0,1-r/.2));break;
      case 'cone':f=Math.max(0,1-r);break;
      default:f=0;
    }
    out[i]=roofH*Math.max(0,Math.min(1,f));
  }
  return out;
}
// Roof height a shape implies over a half-width when no record or measurement gives one.
export function shapeHeight(shape,halfW){return ['dome','round'].includes(shape)?halfW:['onion','cone','pyramidal'].includes(shape)?Math.min(12,1.6*halfW):shape==='skillion'?Math.min(4,halfW*.4):Math.min(8,halfW*DEFAULT_PITCH);}
const SHAPE_ALIAS={hip:'hipped','half-hip':'half-hipped',gable:'gabled',pyramid:'pyramidal','lean-to':'skillion',conical:'cone',barrel:'round','side-hipped':'hipped'};
export const DEFAULT_PITCH=.6;   // rise per metre of half-width for a pitched roof with no measured or recorded height

// ---------------------------------------------------------------- colour and materials
function toLinear(c){c/=255;return c<=.04045?c/12.92:((c+.055)/1.055)**2.4;}
export function lab([r,g,b]){
  const R=toLinear(r),G=toLinear(g),B=toLinear(b);
  const f=t=>t>216/24389?Math.cbrt(t):(24389/27*t+16)/116;
  const x=f((.4124*R+.3576*G+.1805*B)/.95047),y=f(.2126*R+.7152*G+.0722*B),z=f((.0193*R+.1192*G+.9505*B)/1.08883);
  return [116*y-16,500*(x-y),200*(y-z)];
}
const dE=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1],a[2]-b[2]);
const NAMED={white:[240,240,236],black:[30,30,32],grey:[128,128,128],gray:[128,128,128],darkgrey:[80,80,80],darkgray:[80,80,80],lightgrey:[196,196,192],lightgray:[196,196,192],silver:[192,192,192],
  red:[170,45,40],darkred:[110,30,28],maroon:[110,30,35],brown:[120,80,52],tan:[200,170,120],beige:[220,205,170],cream:[238,228,196],ivory:[240,236,214],yellow:[226,196,80],orange:[210,120,50],
  pink:[226,160,170],salmon:[230,140,120],green:[80,120,60],darkgreen:[40,80,40],olive:[120,120,60],blue:[60,90,160],lightblue:[150,190,220],navy:[30,40,90],teal:[40,120,120],purple:[110,60,130],sandybrown:[220,160,100],
  terracotta:[180,100,70],brick:[150,70,55],copper:[80,160,130]};
export function parseColour(value){
  if(!value)return null;const s=String(value).trim().toLowerCase().replace(/[\s_-]/g,'');
  let m=/^#?([0-9a-f]{6})$/.exec(s);if(m){const n=parseInt(m[1],16);return [n>>16,n>>8&255,n&255];}
  m=/^#?([0-9a-f]{3})$/.exec(s);if(m)return [...m[1]].map(c=>parseInt(c+c,16));
  return NAMED[s]||null;
}
const entry=name=>{const s=blockStyle('minecraft:'+name);return {name:'minecraft:'+name,rgb:s.rgb,lab:lab(s.rgb)};};
const family=names=>names.map(entry);
const DYED=c=>c.map(x=>x+'_terracotta');
export const WALLS={
  brick:family(['bricks','granite','mud_bricks','red_nether_bricks','nether_bricks','terracotta','brown_terracotta','red_terracotta','orange_terracotta','cut_sandstone','smooth_sandstone']),
  stone:family(['stone_bricks','smooth_stone','andesite','polished_andesite','diorite','polished_diorite','calcite','tuff','deepslate_bricks','sandstone','smooth_sandstone','quartz_block','end_stone_bricks']),
  siding:family(['white_concrete','light_gray_concrete','gray_concrete',...DYED(['white','light_gray','yellow','light_blue','cyan','green','brown','gray']),'birch_planks','oak_planks','spruce_planks','dark_oak_planks','pale_oak_planks']),
  stucco:family([...DYED(['white','light_gray','yellow','pink','orange']),'smooth_sandstone','calcite','white_concrete','smooth_quartz']),
  concrete:family(['light_gray_concrete','gray_concrete','white_concrete','smooth_stone','polished_andesite','andesite','stone']),
  metal:family(['iron_block','light_gray_concrete','gray_concrete','white_concrete']),
  glass:family(['light_blue_stained_glass','gray_stained_glass','cyan_stained_glass','blue_stained_glass','black_stained_glass','light_gray_stained_glass','brown_stained_glass']),
};
const ALL_WALLS=[...new Map(Object.entries(WALLS).filter(([k])=>k!=='glass').flatMap(([,v])=>v).map(e=>[e.name,e])).values()];
const R=(name,stairs,slab)=>({...entry(name),stairs:'minecraft:'+stairs,slab:'minecraft:'+slab});
export const ROOFS=[
  R('deepslate_tiles','deepslate_tile_stairs','deepslate_tile_slab'),R('cobbled_deepslate','cobbled_deepslate_stairs','cobbled_deepslate_slab'),
  R('polished_blackstone','polished_blackstone_stairs','polished_blackstone_slab'),R('stone_bricks','stone_brick_stairs','stone_brick_slab'),
  R('andesite','andesite_stairs','andesite_slab'),R('bricks','brick_stairs','brick_slab'),R('granite','granite_stairs','granite_slab'),
  R('mud_bricks','mud_brick_stairs','mud_brick_slab'),R('dark_oak_planks','dark_oak_stairs','dark_oak_slab'),R('spruce_planks','spruce_stairs','spruce_slab'),
  R('oak_planks','oak_stairs','oak_slab'),R('oxidized_cut_copper','oxidized_cut_copper_stairs','oxidized_cut_copper_slab'),
  R('weathered_cut_copper','weathered_cut_copper_stairs','weathered_cut_copper_slab'),R('smooth_quartz','smooth_quartz_stairs','smooth_quartz_slab'),
  R('red_nether_bricks','red_nether_brick_stairs','red_nether_brick_slab'),R('nether_bricks','nether_brick_stairs','nether_brick_slab'),
  R('red_sandstone','red_sandstone_stairs','red_sandstone_slab'),R('sandstone','sandstone_stairs','sandstone_slab'),
];
export const DECKS=family(['gravel','gray_concrete','light_gray_concrete','black_concrete','white_concrete','smooth_stone','andesite','moss_block']);
// Palette entries for a colour: the nearest, and a second one with the share of cells it takes when
// mixing the two is closer to the colour than either alone (ordered dither).
export function nearestPair(rgb,palette){
  const t=lab(rgb);let a=palette[0];for(const p of palette)if(dE(p.lab,t)<dE(a.lab,t))a=p;
  let best={a,b:a,share:0,error:dE(a.lab,t)};
  for(const b of palette){
    if(b===a||dE(a.lab,b.lab)>14)continue;const d=b.lab.map((v,i)=>v-a.lab[i]),dd=d[0]**2+d[1]**2+d[2]**2;if(!dd)continue;
    const s=Math.max(0,Math.min(.5,((t[0]-a.lab[0])*d[0]+(t[1]-a.lab[1])*d[1]+(t[2]-a.lab[2])*d[2])/dd));
    const error=dE(a.lab.map((v,i)=>v+s*d[i]),t);if(s>=.15&&error<best.error-1)best={a,b,share:s,error};
  }
  return best;
}
export const hash=(x,y,z)=>{let h=Math.imul(x|0,374761393)^Math.imul(y|0,668265263)^Math.imul(z|0,2147483647);h=Math.imul(h^(h>>>13),1274126177);return ((h^(h>>>16))>>>0)/4294967296;};
const pick=(pair,x,y,z)=>pair.share&&hash(x,y,z)<pair.share?pair.b:pair.a;

// Materials named by records, as palette families.
const MATERIAL={brick:'brick',bricks:'brick',stone:'stone',limestone:'stone',sandstone:'stone',granite:'stone',marble:'stone',wood:'siding',timber_framing:'siding',vinyl:'siding',
  plaster:'stucco',stucco:'stucco',render:'stucco',concrete:'concrete',cement_block:'concrete',reinforced_concrete:'concrete',metal:'metal',steel:'metal',glass:'glass',mirror:'glass',
  masonry:'brick',frame:'siding',frame_masonry:'frame_masonry'};
const WALL_DEFAULT={brick:[150,97,83],stone:[150,148,140],siding:[222,222,214],stucco:[226,220,200],concrete:[160,160,156],metal:[190,192,194],glass:[110,150,180]};
const ROOF_MATERIAL={roof_tiles:[160,80,55],tile:[160,80,55],slate:[60,62,66],shingle:[70,70,74],asphalt:[60,60,62],tar_paper:[40,40,42],tar_gravel:[120,118,112],metal:[150,152,154],
  copper:[80,160,130],concrete:[150,150,146],gravel:[128,124,120],glass:[180,210,220],grass:[90,110,46],thatch:[170,140,20],wood:[110,80,50],shake:[110,80,50],stone:[120,120,118]};
const FLAT_BLOCK={gravel:'gravel',tar_gravel:'gravel',tar_paper:'black_concrete',asphalt:'black_concrete',concrete:'light_gray_concrete',grass:'moss_block',metal:'light_gray_concrete',glass:'glass'};
const WINDOW={house:'minecraft:gray_stained_glass_pane',block:'minecraft:gray_stained_glass_pane',curtain:'minecraft:light_blue_stained_glass',shop:'minecraft:light_gray_stained_glass'};
const DOOR='minecraft:dark_oak_planks',SHOP_DOOR='minecraft:black_stained_glass';
const HOUSES=new Set(['house','detached','semidetached_house','terrace','bungalow','cabin','farm','residential','duplex']);
const RETAIL=new Set(['retail','commercial','supermarket','kiosk','shop']);
const OFFICE=new Set(['office','commercial','hotel']);
const SOLID=new Set(['water_tower','tower','chimney','silo','storage_tank','transformer_tower','bunker','ruins','roof','bridge','gasometer','monument']);
const ROADS=new Set(['minecraft:gray_concrete','minecraft:black_concrete']);
const GENERATED_WALL='minecraft:stone_bricks';
const num=v=>{if(v===undefined||v===null||v==='')return null;const m=/^\s*(-?\d+(?:\.\d+)?)\s*(m|ft|')?\s*$/.exec(String(v));if(!m)return null;const n=Number(m[1]);return m[2]==='ft'||m[2]==="'"?n*.3048:n;};
const median=a=>{if(!a.length)return null;const s=[...a].sort((x,y)=>x-y);return s[s.length>>1];};
const pct=(a,q)=>{if(!a.length)return null;const s=[...a].sort((x,y)=>x-y);return s[Math.min(s.length-1,Math.floor(q*s.length))];};
const DIRS=[[1,0,'east'],[-1,0,'west'],[0,1,'south'],[0,-1,'north']],OPPOSITE={east:'west',west:'east',south:'north',north:'south'};

// ---------------------------------------------------------------- the plan
// input: {rings, tags, parts:[{rings,tags}], entrances:[{x,z,tags}], shops (count of shop/amenity points inside),
//   world:{top(x,z)→y|null, name(x,y,z)→'minecraft:…'}, facts:{levels,height,wall,roof,porch,fireplaces,attic,source},
//   wallColour:{rgb,source}|null, seed}
// Returns {edits: Map 'x,y,z' → [name, properties|null] (air is ['minecraft:air',null]), report}.
// Ground under a footprint (low quartile of the tops just outside it: streets, yards, the neighbours'
// ground) and slivers: columns up to two blocks outside that stand above ground while the next block out
// does not, which are the tile's own copy of this building drawn wider than the outline.
export function survey(outline,world){
  const inside=new Set(outline.map(([x,z])=>key(x,z))),ringTops=[],slivers=new Set();
  for(const [x,z] of outline)for(let dz=-3;dz<=3;dz++)for(let dx=-3;dx<=3;dx++){if(inside.has(key(x+dx,z+dz)))continue;const t=world.top(x+dx,z+dz);if(t!==null)ringTops.push(t);}
  const insideTops=outline.map(([x,z])=>world.top(x,z)).filter(t=>t!==null);
  const g=pct(ringTops,.25)??(insideTops.length?insideTops.reduce((a,b)=>Math.min(a,b)):0);
  for(const [x,z] of outline)for(const [dx,dz] of DIRS){
    const k=key(x+dx,z+dz);if(inside.has(k)||slivers.has(k))continue;
    const t=[1,2,3].map(d=>world.top(x+d*dx,z+d*dz)),high=h=>h!==null&&h>=g+2,low=h=>h!==null&&h<=g+1;
    if(high(t[0])&&low(t[1]))slivers.add(k);
    else if(high(t[0])&&high(t[1])&&low(t[2])){slivers.add(k);slivers.add(key(x+2*dx,z+2*dz));}
  }
  return {g,slivers};
}
// Exposed wall faces of the building as the tile draws it (for photo sampling).
export function wallFaces(outline,world,g){
  const inside=new Set(outline.map(([x,z])=>key(x,z))),out=[];
  for(const [x,z] of outline){const t=world.top(x,z);if(t===null)continue;
    for(const [dx,dz] of DIRS){if(inside.has(key(x+dx,z+dz)))continue;for(let y=g+2;y<t;y++)if(world.name(x+dx,y,z+dz)==='minecraft:air')out.push({x,y,z,dx,dz});}}
  return out;
}
const maxOf=a=>a.reduce((m,v)=>v>m?v:m,-Infinity);
export function planBuilding(input){
  const {rings,tags={},world,facts={}}=input,seed=input.seed|0;
  const outline=cellsInRings(rings);if(!outline.length)throw Error('The building outline covers no block.');
  if(outline.length>60000)throw Error('This building is too large to rebuild here.');
  // Volumes: building:part ways (Simple 3D Buildings) where mapped, the outline for cells no part covers.
  const owner=new Map(),volumes=[];
  // Parts overlap where they stack; the tallest claims a cell, since its column is the one seen.
  const parts=(input.parts||[]).map(p=>({...p,height:num(p.tags.height)??((num(p.tags['building:levels'])??0)+(num(p.tags['roof:levels'])??0))*3+(p.tags['roof:shape']&&p.tags['roof:shape']!=='flat'?1:0)})).sort((a,b)=>b.height-a.height);
  const LOOK=['building','building:material','building:colour','roof:colour','roof:material'];
  for(const p of parts){const cells=cellsInRings(p.rings).filter(([x,z])=>!owner.has(key(x,z)));if(!cells.length)continue;const v={tags:{...Object.fromEntries(LOOK.filter(k=>tags[k]!==undefined).map(k=>[k,tags[k]])),...p.tags},rings:p.rings,cells,part:true};volumes.push(v);for(const [x,z] of cells)owner.set(key(x,z),v);}
  const rest=outline.filter(([x,z])=>!owner.has(key(x,z)));
  if(rest.length){const v={tags,rings,cells:rest,part:false};volumes.push(v);for(const [x,z] of rest)owner.set(key(x,z),v);}
  const inFoot=(x,z)=>owner.has(key(x,z));
  const {g,slivers}=survey(outline,world);
  // Lidar height of a column, under any tree canopy that hangs over the roof.
  const measured=(x,z)=>{let t=world.top(x,z);if(t===null)return 0;for(let i=0;i<40&&t>g&&/leaves|_log$/.test(world.name(x,t,z));i++)t--;return Math.max(0,t-g);};
  // Tile evidence: the wall and roof blocks the tile already chose (measured colour where the pipeline had it).
  const tileWall=new Map(),tileRoof=new Map();
  const outlineEdges=edges(rings);
  for(const [x,z] of outline){
    const h=measured(x,z);if(h>=1){const n=world.name(x,g+h,z);tileRoof.set(n,(tileRoof.get(n)||0)+1);}
    if(DIRS.some(([dx,dz])=>!inFoot(x+dx,z+dz)))for(let y=g+2;y<g+h-1;y++){const n=world.name(x,y,z);if(!/air|glass|pane/.test(n)&&n!==DOOR)tileWall.set(n,(tileWall.get(n)||0)+1);}
  }
  const most=m=>[...m].sort((a,b)=>b[1]-a[1])[0]?.[0]||null;
  const wallSeen=most(tileWall),roofSeen=most(tileRoof);
  const building=String(tags.building||'yes'),house=HOUSES.has(building)||(facts.source==='cook'&&(facts.levels??9)<=3);
  const report={ground:g,volumes:[],sources:[]};

  // Wall material and colour.
  const materialKey=MATERIAL[tags['building:material']]||MATERIAL[facts.wall]||(wallSeen&&wallSeen!==GENERATED_WALL?familyOf(wallSeen):null)||(house?'siding':'brick');
  const colourTag=parseColour(tags['building:colour']);
  const wallRgb=input.wallColour?.rgb||colourTag||(wallSeen&&wallSeen!==GENERATED_WALL&&familyOf(wallSeen)!=='glass'?blockStyle(wallSeen).rgb:null);
  const wallSource=input.wallColour?.source||(colourTag?'OSM building:colour':wallRgb?'tile wall':'material');
  const paletteFor=k=>WALLS[k==='frame_masonry'?'siding':k]||ALL_WALLS;
  const pairFor=(k,rgb)=>nearestPair(rgb||WALL_DEFAULT[k==='frame_masonry'?'siding':k]||WALL_DEFAULT.brick,paletteFor(k));
  const wallPair=pairFor(materialKey,wallRgb),basePair=materialKey==='frame_masonry'?pairFor('brick',null):wallPair;
  const trimFor=(pair,fam=materialKey)=>{
    const a=pair.a,L=a.lab[0];if(fam==='glass')return entry(L>60?'light_gray_concrete':'gray_concrete');
    const target=L<70?L+14:L-14,pool=(WALLS[fam==='frame_masonry'?'siding':fam]||ALL_WALLS).filter(p=>p!==a&&Math.abs(p.lab[1]-a.lab[1])+Math.abs(p.lab[2]-a.lab[2])<40);
    return pool.reduce((b,p)=>Math.abs(p.lab[0]-target)<Math.abs(b.lab[0]-target)?p:b,pool[0]||a);
  };
  const trim=trimFor(wallPair).name;
  // Roof colour: tagged colour, the tile's measured roof, the recorded material.
  const roofTag=parseColour(tags['roof:colour']),roofMat=tags['roof:material']||facts.roof;
  const roofSeenRgb=roofSeen&&!/air|leaves/.test(roofSeen)?blockStyle(roofSeen).rgb:null;
  const roofRgb=roofTag||roofSeenRgb||ROOF_MATERIAL[roofMat]||[70,70,74];
  const roofSource=roofTag?'OSM roof:colour':roofSeenRgb?'tile roof (aerial)':ROOF_MATERIAL[roofMat]?(tags['roof:material']?'OSM roof:material':'assessor roof'):'default';
  const roofPair=nearestPair(roofRgb,ROOFS);
  const deck=FLAT_BLOCK[roofMat]?entry(FLAT_BLOCK[roofMat]):nearestPair(roofRgb,DECKS).a;
  // Parts that name their own material or colours get their own look.
  const looks=new Map(),buildingLook={wallPair,basePair,trim,roofPair,deck,family:materialKey};
  const lookOf=t=>{
    const own=['building:material','building:colour','roof:colour','roof:material'].filter(k=>t[k]!==undefined&&t[k]!==tags[k]);if(!own.length)return buildingLook;
    const id=own.map(k=>k+'='+t[k]).join('|');if(looks.has(id))return looks.get(id);
    const fam=MATERIAL[t['building:material']]||materialKey,rgb=parseColour(t['building:colour'])||(fam===materialKey?wallRgb:null),wp=pairFor(fam,rgb);
    const rr=parseColour(t['roof:colour'])||ROOF_MATERIAL[t['roof:material']]||roofRgb;
    const look={wallPair:wp,basePair:fam==='frame_masonry'?pairFor('brick',null):wp,trim:trimFor(wp,fam).name,roofPair:nearestPair(rr,ROOFS),deck:FLAT_BLOCK[t['roof:material']]?entry(FLAT_BLOCK[t['roof:material']]):nearestPair(rr,DECKS).a,family:fam};
    looks.set(id,look);return look;
  };

  // Columns: per cell its volume, bottom, eave, roof surface (half-blocks) and the style of its facade.
  const col=new Map(),primary=volumes.reduce((a,b)=>b.cells.length>a.cells.length?b:a);
  for(const v of volumes){
    const whole=!v.part||v===primary;  // parcel records describe the main volume
    const t=v.tags,cells=v.cells,meas=cells.map(([x,z])=>measured(x,z)),hasMeasure=meas.filter(h=>h>=2).length>cells.length*.5;
    const levelsTag=num(t['building:levels'])??(whole?facts.levels:null),retail=RETAIL.has(t.building)||Boolean(t.shop)||(!v.part&&input.shops>0);
    const minH=num(t.min_height)??(num(t['building:min_level'])!==null?num(t['building:min_level'])*3:0);
    let shape=String(t['roof:shape']||(whole?facts.roofShape||'':'')).toLowerCase().replace(/_/g,'-');shape=SHAPE_ALIAS[shape]||shape;
    // A roof recorded flat stays flat over the lidar: no fitting, only real rooftop structures stand on it.
    const declaredFlat=shape==='flat'&&hasMeasure;
    if(!ROOF_SHAPES.includes(shape)||declaredFlat)shape=hasMeasure?'measured':'flat';
    const box=orientedBox(cells.flatMap(([x,z])=>[[x,z],[x+1,z+1],[x+1,z],[x,z+1]])),halfW=box?box.halfW:3;
    let E,roofH,top,how;
    if(hasMeasure){
      const perimeter=cells.map(([x,z],i)=>DIRS.some(([dx,dz])=>owner.get(key(x+dx,z+dz))!==v)?meas[i]:null).filter(h=>h!==null&&h>=2);
      top=maxOf(meas);E=Math.round(pct(perimeter.length?perimeter:meas,.3));how='tile (lidar)';
      // A measured roof is flat (with whatever stands on it) when most of it sits within a block of one height.
      const mid=pct(meas,.5);if(declaredFlat||shape==='measured'&&meas.filter(h=>Math.abs(h-mid)<=1).length>=meas.length*.6)E=Math.round(mid);
      roofH=top-E;
      if(shape!=='measured'){const want=num(t['roof:height'])??shapeHeight(shape,halfW);if(roofH<1.5){roofH=want;top=E+roofH;}else if(roofH>want*1.5){roofH=want;E=Math.max(1,Math.round(top-roofH));}}
    }else{
      const lv=levelsTag??(house?2:3),fh=house?3:3.5;
      roofH=shape==='flat'||shape==='measured'?0:num(t['roof:height'])??(num(t['roof:levels'])!==null?num(t['roof:levels'])*fh*.8:shapeHeight(shape,halfW));
      top=num(t.height)??facts.height??(lv*fh+roofH);E=Math.max(1,Math.round(top-roofH));how=num(t.height)!==null?'OSM height':facts.height?'records':'storeys';
      if(shape==='measured')shape='flat';
    }
    E=Math.max(Math.round(minH)+1,E);
    // OSM and the parcel record can disagree on storeys; over a measured eave, keep the count whose storey height is plausible.
    const counts=[num(t['building:levels']),whole?facts.levels:null].filter(n=>n>0);
    const levels=Math.max(1,Math.round(hasMeasure&&counts.length>1?counts.reduce((a,b)=>Math.abs((E-minH)/b-3.2)<Math.abs((E-minH)/a-3.2)?b:a):levelsTag??(E-minH)/(house?3:3.6)));
    let profile=declaredFlat?cells.map((c,i)=>meas[i]-E>=2?meas[i]-E:0):shape==='measured'?cells.map((c,i)=>Math.max(0,meas[i]-E)):roofProfile(shape,cells,v.rings,roofH,{direction:num(t['roof:direction'])??compass(t['roof:direction']),orientation:t['roof:orientation']});
    const style=SOLID.has(t.building)||SOLID.has(t['tower:type'])||t.man_made&&SOLID.has(t.man_made)?'solid':t['building:material']==='glass'||(!house&&(levels>=10||(OFFICE.has(t.building)&&levels>=5)))?'curtain':house?'house':'block';
    const flat=declaredFlat||shape==='flat'||shape==='measured'&&cells.filter((c,i)=>Math.abs(meas[i]-E)<=1).length>=cells.length*.6;
    // An untagged pitched roof: fit the common shapes to the lidar and keep the best when it explains the
    // measurement; otherwise the measured roof, with single-block noise smoothed out.
    let fitted=null;const structure=new Set(declaredFlat?cells.map((c,i)=>i).filter(i=>profile[i]>0):[]);
    if(shape==='measured'&&!flat&&cells.length>=12){
      const rel=cells.map((c,i)=>Math.max(0,meas[i]-E)),H=pct(rel,.9);
      if(H>=1.5){
        // Trimmed error: the worst 15% of cells (a tower, a dormer, a chimney) do not count against a shape.
        for(const [name,o] of [['gabled',{}],['gabled',{orientation:'across'}],['hipped',{}],['pyramidal',{}],...[0,90,180,270].map(d=>['skillion',{direction:d}])]){
          const prof=roofProfile(name,cells,v.rings,H,o),errs=prof.map((p,i)=>(p-rel[i])**2).sort((a,b)=>a-b).slice(0,Math.ceil(prof.length*.85));
          const rmse=Math.sqrt(errs.reduce((a,b)=>a+b,0)/errs.length);if(!fitted||rmse<fitted.rmse)fitted={name,o,rmse,prof};
        }
        if(fitted.rmse<=Math.max(.8,.25*H)){
          shape=fitted.name;roofH=H;
          // What stands well above the fitted roof stays as measured.
          profile=fitted.prof.map((p,i)=>rel[i]-p>1.5?(structure.add(i),rel[i]):p);
        }else fitted=null;
      }
      if(!fitted){const at=new Map(cells.map(([x,z],i)=>[key(x,z),profile[i]]));profile=cells.map(([x,z],i)=>{const n=[];for(let dz=-1;dz<=1;dz++)for(let dx=-1;dx<=1;dx++){const p=at.get(key(x+dx,z+dz));if(p!==undefined)n.push(p);}return median(n);});}
    }
    v.levels=levels;v.minH=Math.round(minH);v.E=E;v.shape=shape;v.flat=flat;v.look=lookOf(t);v.style=style;v.retail=retail;v.edges=v.part?edges(v.rings):outlineEdges;
    cells.forEach(([x,z],i)=>col.set(key(x,z),{x,z,v,bottom:v.minH,E,s:E+profile[i],structure:structure.has(i)}));
    report.volumes.push({part:v.part,shape:shape==='measured'?(flat?'flat (lidar)':'measured (lidar)'):fitted?`${shape}${fitted.o.orientation?' across':''} (fitted to lidar)`:shape,storeys:levels,eave:E,top:Math.round(E+Math.max(0,maxOf(profile))),height:how,style,retail});
  }
  report.main=report.volumes[volumes.indexOf(primary)];
  // Report the look of the largest volume: that is the building a viewer sees.
  const pl=primary.look,own=pl!==buildingLook;
  report.walls={family:pl.family,block:pl.wallPair.a.name.slice(10),mix:pl.wallPair.share?pl.wallPair.b.name.slice(10):null,colour:own?'OSM part':wallSource};
  report.roofColour={block:pl.roofPair.a.name.slice(10),source:own?'OSM part':roofSource};
  // Surfaces to half blocks; slopes steeper than a stair can show, and measured structures, to whole blocks.
  for(const c of col.values()){
    let slope=0;for(const [dx,dz] of DIRS){const n=col.get(key(c.x+dx,c.z+dz));if(n&&n.v===c.v)slope=Math.max(slope,Math.abs(n.s-c.s));}
    c.slope=slope;c.q=c.structure||slope>1.2?2*Math.round(c.s):Math.round(c.s*2);c.full=c.q>>1;c.half=c.q&1;
  }
  // A cell is solid at height r (blocks above ground) when r is inside its planned column.
  const solidAt=(x,z,r)=>{const c=col.get(key(x,z));return c?r>=c.bottom&&r<c.full+c.half:null;};
  const outsideAir=(x,z,y)=>{if(slivers.has(key(x,z)))return true;const n=world.name(x,y,z);return n==='minecraft:air'||/leaves|glass|pane/.test(n);};
  const exposed=(x,z,r)=>DIRS.filter(([dx,dz])=>{const s=solidAt(x+dx,z+dz,r);return s===null?outsideAir(x+dx,z+dz,g+1+r):!s;});

  // Doors: mapped entrances snap to the nearest wall cell; otherwise one on the side facing the street.
  const doors=new Map();
  const snap=(px,pz,tags2)=>{let best=null;for(const c of col.values()){if(!exposed(c.x,c.z,c.bottom+1).length||c.bottom>0)continue;const d=Math.hypot(c.x+.5-px,c.z+.5-pz);if(d<2.5&&(!best||d<best.d))best={c,d};}if(best)doors.set(key(best.c.x,best.c.z),tags2||{});};
  for(const e of input.entrances||[])snap(e.x,e.z,e.tags);
  if(!doors.size&&!volumes.every(v=>v.style==='solid')){
    let best=null;
    for(const e of outlineEdges){if(e.len<3)continue;let roads=0;const mx=e.ax+e.ux*e.len/2,mz=e.az+e.uz*e.len/2;
      for(let d=2;d<=16;d++){const n=world.name(Math.floor(mx+e.nx*d),g,Math.floor(mz+e.nz*d));if(ROADS.has(n))roads++;}
      const score=roads*100+e.len;if(!best||score>best.score)best={e,mx,mz,score};}
    if(best)snap(best.mx-best.e.nx*.5,best.mz-best.e.nz*.5,{});
  }
  report.entrances={mapped:(input.entrances||[]).length,placed:doors.size};

  // Write the columns.
  const edits=new Map(),set=(x,y,z,name,props=null)=>edits.set(x+','+y+','+z,[name,props]);
  const AIR='minecraft:air';
  for(const c of col.values()){const topNow=world.top(c.x,c.z);for(let y=g+1;y<=Math.max(topNow??g,g+c.full+3);y++)set(c.x,y,c.z,AIR);}
  for(const k of slivers){const [x,z]=k.split(',').map(Number),t=world.top(x,z);for(let y=g+1;y<=t;y++)set(x,y,z,AIR);}
  for(const c of col.values()){
    const {x,z,v,E,full,half}=c,fh=(E-v.minH)/v.levels,near=nearestEdge(v.edges,x+.5,z+.5);
    const nb=DIRS.map(([dx,dz,face])=>({face,c:col.get(key(x+dx,z+dz))})),minNb=Math.min(...nb.map(n=>n.c?n.c.full:-1));
    const {wallPair,basePair,trim,roofPair,deck,family:fam}=v.look,roofPick=pick(roofPair,x,0,z+seed),edge=exposedTop(col,x,z),deckTop=v.flat&&slopeOf(c,nb)<.75;
    for(let r=v.minH;r<full;r++){
      const y=g+1+r,exp=exposed(x,z,r);
      if(r<E){
        const level=Math.min(v.levels-1,Math.floor((r-v.minH)/fh)),base=v.minH+Math.round(level*fh),k=r-base,height=v.minH+Math.round((level+1)*fh)-base;
        if(r===full-1&&!exp.length){set(x,y,z,deckTop?deck.name:roofPick.name);continue;}
        if(exp.length)set(x,y,z,...facade({c,k,level,height,near,door:doors.has(key(x,z))&&r-v.minH<2,wallPair:level===0?basePair:wallPair,trim,x,y,z,frame:fam==='siding'||fam==='frame_masonry'&&level>0,roofEdge:r===full-1&&!v.flat}));
        else if(k===0&&level>0&&v.style!=='solid'&&within(col,x,z,2,r))set(x,y,z,v.style==='house'?'minecraft:oak_slab':'minecraft:smooth_stone_slab',{type:'bottom'});
      }else if(r===full-1)set(x,y,z,deckTop?deck.name:roofPick.name);
      else if(exp.length)set(x,y,z,v.shape==='measured'||c.structure||exp.some(([dx,dz])=>!col.has(key(x+dx,z+dz)))?pick(wallPair,x,y,z).name:roofPick.name);
    }
    const yTop=g+1+full;
    if(v.flat){if(edge&&full>=1&&full<=E+1)set(x,yTop,z,trim);continue;}   // parapet
    // A stair only on a running slope: higher on one side, lower on the opposite one.
    const up=upslope(c,nb),opposite=up&&nb.find(n=>n.face===OPPOSITE[up]).c,run=up&&(!opposite||opposite.s<c.s-.2)&&c.slope<=1.6&&!c.structure;
    if(half)set(x,yTop,z,run?roofPick.stairs:roofPick.slab,run?{facing:up,half:'bottom',shape:'straight'}:{type:'bottom'});
    else if(run&&full-1>=E&&c.slope>=.75)set(x,yTop-1,z,roofPick.stairs,{facing:up,half:'bottom',shape:'straight'});
  }
  // Eave overhang on pitched roofs: a stair facing the wall, one block out, only into open air.
  for(const c of col.values()){
    if(c.v.flat||c.v.shape==='measured'||c.full>c.E+1)continue;
    for(const [dx,dz,face] of DIRS){
      const ox=c.x+dx,oz=c.z+dz;if(col.has(key(ox,oz)))continue;
      const y=g+c.E;const t=world.top(ox,oz);if(t!==null&&t>=y)continue;if(edits.has(ox+','+y+','+oz))continue;
      const back={east:'west',west:'east',south:'north',north:'south'}[face];
      set(ox,y,oz,pick(c.v.look.roofPair,c.x,0,c.z+seed).stairs,{facing:back,half:'bottom',shape:'straight'});
    }
  }
  // Records: a chimney where the assessor counts fireplaces, a porch where it records one.
  const pitched=volumes.find(v=>!v.flat&&v.shape!=='measured')||volumes.find(v=>!v.flat);
  if(facts.fireplaces>0&&pitched){
    const box=orientedBox(pitched.cells.flatMap(([x,z])=>[[x+.5,z+.5]]));
    const end=pitched.cells.map(([x,z])=>({x,z,u:box?Math.abs(box.local(x+.5,z+.5)[0]):0})).filter(p=>DIRS.every(([dx,dz])=>col.get(key(p.x+dx,p.z+dz))?.v===pitched)).sort((a,b)=>b.u-a.u)[0];
    if(end){const c=col.get(key(end.x,end.z)),peak=maxOf(pitched.cells.map(([x,z])=>col.get(key(x,z)).full+1));for(let y=g+1+c.E;y<=g+peak+1;y++)set(end.x,y,end.z,'minecraft:bricks');report.chimney=true;}
  }
  if(facts.porch&&doors.size){
    const [dk]=doors.keys(),[px,pz]=dk.split(',').map(Number),d=DIRS.find(([dx,dz])=>!col.has(key(px+dx,pz+dz)));
    if(d){const [dx,dz]=d,sx=dz?1:0,sz=dx?1:0;let placed=0;
      for(let w=-1;w<=1;w++)for(let depth=1;depth<=2;depth++){
        const x=px+dx*depth+sx*w,z=pz+dz*depth+sz*w,t=world.top(x,z);if(col.has(key(x,z))||t===null||t>g+1)continue;
        set(x,g+1,z,'minecraft:oak_slab',{type:'bottom'});set(x,g+3,z,pick(buildingLook.roofPair,x,0,z+seed).slab,{type:'bottom'});
        if(depth===2&&w!==0)set(x,g+2,z,'minecraft:oak_fence');placed++;
      }
      report.porch=placed>0;}
  }
  report.edits=edits.size;report.cells=outline.length;
  report.windows=[...edits.values()].filter(e=>/glass/.test(e[0])).length;
  return {edits,report};
}
const COMPASS={n:0,nne:22.5,ne:45,ene:67.5,e:90,ese:112.5,se:135,sse:157.5,s:180,ssw:202.5,sw:225,wsw:247.5,w:270,wnw:292.5,nw:315,nnw:337.5};
function compass(v){return v===undefined?null:COMPASS[String(v).toLowerCase()]??null;}
export function familyOf(name){
  const n=String(name).replace(/^minecraft:/,'');
  if(/glass/.test(n))return 'glass';if(/brick|terracotta$|granite/.test(n)&&!/stone_bricks|deepslate|end_stone/.test(n))return /terracotta/.test(n)?'stucco':'brick';
  if(/planks|log|wood/.test(n))return 'siding';if(/concrete/.test(n))return /white|light_gray/.test(n)?'siding':'concrete';
  if(/iron|copper/.test(n))return 'metal';if(/stone|andesite|diorite|calcite|tuff|quartz|sandstone|deepslate/.test(n))return 'stone';
  return null;
}
function within(col,x,z,d,r){for(let dz=-d;dz<=d;dz++)for(let dx=-d;dx<=d;dx++){const c=col.get(key(x+dx,z+dz));if(!c||r>=c.full)return true;}return false;}
function exposedTop(col,x,z){return DIRS.some(([dx,dz])=>{const n=col.get(key(x+dx,z+dz));const c=col.get(key(x,z));return !n||n.full<c.full;});}
function upslope(c,nb){let best=null,rise=0;for(const n of nb){if(!n.c)continue;const d=n.c.s-c.s;if(d>rise+1e-6){rise=d;best=n.face;}}return rise>.2?best:null;}
function slopeOf(c,nb){let m=0;for(const n of nb)if(n.c)m=Math.max(m,Math.abs(n.c.s-c.s));return m;}
// One facade block: window rhythm per style along the nearest outline edge, corners solid.
function facade({c,k,level,height,near,door,wallPair,trim,x,y,z,frame,roofEdge}){
  const v=c.v,s=near?near.s:0,len=near?near.edge.len:0,wall=()=>{const p=frame?(wallPair.share&&k%2?wallPair.b:wallPair.a):pick(wallPair,x,y,z);return [p.name,null];};
  if(door)return [v.retail||v.style==='curtain'?SHOP_DOOR:DOOR,null];
  if(roofEdge||v.style==='solid')return wall();
  if(s<1||s>len-1)return v.style==='curtain'?[trim,null]:wall();
  if(v.style==='curtain'){if(k===0||Math.floor(s)%3===0)return [trim,null];return [WINDOW.curtain,null];}
  if(level===0&&v.retail){if(k===height-1&&height>=3)return [trim,null];if(k===0)return wall();return Math.floor(s)%4===0?[trim,null]:[WINDOW.shop,null];}
  if(v.style==='block'&&k===0&&level>0)return [trim,null];
  const period=v.style==='house'?3:2,n=Math.floor((len-2+period-1)/period),offset=(len-2-(n*period-(period-1)))/2,p=s-1-offset;
  const rows=v.style==='house'?(height>=3?[1,2]:[1]):(height>=4?[1,2]:[1]);
  if(len>=3&&p>=0&&p<n*period&&Math.floor(p)%period===0&&rows.includes(k))return [WINDOW[v.style],null];
  return wall();
}

// ---------------------------------------------------------------- records
const TYPE_FLOORS={'1 story':1,'1.5 story':1,'2 story':2,'3 story +':3,'split level':2};
const COOK_WALL={frame:'frame',masonry:'masonry','frame + masonry':'frame_masonry',stucco:'stucco'};
const COOK_ROOF={'shingle + asphalt':'shingle','tar + gravel':'tar_gravel',slate:'slate',shake:'shake',tile:'tile'};
// Cook County Assessor residential characteristics (one card) as building facts.
export function cookFacts(row){
  if(!row)return null;const lower=v=>String(v||'').toLowerCase();
  const type=lower(row.char_type_resd);
  return {source:'cook',pin:row.pin,year:Number(row.year)||null,levels:TYPE_FLOORS[type]??null,attic:/1\.5/.test(type)||/full|partial/.test(lower(row.char_attic_type)),
    roofShape:/tar/.test(lower(row.char_roof_cnst))?'flat':null,
    wall:COOK_WALL[lower(row.char_ext_wall)]||null,roof:COOK_ROOF[lower(row.char_roof_cnst)]||null,
    porch:/enclosed|open/.test(lower(row.char_porch)),fireplaces:Number(row.char_frpl)||0,built:Number(row.char_yrblt)||null,apartments:Number(row.char_apts)||null};
}
// NYC PLUTO tax lot as building facts.
export function plutoFacts(row){
  if(!row)return null;const floors=Number(row.numfloors);
  return {source:'nyc',bbl:row.bbl,levels:floors>0?Math.round(floors):null,built:Number(row.yearbuilt)||null,class:row.bldgclass||null};
}
// Wikidata claims: floors above ground (P1101) and height (P2048, metres or feet).
export function wikidataFacts(entity){
  const claim=p=>entity?.claims?.[p]?.[0]?.mainsnak?.datavalue?.value;
  const floors=claim('P1101'),height=claim('P2048');
  const h=height?Number(height.amount)*(/Q3710$/.test(height.unit||'')?.3048:1):null;
  return {levels:floors?Math.round(Number(floors.amount)):null,height:Number.isFinite(h)&&h>0?h:null};
}

// ---------------------------------------------------------------- OpenStreetMap
// The building under (px, pz) in an Overpass answer, with its parts, entrances and shops.
// project(lon, lat) → [x, z] in blocks.
export function parseOverpass(json,project,[px,pz]){
  const els=json?.elements||[],buildings=[],partList=[],points=[];
  const ringOf=geom=>geom.map(p=>project(p.lon,p.lat));
  for(const e of els){
    if(e.type==='way'&&e.geometry?.length>=4){const rings=[ringOf(e.geometry)];if(e.tags?.['building:part'])partList.push({id:e.id,tags:e.tags,rings});if(e.tags?.building)buildings.push({id:e.id,type:'way',tags:e.tags,rings});}
    else if(e.type==='relation'&&e.tags?.building){const rings=stitch((e.members||[]).filter(m=>m.type==='way'&&m.geometry).map(m=>ringOf(m.geometry)));if(rings.length)buildings.push({id:e.id,type:'relation',tags:e.tags,rings});}
    else if(e.type==='node'&&Number.isFinite(e.lat))points.push({id:e.id,tags:e.tags||{},xz:project(e.lon,e.lat)});
  }
  let chosen=buildings.find(b=>insideRings(b.rings,px,pz));
  if(!chosen){let best=null;for(const b of buildings){const n=nearestEdge(edges(b.rings),px,pz);if(n&&n.d<=3&&(!best||n.d<best.d))best={b,d:n.d};}chosen=best?.b||null;}
  if(!chosen)return null;
  const es=edges(chosen.rings);
  const parts=partList.filter(p=>{const c=centroid(p.rings[0]);return insideRings(chosen.rings,c[0],c[1]);});
  const entrances=points.filter(p=>p.tags.entrance&&nearestEdge(es,...p.xz)?.d<=1.5).map(p=>({x:p.xz[0],z:p.xz[1],tags:p.tags}));
  const shops=points.filter(p=>(p.tags.shop||p.tags.amenity)&&!p.tags.entrance&&insideRings(chosen.rings,...p.xz)).length;
  return {...chosen,parts,entrances,shops};
}
function centroid(r){let x=0,z=0;for(const p of r){x+=p[0];z+=p[1];}return [x/r.length,z/r.length];}
// Join open ways of a multipolygon into closed rings by their end points.
export function stitch(ways){
  const open=ways.map(w=>[...w]),rings=[],same=(a,b)=>Math.abs(a[0]-b[0])<1e-6&&Math.abs(a[1]-b[1])<1e-6;
  while(open.length){
    let ring=open.shift();
    for(let guard=0;guard<1000&&!same(ring[0],ring[ring.length-1]);guard++){
      const i=open.findIndex(w=>same(w[0],ring[ring.length-1])||same(w[w.length-1],ring[ring.length-1]));if(i<0)break;
      const w=open.splice(i,1)[0];ring=ring.concat(same(w[0],ring[ring.length-1])?w.slice(1):w.reverse().slice(1));
    }
    if(ring.length>=4&&same(ring[0],ring[ring.length-1]))rings.push(ring);
  }
  return rings;
}

// ---------------------------------------------------------------- street photos
export const PHOTO={reach:30,skyline:120,known:40,camera:2,search:15,tolerance:3,minSamples:40,minCells:8};
const isSky=(r,g,b)=>{const l=(r+g+b)/3;return (b>r+12&&b>=g-5&&l>110)||(l>185&&Math.max(r,g,b)-Math.min(r,g,b)<30);};
const isClutter=(r,g,b)=>{const l=(r+g+b)/3;return l<25||l>235||(g>r+10&&g>b+10);};
// Image position of a direction in a 360° equirectangular photo whose centre column faces heading.
export function equirect(bearing,elevation,heading,width,height){
  const rel=((bearing-heading+180)%360+360)%360-180;
  return [Math.min(width-1,Math.floor((.5+rel/360)*width)),Math.min(height-1,Math.max(0,Math.floor((.5-elevation/180)*height)))];
}
// Skyline from the photo: per degree of bearing relative to the heading (index 0 = heading-180), the
// elevation of the first structure below open sky; NaN where the top row is not sky.
export function observedSkyline({data,width,height}){
  const out=new Float64Array(360).fill(NaN),thick=Math.max(3,Math.floor(height/180));
  for(let b=0;b<360;b++){
    const col=Math.min(width-1,Math.floor(b/360*width));let run=0,edge=-1;
    const sky=y=>{const i=(y*width+col)*4;return isSky(data[i],data[i+1],data[i+2]);};
    if(!sky(0))continue;
    for(let y=0;y<height/2;y++){if(sky(y))run=0;else if(++run>=thick){edge=y-thick+1;break;}}
    if(edge>=0)out[b]=90-edge*180/height;
  }
  return out;
}
// Skyline the world predicts from the camera: per bearing degree, the highest elevation of a column top
// within reach, and whether the first `known` metres are loaded.
export function modelSkyline(cam,world){
  const out=new Float64Array(360),known=new Uint8Array(360);
  for(let b=0;b<360;b++){
    const t=b*Math.PI/180,sx=Math.sin(t),sz=-Math.cos(t);let best=-90,ok=1;
    for(let d=1;d<PHOTO.skyline;d+=.5){const x=Math.floor(cam[0]+sx*d),z=Math.floor(cam[2]+sz*d),top=world.top(x,z);if(top===null){if(d<=PHOTO.known)ok=0;continue;}best=Math.max(best,Math.atan2(top+1-cam[1],d)*180/Math.PI);}
    out[b]=best;known[b]=ok;
  }
  return {elevation:out,known};
}
// Heading correction that best fits the photo's skyline to the world's, within ±search degrees.
export function registerHeading(heading,observed,model){
  let best=null;
  for(let off=-PHOTO.search;off<=PHOTO.search;off++){
    const errs=[];
    for(let b=0;b<360;b++){if(!model.known[b])continue;const rel=((b-heading-off+180)%360+360)%360,o=observed[Math.floor(rel)];if(Number.isNaN(o))continue;errs.push(Math.abs(o-model.elevation[b]));}
    if(errs.length<30)continue;const e=median(errs);if(!best||e<best.error)best={offset:off,error:e,compared:errs.length};
  }
  return best&&best.error<=PHOTO.tolerance?best:null;
}
// Lit-wall colour of one building from registered 360° photos. photos: [{id,x,z,heading,width,height,data}],
// world: {top, solid(x,y,z)}, walls: [{x,y,z,dx,dz}] exposed wall faces of the building.
export function measureWallColour(photos,world,walls,inBuilding){
  const samples=[],cells=new Set(),used=[];
  for(const p of photos){
    const ground=world.top(Math.floor(p.x),Math.floor(p.z));if(ground===null)continue;
    const cam=[p.x,ground+1+PHOTO.camera,p.z],reg=registerHeading(p.heading,observedSkyline(p),modelSkyline(cam,world));if(!reg)continue;
    const heading=p.heading+reg.offset;let n=0;
    for(const w of walls){
      const tx=w.x+.5+w.dx*.52,ty=w.y+.5,tz=w.z+.5+w.dz*.52,dx=tx-cam[0],dy=ty-cam[1],dz=tz-cam[2],len=Math.hypot(dx,dy,dz);
      if(len<3||len>PHOTO.reach||dx*w.dx+dz*w.dz>=0)continue;
      let clear=true;for(let s=.4;s<len-.9;s+=.4){const x=Math.floor(cam[0]+dx*s/len),y=Math.floor(cam[1]+dy*s/len),z=Math.floor(cam[2]+dz*s/len);if(world.solid(x,y,z)&&!inBuilding(x,z)){clear=false;break;}if(world.solid(x,y,z)){clear=Math.hypot(x+.5-tx,z+.5-tz)<1.6;break;}}
      if(!clear)continue;
      const bearing=(Math.atan2(dx,-dz)*180/Math.PI+360)%360,elevation=Math.atan2(dy,Math.hypot(dx,dz))*180/Math.PI;
      const [u,v]=equirect(bearing,elevation,heading,p.width,p.height),i=(v*p.width+u)*4,r=p.data[i],g=p.data[i+1],b=p.data[i+2];
      if(isSky(r,g,b)||isClutter(r,g,b))continue;
      samples.push([r,g,b]);cells.add(w.x+','+w.y+','+w.z);n++;
    }
    if(n)used.push({id:p.id,offset:reg.offset,error:Math.round(reg.error*10)/10,samples:n});
  }
  if(samples.length<PHOTO.minSamples||cells.size<PHOTO.minCells)return {rgb:null,samples:samples.length,cells:cells.size,photos:used};
  return {rgb:[0,1,2].map(i=>median(samples.map(s=>s[i]))),samples:samples.length,cells:cells.size,photos:used};
}
