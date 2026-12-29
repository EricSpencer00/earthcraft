// What the builders have finished, read live from the page ledgers they publish (newest shard first).
import {pageRing,parsePage} from './atlas.mjs?v=atlas-8';
import {atlasReader,LEDGER} from './atlas-lookup.mjs?v=lookup-14';
import {EARTH_BREADTH} from './layers.mjs?v=layers-5';
import {staleParts} from './atlas-versions.mjs?v=versions-2';

// Pages the map draws, and what each means to a visitor. Sea, empty and deferred pages have nothing to show.
// A complete page built before the current trees or colour (atlas-versions.mjs) is 'basic', never plain 'built'.
export const SHOWN={complete:'built',active:'building',partial:'building'};
export const pageState=entry=>entry?.state==='complete'&&staleParts(entry).length?'basic':SHOWN[entry?.state];

// One polygon per built or building page, in longitude/latitude.
export function pagesGeoJSON(ledger){
  const features=[];
  for(const [id,entry] of Object.entries(ledger?.pages||{})){
    const page=parsePage(id),state=pageState(entry);
    if(!page||!state)continue;
    const at=Date.parse(entry.updated_utc);
    features.push({type:'Feature',properties:{id,state,tiles:Number(entry.tiles)||0,at:Number.isFinite(at)?at:0},geometry:{type:'Polygon',
      coordinates:[pageRing(page)]}});
  }
  return {type:'FeatureCollection',features};
}

// Built and building pages, each with its centre: the map's "fly to" order. The page of the newest publication
// (newestId, from pipeline.mjs newestPublication) comes first, then the rest newest first; pages being built come last.
export function tour(collection,newestId=null){
  return collection.features.map(f=>{const [a,,c]=f.geometry.coordinates[0];return {...f.properties,center:[(a[0]+c[0])/2,(a[1]+c[1])/2]};})
    .sort((a,b)=>(a.state==='building')-(b.state==='building')||(b.id===newestId)-(a.id===newestId)||b.at-a.at);
}

// "12 min ago", "3 h ago", "2 days ago".
export function ago(at,now=Date.now()){
  const minutes=Math.max(0,Math.round((now-at)/60000));
  return minutes<90?`${minutes} min ago`:minutes<48*60?`${Math.round(minutes/60)} h ago`:`${Math.round(minutes/1440)} days ago`;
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
  return {pages:pagesGeoJSON(mergeLedgers(ledger?.data,breadth?.data))};
}
