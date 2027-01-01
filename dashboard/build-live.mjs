// The tile a visitor's browser is building, drawn as it takes shape like a survey satellite's screen: a radar sweep
// while the inputs load, the ground spreads out from the middle, a line scans the roads, buildings rise, trees
// appear, then the writer's line crosses the tile and leaves the finished blocks' colours behind it. Every layer is
// the generator's own data (browser_build.watcher), sent the moment it exists; nothing here is invented or shown
// ahead of the build. The generator makes them seconds apart, so each layer waits for the one before it.
import * as THREE from './assets/vendor/three/three.module.min.js';
import {blockStyle} from './block-colors.mjs?v=blocks-3';
import {drawHud} from './build-hud.mjs?v=hud-1';

const calm=matchMedia('(prefers-reduced-motion: reduce)').matches;
const GROUND_S=1.6,ROADS_S=2.2,BUILDINGS_S=1.9,TREES_S=1.3,CHUNKS_S=1.4,HOLD_S=.6,HUD_MS=50,DRY=-32768;
const ROAD_COLORS=[null,0x2c8f8a,0x74f2e6,0xffc061];  // a path, a street, a main road
const TITLES={wait:'ACQUIRING AREA',ground:'MAPPING TERRAIN',roads:'SCANNING ROADS',buildings:'RAISING BUILDINGS',trees:'RESOLVING CANOPY',
  chunks:'WRITING BLOCKS',done:'TILE COMPLETE'};
