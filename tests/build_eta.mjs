// dashboard/build-eta.mjs: the time left on a build in the browser, from earlier builds, this build's pace and its chunks.
import assert from 'node:assert/strict';
import {buildEta,timeLeft,describeEta,loadTimes,saveTimes,STEPS} from '../dashboard/build-eta.mjs';

const usual=STEPS.reduce((sum,[,s])=>sum+s,0),ENDS=['building','inputs_ready','sources','chunks','lq_build','verify','package'];
// Plays a build whose steps take these seconds, reading twice a second; chunks are written row by row.
function play(seconds,{history=[],boot=true,until=Infinity}={}){
  const eta=buildEta({history,now:100}),reads=[];let t=100;
  const read=()=>reads.push({t:t-100,...eta.read(t)});
  read();if(boot)eta.phase('boot',t);
  seconds.forEach((length,i)=>{
    const end=t+length,first=ENDS[i]==='lq_build';let row=1;
    while(t+.5<=end&&t-100<until){
      t+=.5;
      if(first)while(row<32&&t>=end-length*(1-row/31))eta.chunks(++row*32,1024,t);
      read();
    }
    t=end;
    if(ENDS[i]==='chunks')eta.chunks(32,1024,t);else eta.phase(ENDS[i],t);
  });
  read();
  return {eta,reads,total:t-100};
}
const typical=STEPS.map(([,s])=>s);

// The first estimate is a typical build, or the median of this browser's earlier ones, and says which.
assert.equal(buildEta().read(0).seconds,usual);
assert.match(describeEta(buildEta().read(0)),/^Estimate: about 50 s left · 0:00 elapsed · from a typical build$/);
const slow=Object.fromEntries(STEPS.map(([name,s])=>[name,s*10])),odd=Object.fromEntries(STEPS.map(([name])=>[name,9999]));
assert.equal(buildEta({history:[slow,odd,slow]}).read(0).seconds,usual*10);
assert.match(describeEta(buildEta({history:[slow,slow,odd]}).read(0)),/about 7 min left.*from your last 3 builds here/);
assert.equal(buildEta({history:[{boot:'x'},null]}).read(0).seconds,usual,'broken history is ignored');

for(const [name,steps] of [['typical',typical],['slow',typical.map(s=>s*3)],['fast',typical.map(s=>s/3)],['stuck at the end',[...typical.slice(0,6),60]]]){
  const {reads,total}=play(steps);
  for(const [i,r] of reads.entries()){
    assert.ok(Number.isFinite(r.seconds)&&r.seconds>=0,`${name}: never negative`);
    assert.ok(r.elapsed+r.seconds>=r.elapsed&&r.elapsed===r.t,`${name}: the end is never before now`);
    if(i&&r.seconds>1)assert.ok(Math.abs(r.seconds-reads[i-1].seconds)<=.5+.2*(total+usual),`${name}: no jumps (${reads[i-1].seconds} to ${r.seconds})`);
  }
  assert.ok(reads.at(-1).finishing,`${name}: says finishing at the end`);assert.equal(timeLeft(reads.at(-1)),'finishing');
}
// Halfway through writing slow chunks the rate they are written at decides.
{
  const steps=typical.map((s,i)=>i===4?60:s),{reads,total}=play(steps),half=reads.find(r=>r.t>=typical.slice(0,4).reduce((a,b)=>a+b)+30);
  assert.match(half.basis,/chunks written/);assert.ok(Math.abs(half.seconds-(total-half.t))<8,`${half.seconds} s against ${total-half.t} s`);
}
// A build slower than usual so far is expected to stay slower.
{
  const {reads}=play([12,15,30,7,6,2,1],{until:58}),at=reads.findLast(r=>r.t<=56.5);
  assert.ok(at.seconds>usual-12-5-10,`${at.seconds}`);
}
// Python dying starts every step again: the time left goes back up, the elapsed time does not.
{
  const eta=buildEta();eta.phase('boot',0);eta.phase('building',12);eta.phase('inputs_ready',17);eta.phase('sources',27);eta.read(27);
  eta.phase('restart',28);
  let r;for(let t=28;t<=40;t++)r=eta.read(t);
  assert.ok(r.seconds>usual-14&&r.elapsed===40);assert.deepEqual(eta.times(),{});
}
// What a finished build teaches: the start only when Python really started.
assert.deepEqual(Object.keys(play(typical).eta.times()),STEPS.map(([name])=>name));
assert.equal('boot' in play([0,...typical.slice(1)],{boot:false}).eta.times(),false);
// Kept in a bounded list; storage that is missing, broken or full never stops a build.
{
  let text='not json';const storage={getItem:()=>text,setItem:(_,value)=>{text=value;}};
  assert.deepEqual(loadTimes(storage),[]);
  for(let i=0;i<20;i++)saveTimes({boot:i,place:1.234,other:5},storage);
  assert.equal(loadTimes(storage).length,8);assert.deepEqual(loadTimes(storage).at(-1),{boot:19,place:1.2});
  assert.deepEqual(loadTimes(null),[]);saveTimes({boot:1},{getItem:()=>null,setItem(){throw Error('full');}});
}
assert.deepEqual([1,10,11,50,51,89,91,400].map(seconds=>timeLeft({seconds})),
  ['about 10 s left','about 10 s left','about 20 s left','about 50 s left','about 1 min left','about 1 min left','about 2 min left','about 7 min left']);
console.log('build eta passed');
