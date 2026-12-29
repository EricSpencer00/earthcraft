// The readouts over the live build (build-live.mjs): a surveillance-film display drawn on a 2D canvas. Every figure
// is the build's own: counts and heights from the generator's layers, the tile's coordinates, the clock.
const TEAL='#8ff0e4',DIM='rgba(143,240,228,.72)',FAINT='rgba(143,240,228,.22)',AMBER='#ffc061',PANEL='rgba(4,12,16,.66)';
const GLYPHS='ABCDEFGHJKLMNPRSTUVXYZ0123456789/#';
const font=(size,weight=500)=>`${weight} ${size}px ui-monospace,"SFMono-Regular",Menlo,Consolas,"DejaVu Sans Mono",monospace`;
const degrees=(value,plus,minus)=>`${Math.abs(value).toFixed(5)}° ${value<0?minus:plus}`;

function brackets(g,x,y,w,h,arm){
  g.beginPath();
  for(const [cx,cy,dx,dy] of [[x,y,1,1],[x+w,y,-1,1],[x,y+h,1,-1],[x+w,y+h,-1,-1]]){
    g.moveTo(cx+dx*arm,cy);g.lineTo(cx,cy);g.lineTo(cx,cy+dy*arm);
  }
  g.stroke();
}
// A title settles into place letter by letter over its first moments.
const settle=(text,age)=>age>=.45?text:[...text].map((c,i)=>c===' '||age/.45>i/text.length?c:GLYPHS[(i*7+Math.floor(age*40))%GLYPHS.length]).join('');