// Where the camera stands for each layer: height angle and distance in tile widths.
const VIEWS={wait:[1,1.5],ground:[.8,1.45],roads:[1.12,1.45],buildings:[.62,1.34],trees:[.55,1.25],chunks:[.74,1.42],done:[.6,1.34]};
const number=value=>Math.round(value).toLocaleString('en-US');
const grid=(bytes,n,offset,Type)=>new Type(bytes.buffer.slice(bytes.byteOffset+offset,bytes.byteOffset+offset+n*n*Type.BYTES_PER_ELEMENT));
const colorOf=(name,top=true)=>{const style=blockStyle(String(name||'stone').replace(/\[.*$/,''));return new THREE.Color(...(top?style.top:style.rgb).map(v=>v/255));};

// lonlat, page and tile are only for the readouts.
export function liveBuild(canvas,{page='',tile='',lonlat=null}={}){
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:false});
  renderer.setPixelRatio(Math.min(2,devicePixelRatio||1));renderer.autoClear=false;
  const scene=new THREE.Scene();scene.background=new THREE.Color(0x050c10);
  scene.add(new THREE.HemisphereLight(0xffffff,0x6a7070,1.5));
  const sun=new THREE.DirectionalLight(0xffffff,1.9);sun.position.set(-.5,1,.35);scene.add(sun);
  const camera=new THREE.PerspectiveCamera(38,1,1,6000);
  const box=new THREE.BoxGeometry(1,1,1);box.translate(0,.5,0);  // grows upward from its base
  const matrix=new THREE.Matrix4(),point=new THREE.Vector3(),layers=[],shown=[];
  const shared={uWriter:{value:-1e6},uSpan:{value:512},uLow:{value:0},uHigh:{value:60}};
  let ground=null,palette=[],cell=2,size=0,span=512,base=0,top=40,yaw=.7,dragging=null,frame=0,stopped=false,last=0;
  let writer=null,cursor=0,note='',eta='',hudAt=-1e9,pose=null,middle=null,received=0;
  let settled=null;
  const facts={};
  // The next layer starts when the last one has finished appearing.
  function slot(name,duration){
    const start=Math.max(performance.now()/1000,cursor);cursor=start+(calm?0:duration);
    shown.push({name,start,duration:calm?0:duration});return start;
  }
  const part=(name,seconds)=>{const s=shown.find(s=>s.name===name);return !s||seconds<s.start?0:s.duration?Math.min(1,(seconds-s.start)/s.duration):1;};

  // The readouts are a second picture over the first, in the same canvas.
  const hud=document.createElement('canvas'),pen=hud.getContext('2d'),glass=new THREE.CanvasTexture(hud);
  glass.colorSpace=THREE.SRGBColorSpace;glass.minFilter=glass.magFilter=THREE.LinearFilter;glass.generateMipmaps=false;
  const overlay=new THREE.Scene(),flat=new THREE.OrthographicCamera(-1,1,1,-1,0,1);
  const pane=new THREE.Mesh(new THREE.PlaneGeometry(2,2),new THREE.MeshBasicMaterial({map:glass,transparent:true,depthTest:false,depthWrite:false}));
  overlay.add(pane);

  function fit(){
    const {width,height}=canvas.getBoundingClientRect();
    if(!width||!height)return;
    renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();
    const ratio=renderer.getPixelRatio();
    hud.width=Math.round(width*ratio);hud.height=Math.round(height*ratio);glass.dispose();hudAt=-1e9;
  }
  function place(name,passed){
    const [angle,distance]=VIEWS[name]||VIEWS.wait,goal=[angle,distance*span,middle??(base+top)/2],k=calm||!pose?1:1-Math.exp(-passed*1.7);
    pose=pose?pose.map((v,i)=>v+(goal[i]-v)*k):goal;
    const [a,d,y]=pose,lift=Math.max(1,.55+.45*Math.min(2,1.8/camera.aspect));  // a narrow canvas stands further back
    camera.position.set(Math.sin(yaw)*Math.cos(a)*d*lift,y+Math.sin(a)*d*lift,Math.cos(yaw)*Math.cos(a)*d*lift);
    camera.lookAt(0,y,0);
  }
  const at=(col,row)=>[(col+.5)*cell-span/2,(row+.5)*cell-span/2];

  // Each cell of a layer is an instance that appears t seconds after the layer starts. Until the writer has passed it
  // stands in the scan's own colours, bright where it has just appeared; behind the writer it has its blocks' colour.
  function columns(cells,material,{grow=0,pop=false,tint,scan=false},start){
    const own={uElapsed:{value:-1},uGrow:{value:grow},uPop:{value:pop?1:0},uTint:{value:new THREE.Color(tint||0xffffff)}};
    material.onBeforeCompile=shader=>{
      Object.assign(shader.uniforms,shared,own);
      shader.vertexShader=shader.vertexShader.replace('#include <common>',`#include <common>
attribute float aT;uniform float uElapsed,uGrow,uPop;varying float vAge;varying vec3 vPlace;`)
        .replace('#include <begin_vertex>',`#include <begin_vertex>
vAge=uElapsed-aT;
float k=uGrow>0.?1.-pow(1.-clamp(vAge/uGrow,0.,1.),3.):1.;
transformed.y*=k;if(uPop>.5)transformed.xz*=k;
if(vAge<0.)transformed=vec3(0.);
vPlace=(modelMatrix*instanceMatrix*vec4(transformed,1.)).xyz;`);
      shader.fragmentShader=shader.fragmentShader.replace('#include <common>',`#include <common>
uniform float uWriter,uSpan,uLow,uHigh;uniform vec3 uTint;varying float vAge;varying vec3 vPlace;`)
        .replace('#include <opaque_fragment>',`#include <opaque_fragment>
${scan?`if(vPlace.z<uWriter)discard;
gl_FragColor.rgb*=.7+2.2*exp(-max(vAge,0.)*2.6);`:`
float light=dot(gl_FragColor.rgb,vec3(.3,.6,.1));
float rise=clamp((vPlace.y-uLow)/max(1.,uHigh-uLow),0.,1.);
vec3 scan=uTint*(.012+light*(.13+.42*rise));
vec2 g=(vPlace.xz+uSpan*.5)/64.;vec2 e=abs(fract(g-.5)-.5)/max(fwidth(g),vec2(1e-4));
scan+=uTint*.14*(1.-min(1.,min(e.x,e.y)));
scan+=uTint*.4*exp(-max(vAge,0.)*4.5);
gl_FragColor.rgb=mix(scan,gl_FragColor.rgb,step(vPlace.z,uWriter));`}
gl_FragColor.rgb+=vec3(1.,.55,.16)*.7*exp(-abs(vPlace.z-uWriter)/5.);`);
    };
    material.customProgramCacheKey=()=>'live'+(scan?'-scan':'');
    const mesh=new THREE.InstancedMesh(box.clone(),material,cells.length),times=new Float32Array(cells.length);
    let end=0;
    cells.forEach((c,i)=>{
      mesh.setColorAt(i,c.color);times[i]=calm?0:c.t;end=Math.max(end,times[i]);
      matrix.makeScale(cell,Math.max(.01,c.h),cell).setPosition(c.x,c.y,c.z);mesh.setMatrixAt(i,matrix);
    });
    mesh.geometry.setAttribute('aT',new THREE.InstancedBufferAttribute(times,1));
    mesh.frustumCulled=false;mesh.visible=false;scene.add(mesh);
    layers.push({mesh,own,start,end:end+grow,done:false});
  }

  // Light on the scan itself: a curtain along the line, added to what is behind it.
  function curtain(color){
    const material=new THREE.ShaderMaterial({transparent:true,depthWrite:false,side:THREE.DoubleSide,blending:THREE.AdditiveBlending,
      uniforms:{uColor:{value:new THREE.Color(color)}},vertexShader:'varying vec2 vUv;void main(){vUv=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
      fragmentShader:'uniform vec3 uColor;varying vec2 vUv;void main(){float a=pow(1.-vUv.y,2.2)*.5+smoothstep(.035,0.,vUv.y);gl_FragColor=vec4(uColor,a);}'});
    const mesh=new THREE.Mesh(new THREE.PlaneGeometry(1,1).translate(0,.5,0),material);
    mesh.visible=false;scene.add(mesh);return mesh;
  }
  const beam=curtain(0x74f2e6),edge=curtain(0xffa63d);beam.rotation.y=Math.PI/2;

  // While there is nothing to show yet: the tile's empty square, 64 m a cell, under a radar sweep.
  const lines=new THREE.GridHelper(1,8,0x3aa79e,0x1c5a57);lines.material.transparent=true;scene.add(lines);
  const radar=new THREE.Mesh(new THREE.PlaneGeometry(1,1),new THREE.ShaderMaterial({transparent:true,depthWrite:false,
    uniforms:{uTurn:{value:0},uShow:{value:1}},vertexShader:'varying vec2 vUv;void main(){vUv=uv*2.-1.;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader:`uniform float uTurn,uShow;varying vec2 vUv;void main(){float r=length(vUv);if(r>1.)discard;
float a=mod(atan(vUv.y,vUv.x)-uTurn,6.28318)/6.28318;
float ring=smoothstep(.012,0.,abs(fract(r*4.+.5)-.5)/4.);
gl_FragColor=vec4(.45,.95,.9,uShow*(pow(a,7.)*.5+ring*.22));}`}));
  radar.rotation.x=-Math.PI/2;scene.add(radar);

  function onGround({meta,bytes}){
    size=meta.size;cell=meta.cell;span=size*cell;palette=meta.palette;shared.uSpan.value=span;
    const tops=grid(bytes,size,0,Int16Array),water=grid(bytes,size,size*size*2,Int16Array),surface=grid(bytes,size,size*size*4,Uint8Array);
    ground=tops;
    let low=Infinity,high=-Infinity;for(const v of tops){low=Math.min(low,v);high=Math.max(high,v);}
    base=low-6;top=high;middle=(low+high)/2;facts.relief=high-low;
    const land=[],wet=[],colors=new Map(),color=code=>{if(!colors.has(code))colors.set(code,colorOf(palette[code]));return colors.get(code);};
    const blue=colorOf('water');
    for(let row=0;row<size;row++)for(let col=0;col<size;col++){
      const i=row*size+col,t=Math.hypot(row-size/2,col-size/2)/(size*.71)*GROUND_S,[x,z]=at(col,row);  // outwards from the middle
      land.push({x,z,y:base,h:tops[i]+1-base,t,color:color(surface[i])});
      if(water[i]!==DRY&&water[i]>tops[i]){wet.push({x,z,y:tops[i]+1,h:water[i]-tops[i],t,color:blue});top=Math.max(top,water[i]);}
    }
    shared.uLow.value=low;shared.uHigh.value=Math.max(low+12,high);
    const start=slot('ground',GROUND_S+.2);
    columns(land,new THREE.MeshLambertMaterial(),{tint:0x4fd0c6},start);
    if(wet.length)columns(wet,new THREE.MeshLambertMaterial({transparent:true,opacity:.75}),{tint:0x3f8fe0},start);
  }
  const groundAt=(row,col)=>ground[Math.min(size-1,row)*size+Math.min(size-1,col)];
  // The line crosses west to east; every road cell lights as it passes.
  function onRoads({meta,bytes}){
    if(!ground)return;
    const n=meta.size,roads=grid(bytes,n,0,Uint8Array),cells=[],colors=ROAD_COLORS.map(c=>c===null?null:new THREE.Color(c));
    for(let row=0;row<n;row++)for(let col=0;col<n;col++){
      const kind=roads[row*n+col];if(!kind)continue;
      const [x,z]=at(col,row);
      cells.push({x,z,y:groundAt(row,col)+1,h:.5,t:(col+.5)/n*ROADS_S,color:colors[Math.min(3,kind)]});
    }
    facts.roads=meta.count;
    if(cells.length)columns(cells,new THREE.MeshBasicMaterial(),{scan:true},slot('roads',ROADS_S+.2));
  }
  function onBuildings({meta,bytes}){
    if(!ground)return;
    const n=meta.size,roofs=grid(bytes,n,0,Int16Array),walls=grid(bytes,n,n*n*2,Uint8Array),cells=[];
    let peak=null;
    for(let row=0;row<n;row++)for(let col=0;col<n;col++){
      const i=row*n+col,roof=roofs[i],g=groundAt(row,col);
      if(roof<=g)continue;
      const [x,z]=at(col,row);top=Math.max(top,roof);
      if(!peak||roof-g>peak.h)peak={x,z,y:roof,h:roof-g};
      cells.push({x,z,y:g+1,h:roof-g,t:(row+col)/(2*n)*1.1+Math.random()*.25,color:colorOf(palette[walls[i]],false)});
    }
    facts.buildings=meta.count;facts.peak=peak;
    if(cells.length)columns(cells,new THREE.MeshLambertMaterial(),{grow:.55,tint:0xd4f8ff},slot('buildings',BUILDINGS_S));
    shared.uHigh.value=Math.max(shared.uHigh.value,shared.uLow.value+(peak?.h||0)*.6);
  }
  function onTrees({meta,bytes}){
    if(!ground)return;
    const n=meta.size,crowns=grid(bytes,n,0,Int16Array),leaves=grid(bytes,n,n*n*2,Uint8Array),cells=[];
    let peak=null;
    for(let row=0;row<n;row++)for(let col=0;col<n;col++){
      const i=row*n+col;if(!crowns[i])continue;
      const [x,z]=at(col,row),high=crowns[i]-groundAt(row,col),depth=Math.min(5,Math.max(2,high-1));
      if(!peak||high>peak.h)peak={x,z,y:crowns[i],h:high};
      cells.push({x,z,y:crowns[i]+1-depth,h:depth,t:Math.random()*(TREES_S-.35),color:colorOf(palette[leaves[i]])});
    }
    facts.trees=meta.count;facts.crown=peak;
    if(cells.length)columns(cells,new THREE.MeshLambertMaterial(),{grow:.35,pop:true,tint:0x63f58c},slot('trees',TREES_S));
  }
  function onChunks({meta}){
    if(!ground)return;
    writer??={start:slot('chunks',CHUNKS_S),target:0,at:0,ended:null};
    facts.done=meta.done;facts.total=meta.total;
    writer.target=meta.total?meta.done/meta.total:0;
  }
  // The writer's line follows the chunks a little behind, north to south as they are written.
  function drawWriter(seconds,passed){
    if(!writer||seconds<writer.start)return;
    writer.at=calm?writer.target:Math.min(writer.target,writer.at+passed/(CHUNKS_S-.1));
    const z=-span/2+writer.at*span;
    if(writer.at>=1&&writer.ended===null)writer.ended=seconds;
    shared.uWriter.value=writer.ended===null?z:1e6;
    edge.visible=!calm&&writer.ended===null;
    edge.position.set(0,base,z);edge.scale.set(span,top-base+span*.12,1);
  }

  // What the reticle is on: the place in the scene, and what is measured there.
  function target(name,seconds){
    const f=part(name,seconds);
    if(calm&&name!=='buildings'&&name!=='trees')return null;
    if(name==='roads'&&f<1)return {x:f*span-span/2,y:middle,z:0,label:`SWEEP ${number(f*span)} M E`};
    if(name==='buildings'&&facts.peak)return {...facts.peak,label:`TALLEST ${facts.peak.h} M`};
    if(name==='trees'&&facts.crown)return {...facts.crown,label:`TALLEST CROWN ${facts.crown.h} M`};
    if(name==='chunks'&&writer)return {x:0,y:middle,z:-span/2+writer.at*span,label:`ROW ${Math.min(32,Math.floor(writer.at*32)+1)} / 32`};
    return null;
  }
  function rows(seconds){
    const passed=(...names)=>names.some(name=>shown.some(s=>s.name===name&&s.start<=seconds));
    const row=(label,name,later,scan,full)=>{
      const f=part(name,seconds);
      return {label,part:f,value:f>=1?full():f>0?scan(f):!shown.some(s=>s.name===name)&&passed(...later)?'NONE HERE':'STANDBY'};
    };
    const part4=writer&&seconds>=writer.start?writer.at:0;
    return [
      row('TERRAIN','ground',[],f=>`MAP ${number(f*100)}%`,()=>`${facts.relief} M RELIEF`),
      row('ROADS','roads',['buildings','trees','chunks'],f=>`SCAN ${number(f*facts.roads)} / ${number(facts.roads)}`,()=>`${number(facts.roads)} SEGMENTS`),
      row('BUILDINGS','buildings',['trees','chunks'],f=>`${number(f*facts.buildings)} / ${number(facts.buildings)} LOCK`,()=>`${number(facts.buildings)} LOCKED`),
      row('CANOPY','trees',['chunks'],f=>`${number(f*facts.trees)} / ${number(facts.trees)}`,()=>`${number(facts.trees)} CROWNS`),
      {label:'CHUNKS',part:part4,value:part4?`${number(Math.min(facts.done,part4*facts.total))} / ${number(facts.total)}`:'STANDBY'}];
  }
  function drawGlass(name,since,seconds){
    const {clientWidth:w,clientHeight:h}=canvas;
    if(!w||!h)return;
    let mark=target(name,seconds);
    if(mark){
      point.set(mark.x,mark.y,mark.z).project(camera);
      const close=calm?1:Math.min(1,since/.6),x=(point.x+1)/2*w,y=(1-point.y)/2*h;
      mark=Math.abs(point.x)<.95&&Math.abs(point.y)<.95?{x,y,size:24+(1-close)**3*140,label:close>.8?mark.label:''}:null;
    }
    pen.setTransform(hud.width/w,0,0,hud.height/h,0,0);
    drawHud(pen,{w,h,seconds,calm,page,tile,lonlat,title:TITLES[name],titleAge:since,rows:rows(seconds),note,eta,target:mark});
    glass.needsUpdate=true;
  }

  function animate(now){
    if(stopped)return;
    frame=requestAnimationFrame(animate);
    const seconds=now/1000,passed=Math.min(.1,seconds-last);last=seconds;
    for(const layer of layers){
      if(layer.done)continue;
      const elapsed=calm?1e6:seconds-layer.start;
      layer.mesh.visible=elapsed>=0;layer.own.uElapsed.value=elapsed;
      layer.done=elapsed>layer.end+3;  // the light of appearing has died away
    }
    drawWriter(seconds,passed);
    const current=shown.findLast(s=>s.start<=seconds),ended=writer?.ended??null;
    const name=ended!==null?'done':current?.name||'wait',since=seconds-(ended??current?.start??0);
    const sweep=part('roads',seconds);
    beam.visible=!calm&&sweep>0&&sweep<1;
    if(beam.visible){beam.position.set(sweep*span-span/2,base,0);beam.scale.set(span,top-base+span*.14,1);}
    const laid=part('ground',seconds);
    lines.visible=radar.visible=laid<1;lines.scale.setScalar(span);radar.scale.set(span,span,1);
    lines.position.y=radar.position.y=middle??0;lines.material.opacity=1-laid;
    radar.material.uniforms.uTurn.value=calm?0:-seconds*1.9;radar.material.uniforms.uShow.value=calm?0:Math.max(0,1-laid*4);
    if(settled&&cursor<=seconds&&(!writer||ended!==null&&seconds>=ended+(calm?0:HOLD_S)))settled();
    if(!dragging&&!calm)yaw+=passed*.1;
    place(name,passed);
    renderer.clear();renderer.render(scene,camera);
    if(now-hudAt>(calm?250:HUD_MS)){hudAt=now;drawGlass(name,since,seconds);}
    renderer.render(overlay,flat);
  }
  canvas.addEventListener('pointerdown',event=>{dragging={x:event.clientX,yaw};canvas.setPointerCapture(event.pointerId);});
  canvas.addEventListener('pointermove',event=>{if(dragging)yaw=dragging.yaw-(event.clientX-dragging.x)*.008;});
  canvas.addEventListener('pointerup',()=>{dragging=null;});
  const resize=new ResizeObserver(fit);resize.observe(canvas);fit();place('wait',0);
  frame=requestAnimationFrame(animate);

  function drop(object){object.geometry?.dispose?.();object.material?.dispose?.();}
  return {
    stage(message){received++;({ground:onGround,roads:onRoads,buildings:onBuildings,trees:onTrees,chunks:onChunks})[message.name]?.(message);},
    // The worker's last sentence and the time left, for the readouts.
    note(text){note=text;},
    eta(text){eta=text;},
    // Python died and the build starts again: back to the empty square.
    restart(){
      for(const {mesh} of layers){scene.remove(mesh);drop(mesh);mesh.dispose();}
      layers.length=shown.length=0;ground=writer=null;cursor=0;received=0;edge.visible=beam.visible=false;shared.uWriter.value=-1e6;
      for(const key of Object.keys(facts))delete facts[key];
    },
    // Resolves once everything received so far has appeared; at once when nothing came.
    settled:()=>received?new Promise(resolve=>{settled=resolve;}):Promise.resolve(),
    dispose(){
      stopped=true;cancelAnimationFrame(frame);resize.disconnect();
      scene.traverse(drop);overlay.traverse(drop);box.dispose();glass.dispose();
      renderer.dispose();renderer.forceContextLoss?.();
    }
  };
}
