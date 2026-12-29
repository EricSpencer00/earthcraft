// How long a tile being built in this browser still needs. An estimate, and labelled as one: it starts from this
// browser's earlier builds (or a typical build), follows this build's own pace, and once chunks are being written
// it uses the rate they are written at.
// The steps of a build (tile-worker.mjs) and how long each takes in seconds. The defaults are the Chromium build in
// the browser-build workflow (Dec 2026: 5, 3, 6, 5, 4, 2, 1), raised for slower devices and connections.
export const STEPS=[['boot',12],['inputs',5],['sources',10],['place',7],['chunks',6],['verify',2],['package',1]];
const NAMES=STEPS.map(([name])=>name);
// The step that is over when the worker reports each phase.
const ENDS={building:'boot',inputs_ready:'inputs',sources:'sources',lq_build:'chunks',verify:'verify',package:'package'};
const SMOOTH_S=3,PRIOR_S=5,KEY='earthcraft-build-times',KEEP=8;
const median=values=>{const v=[...values].sort((a,b)=>a-b),m=v.length>>1;return v.length%2?v[m]:(v[m-1]+v[m])/2;};

// Times are in seconds, on any one clock.
export function buildEta({history=[],now=0}={}){
  const expected=Object.fromEntries(STEPS.map(([name,usual])=>{
    const seen=history.map(times=>times?.[name]).filter(s=>Number.isFinite(s)&&s>=0);
    return [name,seen.length?median(seen):usual];
  }));
  let step=0,since=now,times={},booted=false,chunks=null,shown=null,at=now;
  const next=(index,t)=>{
    if(index<=step)return;
    // A worker that already has Python starts at once: that is not how long a start takes.
    if(index===step+1&&(step||booted))times[NAMES[step]]=t-since;
    step=index;since=t;
  };
  function remaining(t){
    if(step>=NAMES.length)return 0;
    // This build against the expected times; the start is a download and says little about the rest.
    let spent=0,planned=0;
    for(let i=1;i<step;i++)if(NAMES[i] in times){spent+=times[NAMES[i]];planned+=expected[NAMES[i]];}
    const here=t-since;
    if(step&&here>expected[NAMES[step]]){spent+=here;planned+=expected[NAMES[step]];}
    const pace=Math.min(4,Math.max(.4,(spent+PRIOR_S)/(planned+PRIOR_S)));
    const share=name=>expected[name]*(name==='boot'?1:pace);
    let left=Math.max(0,share(NAMES[step])-here);
    if(measured())left=Math.max(0,(chunks.total-chunks.done)*(chunks.at-chunks.from)/(chunks.done-chunks.first)-(t-chunks.at));
    for(const name of NAMES.slice(step+1))left+=share(name);
    return left;
  }
  const measured=()=>NAMES[step]==='chunks'&&chunks?.done>chunks.first;
  return {
    phase(name,t){
      if(name==='boot')booted=true;
      else if(name==='restart'){step=0;since=t;times={};chunks=null;booted=true;}  // Python died: every step again
      else if(ENDS[name])next(NAMES.indexOf(ENDS[name])+1,t);
    },
    chunks(done,total,t){
      next(NAMES.indexOf('chunks'),t);
      if(!chunks)chunks={first:done,from:t,done,total,at:t};
      else Object.assign(chunks,{done,total,at:t});
    },
    // Seconds left, smoothed: it runs down with the clock and leans towards each new estimate, never below 0.
    read(t){
      const left=remaining(t),passed=Math.max(0,t-at);at=t;
      if(shown===null||step>=NAMES.length)shown=left;  // a finished build has nothing left to smooth
      else{const ticked=Math.max(0,shown-passed);shown=ticked+(left-ticked)*(1-Math.exp(-passed/SMOOTH_S));}
      return {seconds:shown,elapsed:t-now,finishing:shown<1,
        basis:chunks?.done>chunks?.first?'from the chunks written so far':history.length?`from your last ${history.length===1?'build':history.length+' builds'} here`:'from a typical build'};
    },
    // The seconds each finished step took, to estimate the next build from.
    times:()=>({...times})
  };
}

export const clock=seconds=>`${Math.floor(seconds/60)}:${String(Math.floor(seconds%60)).padStart(2,'0')}`;
export function timeLeft({seconds,finishing}){
  if(finishing)return 'finishing';
  return seconds>50?`about ${Math.max(1,Math.round(seconds/60))} min left`:`about ${Math.ceil(seconds/10)*10} s left`;
}
export const describeEta=reading=>`Estimate: ${timeLeft(reading)} · ${clock(reading.elapsed)} elapsed${reading.finishing?'':` · ${reading.basis}`}`;

// This browser's last builds, newest last; storage may be missing, full or hold something else.
export function loadTimes(storage=globalThis.localStorage){
  try{const list=JSON.parse(storage.getItem(KEY));return Array.isArray(list)?list.filter(t=>t&&typeof t==='object').slice(-KEEP):[];}catch{return [];}
}
export function saveTimes(times,storage=globalThis.localStorage){
  const rounded=Object.fromEntries(Object.entries(times).filter(([name])=>NAMES.includes(name)).map(([name,s])=>[name,Math.round(s*10)/10]));
  try{storage.setItem(KEY,JSON.stringify([...loadTimes(storage),rounded].slice(-KEEP)));}catch{}
}