// view: {w, h, seconds, calm, page, tile, lonlat, title, titleAge, rows:[{label,value,part}], note, eta, target:{x,y,size,label}|null}
export function drawHud(g,view){
  const {w,h,seconds,calm}=view,small=w<430,text=small?9:10.5,line=small?13:16,pad=small?10:14;
  g.clearRect(0,0,w,h);
  const shade=g.createRadialGradient(w/2,h/2,h*.35,w/2,h/2,Math.hypot(w,h)*.56);
  shade.addColorStop(0,'rgba(2,8,11,0)');shade.addColorStop(1,'rgba(2,8,11,.82)');
  g.fillStyle=shade;g.fillRect(0,0,w,h);
  g.fillStyle='rgba(0,0,0,.10)';for(let y=0;y<h;y+=3)g.fillRect(0,y,w,1);
  if(!calm){  // one faint band rolling down the picture
    const y=(seconds*38)%(h+60)-60,band=g.createLinearGradient(0,y,0,y+60);
    band.addColorStop(0,'rgba(143,240,228,0)');band.addColorStop(1,'rgba(143,240,228,.05)');
    g.fillStyle=band;g.fillRect(0,y,w,60);
  }
  g.lineWidth=1.25;g.strokeStyle=DIM;brackets(g,6.5,6.5,w-13,h-13,small?12:18);
  g.strokeStyle=FAINT;g.lineWidth=1;g.beginPath();  // ruler ticks along the bottom and right edges
  for(let i=1;i<16;i++){const long=i%4===0?6:3;g.moveTo(w*i/16,h-7);g.lineTo(w*i/16,h-7-long);g.moveTo(w-7,h*i/16);g.lineTo(w-7-long,h*i/16);}
  g.stroke();
  g.textBaseline='alphabetic';

  // Top left: what is being built. Top right: when and where.
  const top=pad+text;
  g.textAlign='left';g.font=font(text,700);
  g.fillStyle=calm||seconds%1.2<.75?'#ff6b57':'rgba(255,107,87,.25)';g.beginPath();g.arc(pad+4,top-text*.35,3,0,7);g.fill();
  g.fillStyle=TEAL;g.fillText('LIVE BUILD',pad+13,top);
  g.font=font(text);g.fillStyle=DIM;
  if(view.tile)g.fillText(small?`TILE ${view.tile}`:`${view.page.toUpperCase()} · TILE ${view.tile}`,pad,top+line);
  g.textAlign='right';
  const stamp=new Date().toISOString();
  g.fillStyle=TEAL;g.fillText(small?`${stamp.slice(11,19)}Z`:`${stamp.slice(0,10)} ${stamp.slice(11,calm?19:21)}Z`,w-pad,top);
  g.fillStyle=DIM;
  if(view.lonlat){
    const [lon,lat]=view.lonlat;
    if(small){g.fillText(degrees(lat,'N','S'),w-pad,top+line);g.fillText(degrees(lon,'E','W'),w-pad,top+2*line);}
    else{g.fillText(`${degrees(lat,'N','S')}  ${degrees(lon,'E','W')}`,w-pad,top+line);g.fillText('512 × 512 M · 1 BLOCK = 1 M',w-pad,top+2*line);}
  }

  // The reticle closes on what the build is working on.
  if(view.target){
    const {x,y,size,label}=view.target,r=size/2;
    g.strokeStyle=AMBER;g.lineWidth=1.4;brackets(g,x-r,y-r,size,size,Math.min(9,size/3));
    g.beginPath();g.moveTo(x-3,y);g.lineTo(x+3,y);g.moveTo(x,y-3);g.lineTo(x,y+3);g.stroke();
    if(label){
      g.font=font(text,700);const wide=g.measureText(label).width+10,left=x+r+wide+8>w-8;
      const lx=left?x-r-8-wide:x+r+8;
      g.fillStyle=PANEL;g.fillRect(lx,y-text*.5-5,wide,text+9);
      g.fillStyle=AMBER;g.textAlign='left';g.fillText(label,lx+5,y+text*.4);
    }
  }

  // Bottom left: one row for each layer.
  const label=small?58:72,bar=small?34:64,wide=label+bar+(small?100:124),high=view.rows.length*line+10,y0=h-pad-high;
  g.fillStyle=PANEL;g.fillRect(pad-4,y0,wide,high);
  g.fillStyle='rgba(143,240,228,.5)';g.fillRect(pad-4,y0,1.5,high);
  view.rows.forEach((row,i)=>{
    const y=y0+5+line*(i+.72),live=row.part>0&&row.part<1;
    g.font=font(text,live?700:500);g.textAlign='left';
    g.fillStyle=live?AMBER:row.part>=1?TEAL:'rgba(143,240,228,.45)';
    g.fillText(row.label,pad+4,y);g.fillText(row.value,pad+label+bar+10,y);
    g.fillStyle=FAINT;g.fillRect(pad+label+4,y-text*.55,bar,3);
    if(row.part>0){g.fillStyle=live?AMBER:TEAL;g.fillRect(pad+label+4,y-text*.55,bar*Math.min(1,row.part),3);}
  });
  g.font=font(small?11:13,700);g.fillStyle=AMBER;g.textAlign='left';
  g.fillText(calm?view.title:settle(view.title,view.titleAge),pad-2,y0-9);

  // Bottom right: the time left, and the worker's last word.
  let note=view.note&&!small?view.note:'';
  g.font=font(text-1);const room=w-wide-pad*2-24;
  while(note.length>8&&g.measureText(note).width>room)note=note.slice(0,-2).trimEnd()+'…';
  if(view.eta||note){
    const left=Math.max(g.measureText(note).width,small?92:128)+12,tall=small?18:line*2+4;
    g.fillStyle=PANEL;g.fillRect(w-pad-left,h-pad-tall,left+4,tall);
  }
  g.textAlign='right';
  if(view.eta){g.font=font(small?11:14,700);g.fillStyle=TEAL;g.fillText('EST. '+view.eta.replace('about ','').toUpperCase(),w-pad-4,h-pad-(small?5:line+4));}
  if(note){g.font=font(text-1);g.fillStyle=DIM;g.fillText(note,w-pad-4,h-pad-4);}
}
