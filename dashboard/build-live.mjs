// The tile a visitor's browser is building, drawn as it takes shape: the ground is laid, buildings rise, trees
// appear, then the chunks are written. Every layer is the generator's own data (browser_build.watcher), sent
// the moment it exists; nothing here is invented or shown ahead of the build. The generator makes them seconds
// apart, so each layer waits for the one before it to finish appearing.
import * as THREE from './assets/vendor/three/three.module.min.js';
import {blockStyle} from './block-colors.mjs?v=blocks-2';

const calm=matchMedia('(prefers-reduced-motion: reduce)').matches;
const LAY_S=1.8,RISE_S=.7,POP_S=1.2;
const ease=t=>1-Math.pow(1-Math.min(1,Math.max(0,t)),3);
const grid=(bytes,n,offset,Type)=>new Type(bytes.buffer.slice(bytes.byteOffset+offset,bytes.byteOffset+offset+n*n*Type.BYTES_PER_ELEMENT));
const colorOf=(name,top=true)=>{const style=blockStyle(String(name||'stone').replace(/\[.*$/,''));return new THREE.Color(...(top?style.top:style.rgb).map(v=>v/255));};

export function liveBuild(canvas){
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:false});
  renderer.setPixelRatio(Math.min(2,devicePixelRatio||1));
  const scene=new THREE.Scene();scene.background=new THREE.Color(0xc9dde6);
  scene.add(new THREE.HemisphereLight(0xffffff,0x8a8070,1.6));
  const sun=new THREE.DirectionalLight(0xffffff,1.6);sun.position.set(-.5,1,.35);scene.add(sun);
  const camera=new THREE.PerspectiveCamera(38,1,1,6000);
  const box=new THREE.BoxGeometry(1,1,1);box.translate(0,.5,0);  // grows upward from its base
  const matrix=new THREE.Matrix4(),layers=[];
  let ground=null,palette=[],cell=2,size=0,span=512,base=0,top=0,yaw=.7,dragging=null,frame=0,stopped=false,scan=null;
  let cursor=0,settle=null;const settled=new Promise(resolve=>{settle=resolve;});
  // The next layer starts when the last one has finished appearing.
  const slot=duration=>{const start=Math.max(performance.now()/1000,cursor);cursor=start+(calm?0:duration);return start;};

  function fit(){
    const {width,height}=canvas.getBoundingClientRect();
    if(!width||!height)return;
    renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();
  }
  function place(){
    const r=span*1.3,lift=Math.max(span*.8,(top-base)*1.6);
    camera.position.set(Math.sin(yaw)*r,(base+top)/2+lift,Math.cos(yaw)*r);
    camera.lookAt(0,(base+top)/2,0);
  }
  // Columns of one layer: each cell an instance, shown in order from start s over d seconds.
  function columns(cells,material,{order,grow},start){
    const mesh=new THREE.InstancedMesh(box,material,cells.length);
    mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    cells.sort((a,b)=>a.t-b.t);
    cells.forEach((c,i)=>{mesh.setColorAt(i,c.color);matrix.makeScale(0,0,0);mesh.setMatrixAt(i,matrix);});
    if(mesh.instanceColor)mesh.instanceColor.needsUpdate=true;
    scene.add(mesh);
    layers.push({mesh,cells,start,order,grow,done:false});
  }
  const at=(col,row)=>[(col+.5)*cell-span/2,(row+.5)*cell-span/2];

  function onGround({meta,bytes}){
    size=meta.size;cell=meta.cell;span=size*cell;palette=meta.palette;
    const tops=grid(bytes,size,0,Int16Array),water=grid(bytes,size,size*size*2,Int16Array),surface=grid(bytes,size,size*size*4,Uint8Array);
    ground=tops;
    let low=Infinity,high=-Infinity;for(const v of tops){low=Math.min(low,v);high=Math.max(high,v);}
    base=low-6;top=high;
    const land=[],wet=[],colors=new Map(),color=code=>{if(!colors.has(code))colors.set(code,colorOf(palette[code]));return colors.get(code);};
    const blue=colorOf('water');
    for(let row=0;row<size;row++)for(let col=0;col<size;col++){
      const i=row*size+col,t=(row+col)/(2*size)*LAY_S,[x,z]=at(col,row);
      land.push({x,z,y:base,h:tops[i]+1-base,t,color:color(surface[i])});
      if(water[i]>tops[i])wet.push({x,z,y:tops[i]+1,h:water[i]-tops[i],t:t+.3,color:blue});
      top=Math.max(top,water[i]);
    }
    const start=slot(LAY_S+.3);
    columns(land,new THREE.MeshLambertMaterial(),{order:'sweep'},start);
    if(wet.length)columns(wet,new THREE.MeshLambertMaterial({transparent:true,opacity:.75}),{order:'sweep'},start);
    place();
  }
  function onBuildings({meta,bytes}){
    if(!ground)return;
    const n=meta.size,roofs=grid(bytes,n,0,Int16Array),walls=grid(bytes,n,n*n*2,Uint8Array),cells=[];
    for(let row=0;row<n;row++)for(let col=0;col<n;col++){
      const i=row*n+col,roof=roofs[i],g=ground[Math.min(size-1,row)*size+Math.min(size-1,col)];
      if(roof<=g)continue;
      const [x,z]=at(col,row);top=Math.max(top,roof);
      cells.push({x,z,y:g+1,h:roof-g,t:(row+col)/(2*n)*1.2+Math.random()*.3,color:colorOf(palette[walls[i]],false)});
    }
    if(cells.length)columns(cells,new THREE.MeshLambertMaterial(),{order:'rise',grow:RISE_S},slot(1.5+RISE_S));
    place();
  }
  function onTrees({meta,bytes}){
    if(!ground)return;
    const n=meta.size,crowns=grid(bytes,n,0,Int16Array),leaves=grid(bytes,n,n*n*2,Uint8Array),cells=[];
    for(let row=0;row<n;row++)for(let col=0;col<n;col++){
      const i=row*n+col;if(!crowns[i])continue;
      const [x,z]=at(col,row),depth=Math.min(5,Math.max(2,crowns[i]-ground[Math.min(size-1,row)*size+Math.min(size-1,col)]-1));
      cells.push({x,z,y:crowns[i]+1-depth,h:depth,t:Math.random()*POP_S,color:colorOf(palette[leaves[i]])});
    }
    if(cells.length)columns(cells,new THREE.MeshLambertMaterial(),{order:'pop',grow:.35},slot(POP_S+.35));
  }
  // Chunks written so far: a pale sheet over the finished rows, with a bright edge where the writer is.
  function onChunks({meta}){
    if(!ground)return;
    if(!scan){
      const sheet=new THREE.Mesh(new THREE.PlaneGeometry(1,1),new THREE.MeshBasicMaterial({color:0xffffff,transparent:true,opacity:.18,depthWrite:false}));
      const edge=new THREE.Mesh(new THREE.BoxGeometry(span,1.5,2),new THREE.MeshBasicMaterial({color:0xf2b544}));
      sheet.rotation.x=-Math.PI/2;sheet.visible=edge.visible=false;scene.add(sheet,edge);
      scan={sheet,edge,start:slot(1.2),target:0,shown:0,fade:null};
    }
    scan.target=meta.total?meta.done/meta.total:0;
  }
  // The sheet follows the writer, a little behind it, and fades once every chunk is written.
  function drawScan(seconds){
    if(!scan||seconds<scan.start)return;
    scan.shown=calm?scan.target:Math.min(scan.target,scan.shown+.012);
    const depth=scan.shown*span,y=top+4;
    scan.sheet.visible=scan.edge.visible=scan.fade===null;
    scan.sheet.scale.set(span,Math.max(.01,depth),1);scan.sheet.position.set(0,y,-span/2+depth/2);
    scan.edge.position.set(0,y,-span/2+depth);
    if(scan.shown>=1&&scan.fade===null)scan.fade=seconds;
  }

  function animate(now){
    if(stopped)return;
    frame=requestAnimationFrame(animate);
    const seconds=now/1000;
    for(const layer of layers){
      if(layer.done)continue;
      const elapsed=calm?1e9:seconds-layer.start;let pending=false;
      layer.cells.forEach((c,i)=>{
        const k=layer.grow?ease((elapsed-c.t)/layer.grow):elapsed>=c.t?1:0;
        if(k<1)pending=true;
        const h=layer.order==='rise'?c.h*k:c.h,w=layer.order==='pop'?cell*k:cell;
        matrix.makeScale(k>0?w:0,k>0?Math.max(.01,h):0,k>0?w:0).setPosition(c.x,c.y,c.z);
        layer.mesh.setMatrixAt(i,matrix);
      });
      layer.mesh.instanceMatrix.needsUpdate=true;
      layer.done=!pending;
    }
    drawScan(seconds);
    if(layers.length&&layers.every(layer=>layer.done)&&seconds>=cursor&&(!scan||scan.fade!==null))settle();
    if(!dragging&&!calm)yaw+=.0016;
    place();renderer.render(scene,camera);
  }
  canvas.addEventListener('pointerdown',event=>{dragging={x:event.clientX,yaw};canvas.setPointerCapture(event.pointerId);});
  canvas.addEventListener('pointermove',event=>{if(dragging)yaw=dragging.yaw-(event.clientX-dragging.x)*.008;});
  canvas.addEventListener('pointerup',()=>{dragging=null;});
  const resize=new ResizeObserver(fit);resize.observe(canvas);fit();place();
  frame=requestAnimationFrame(animate);

  return {
    stage(message){({ground:onGround,buildings:onBuildings,trees:onTrees,chunks:onChunks})[message.name]?.(message);},
    // Resolves once everything received so far has appeared.
    settled:()=>settled,
    dispose(){
      stopped=true;cancelAnimationFrame(frame);resize.disconnect();
      scene.traverse(object=>{object.geometry?.dispose?.();object.material?.dispose?.();});
      renderer.dispose();renderer.forceContextLoss?.();
    }
  };
}
