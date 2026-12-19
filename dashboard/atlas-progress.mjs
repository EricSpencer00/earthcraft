// Whole-Earth atlas progress, read live from the ledger the hourly runs publish
// (tiles/atlas/v3/ec1/ledger.json, newest shard first). The Chicago snapshot on the map is a
// separate, older world; without this the atlas pages the runs build every hour never show.
import {pageBounds} from './atlas.mjs?v=atlas-5';
import {atlasReader,LEDGER} from './atlas-lookup.mjs?v=lookup-11';
import {EARTH_BREADTH} from './layers.mjs?v=layers-2';
import {staleParts} from './atlas-versions.mjs?v=versions-2';

const PAGE=/^ec1\/b(\d{4})\/c(\d{4})$/;
// Pages the map draws, and what each means to a visitor. Sea, empty and deferred pages have nothing to show.
// A complete page built before the current trees or colour (atlas-versions.mjs) is 'basic', never plain 'built'.
export const SHOWN={complete:'built',active:'building',partial:'building'};
export const pageState=entry=>entry?.state==='complete'&&staleParts(entry).length?'basic':SHOWN[entry?.state];

export function address(id){
  const m=PAGE.exec(String(id));
  return m?{band:Number(m[1]),column:Number(m[2])}:null;
}

// {built, building, tiles, latest: {id, at}} from a ledger's pages; tiles counts built pages only.
export function summarize(ledger){
  const out={built:0,current:0,building:0,skipped:0,tiles:0,latest:null};
  for(const [id,entry] of Object.entries(ledger?.pages||{})){
    if(!address(id)||!entry)continue;
    if(entry.state==='complete'){
      out.built++;out.tiles+=Number(entry.tiles)||0;if(!staleParts(entry).length)out.current++;
      const at=Date.parse(entry.updated_utc);
      if(Number.isFinite(at)&&(!out.latest||at>out.latest.at))out.latest={id,at};
    }else if(entry.state==='active')out.building++;
    else out.skipped++;
  }
  return out;
}

// One polygon per built or building page, in longitude/latitude.
export function pagesGeoJSON(ledger){
  const features=[];
  for(const [id,entry] of Object.entries(ledger?.pages||{})){
    const page=address(id),state=pageState(entry);
    if(!page||!state)continue;
    let b;
    try{b=pageBounds(page);}catch{continue;}
    const at=Date.parse(entry.updated_utc);
    features.push({type:'Feature',properties:{id,state,tiles:Number(entry.tiles)||0,at:Number.isFinite(at)?at:0},geometry:{type:'Polygon',
      coordinates:[[[b.west,b.south],[b.east,b.south],[b.east,b.north],[b.west,b.north],[b.west,b.south]]]}});
  }
  return {type:'FeatureCollection',features};
}

// [[west,south],[east,north]] around the given features, or null.
export function extent(collection){
  let w=180,s=90,e=-180,n=-90;
  for(const feature of collection.features)for(const [x,y] of feature.geometry.coordinates[0]){
    w=Math.min(w,x);s=Math.min(s,y);e=Math.max(e,x);n=Math.max(n,y);
  }
  return collection.features.length?[[w,s],[e,n]]:null;
}

// Built and building pages, newest first, each with its centre: the map's "fly to" order.
export function tour(collection){
  return collection.features.map(f=>{const [[w,s],,[e,n]]=f.geometry.coordinates[0];return {...f.properties,center:[(w+e)/2,(s+n)/2]};})
    .sort((a,b)=>(a.state==='building')-(b.state==='building')||b.at-a.at);
}

// "12 min ago", "3 h ago", "2 days ago".
export function ago(at,now=Date.now()){
  const minutes=Math.max(0,Math.round((now-at)/60000));
  return minutes<90?`${minutes} min ago`:minutes<48*60?`${Math.round(minutes/60)} h ago`:`${Math.round(minutes/1440)} days ago`;
}

// One plain line for the overview panel.
export function sentence(summary,now=Date.now()){
  if(!summary.built&&!summary.building)return 'Whole Earth: no atlas pages finished yet.';
  const pages=n=>`${n.toLocaleString('en-US')} page${n===1?'':'s'}`;
  let text=`Whole Earth: ${pages(summary.built)} built (${summary.tiles.toLocaleString('en-US')} tiles), ${summary.current.toLocaleString('en-US')} with trees and colour`;
  if(summary.building)text+=`, ${pages(summary.building)} in progress`;
  text+='.';
  if(summary.latest){
    text+=` Last page finished ${ago(summary.latest.at,now)}.`;
  }
  return text;
}

// The runner's ledger with the pages breadth jobs built ahead of it (breadth-ledger.json): a runner entry
// wins unless it is unfinished or out of date and the breadth build is current.
export function mergeLedgers(runner,breadth){
  const pages={...(runner?.pages||{})};
  for(const [id,entry] of Object.entries(breadth?.pages||{})){
    const own=pages[id],current=entry?.state==='complete'&&!staleParts(entry).length;
    if(!own||own.state!=='complete'&&own.state!=='active'||current&&own.state==='complete'&&staleParts(own).length)pages[id]=entry;
  }
  return {...(runner||{}),pages};
}

export async function loadProgress(reader=atlasReader()){
  const [ledger,breadth]=await Promise.all([reader.json(LEDGER),reader.json(EARTH_BREADTH)]);
  const data=mergeLedgers(ledger?.data,breadth?.data);
  return {summary:summarize(data),pages:pagesGeoJSON(data)};
}
