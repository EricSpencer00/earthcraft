// Everything built, as one layer: a flat tint a tile wide, the same for a page of the grid and for Chicago, whose
// tiles predate the grid and keep their own square frame (chicago.json). Map tiles are painted here on request
// (MapLibre's protocol hook), opaque; the layer's opacity lets the streets through. Edges round to whole pixels, so
// neighbours meet without seams, and far out a page is never thinner than MIN_PX, so it can still be seen.
import {frameInverse,frameForward} from './frame.mjs?v=frame-3';
import {FRAME,FRAME_TILE_M} from './atlas-lookup.mjs?v=lookup-14';

export const TILE_PX=512,MIN_PX=5;
const RANK={building:0,basic:1,built:2};  // the better state is painted last, so it wins where squares touch
export const mercatorX=lng=>(lng+180)/360;
export const mercatorY=lat=>{const s=Math.sin(lat*Math.PI/180);return .5-Math.log((1+s)/(1-s))/(4*Math.PI);};

// chicago.json -> {name, at, tiles, has(tx,tz), detailed(tx,tz), corner(tx,tz) in 0-1 Mercator, at(lng,lat)}
export async function readArea(data){
  const {x0,z0,width,height}=data;
  if(!(width>0&&height>0&&width*height<4e6))throw Error('Not a built area.');
  const bits=async text=>new Uint8Array(await new Response(new Blob([Uint8Array.from(atob(text),c=>c.charCodeAt(0))]).stream()
    .pipeThrough(new DecompressionStream('deflate'))).arrayBuffer());
  const [built,detailed]=await Promise.all([bits(data.built),bits(data.detailed)]);
  const test=set=>(tx,tz)=>{const x=tx-x0,z=tz-z0,i=z*width+x;return x>=0&&z>=0&&x<width&&z<height&&Boolean(set[i>>3]>>(i&7)&1);};
  const inverse=frameInverse(FRAME),forward=frameForward(FRAME),nx=width+1,corners=new Float64Array(nx*(height+1)*2);
  for(let z=0;z<=height;z++)for(let x=0;x<nx;x++){
    const [lng,lat]=inverse((x0+x)*FRAME_TILE_M,(z0+z)*FRAME_TILE_M),o=(z*nx+x)*2;
    corners[o]=mercatorX(lng);corners[o+1]=mercatorY(lat);
  }
  const has=test(built),full=test(detailed),rects=[];
  for(let z=0;z<height;z++)for(let x=0;x<width;x++)if(has(x0+x,z0+z)){
    // The frame is turned under half a degree from north here: a tile is drawn as the upright box through its edges' middles.
    const a=(z*nx+x)*2,b=a+2,c=a+nx*2,d=c+2;
    rects.push([(corners[a]+corners[c])/2,(corners[a+1]+corners[b+1])/2,(corners[b]+corners[d])/2,(corners[c+1]+corners[d+1])/2,full(x0+x,z0+z)?'built':'basic']);
  }
  const at=(lng,lat)=>{const [x,z]=forward(lng,lat),tx=Math.floor(x/FRAME_TILE_M),tz=Math.floor(z/FRAME_TILE_M);return has(tx,tz)?{tx,tz,state:full(tx,tz)?'built':'basic'}:null;};
  return {name:data.name,time:Date.parse(data.at),tiles:data.tiles,rects,at,bounds:rects.reduce((b,r)=>[Math.min(b[0],r[0]),Math.min(b[1],r[1]),Math.max(b[2],r[2]),Math.max(b[3],r[3])],[1,1,0,0])};
}

// A polygon feature (a page, or a tile of one) -> its upright Mercator box, its state and its own outline: the grid
// turns away from north, so close in a square is painted by its outline and far out by its box.
export function boxOf(feature){
  const ring=feature.geometry.coordinates[0].map(([lng,lat])=>[mercatorX(lng),mercatorY(lat)]),xs=ring.map(p=>p[0]),ys=ring.map(p=>p[1]);
  return [Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys),feature.properties.state,ring];
}

// The boxes to paint on map tile z/x/y: [[left, top, right, bottom, state, outline or null], ...] in its pixels, in painting order.
export function boxesIn(rects,z,x,y,min=MIN_PX){
  const scale=TILE_PX*2**z,left=x*TILE_PX,top=y*TILE_PX,out=[];
  for(const [w,n,e,s,state,ring] of rects){
    let x0=Math.round(w*scale-left),y0=Math.round(n*scale-top),x1=Math.round(e*scale-left),y1=Math.round(s*scale-top);
    const outline=ring&&x1-x0>=2*min&&y1-y0>=2*min?ring.map(([px,py])=>[Math.round(px*scale-left),Math.round(py*scale-top)]):null;
    if(x1-x0<min){x0=Math.round((w+e)/2*scale-left-min/2);x1=x0+min;}
    if(y1-y0<min){y0=Math.round((n+s)/2*scale-top-min/2);y1=y0+min;}
    if(x1>0&&y1>0&&x0<TILE_PX&&y0<TILE_PX)out.push([x0,y0,x1,y1,state,outline]);
  }
  return out.sort((a,b)=>RANK[a[4]]-RANK[b[4]]);
}

export function builtLayer(maplibre,map,{colors,opacity}){
  let area=null,pages=[],tiles=[],version=0;
  const id='built',template=()=>`built://${version}/{z}/{x}/{y}`;
  maplibre.addProtocol('built',async({url})=>{
    const [z,x,y]=url.split('/').slice(-3).map(Number),canvas=new OffscreenCanvas(TILE_PX,TILE_PX),ctx=canvas.getContext('2d'),fill=colors();
    // A tile of Chicago is smaller than a pixel far out; it gets one pixel, a page MIN_PX.
    for(const [x0,y0,x1,y1,state,outline] of [...boxesIn(pages,z,x,y),...boxesIn(tiles,z,x,y,1),...(area?boxesIn(area.rects,z,x,y,1):[])]){
      ctx.fillStyle=ctx.strokeStyle=fill[state];
      if(!outline){ctx.fillRect(x0,y0,x1-x0,y1-y0);continue;}
      ctx.beginPath();for(const [px,py] of outline)ctx.lineTo(px,py);
      ctx.closePath();ctx.fill();ctx.stroke();   // the stroke covers the soft edge between neighbours
    }
    return {data:await (await canvas.convertToBlob()).arrayBuffer()};
  });
  function redraw(){version++;map.getSource(id)?.setTiles([template()]);}
  return {
    // Under the map's labels and its water, which is drawn again on top so coasts and lakes keep their shape.
    add(){
      if(map.getSource(id))return;
      const layers=map.getStyle().layers,labels=layers.find(layer=>layer.type==='symbol')?.id,water=layers.find(layer=>layer.id==='water');
      map.addSource(id,{type:'raster',tiles:[template()],tileSize:TILE_PX,maxzoom:15});
      map.addLayer({id,type:'raster',source:id,paint:{'raster-opacity':opacity,'raster-fade-duration':0,'raster-resampling':'nearest'}},labels);
      if(water)map.addLayer({...water,id:'built-water'},labels);
    },
    setPages(features){pages=features.map(boxOf);redraw();},
    setTiles(features){if(!features.length&&!tiles.length)return;tiles=features.map(boxOf);redraw();},
    setArea(value){area=value;redraw();},
    redraw,
  };
}
