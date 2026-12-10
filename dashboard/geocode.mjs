// Street addresses and places outside places.json, from OpenStreetMap's Nominatim
// (https://operations.osmfoundation.org/policies/nominatim/). The policy allows this use with
// these limits, which this module keeps: one search per submitted query (never per keystroke),
// at most one request a second from a page, results cached for the session, the site's own
// Referer sent (the browser default), and the attribution shown beside the results.
export const NOMINATIM='https://nominatim.openstreetmap.org/search';
export const ATTRIBUTION='Address search by OpenStreetMap Nominatim · © OpenStreetMap contributors';
const MIN_INTERVAL_MS=1100,MAX_QUERY=200;

export class GeocodeError extends Error{}

// Returns lookup(query) -> {name, coordinates:[lon, lat], source:'nominatim'} or null when nothing matches.
export function geocoder({fetch:fetcher=(...a)=>globalThis.fetch(...a),now=()=>Date.now(),sleep=ms=>new Promise(r=>setTimeout(r,ms)),
  language=globalThis.navigator?.language,timeout=15000}={}){
  const cache=new Map();let last=-Infinity,queue=Promise.resolve();
  async function request(query){
    const wait=last+MIN_INTERVAL_MS-now();
    if(wait>0)await sleep(wait);
    last=now();
    const url=new URL(NOMINATIM);
    for(const [key,value] of Object.entries({q:query,format:'jsonv2',limit:'1',addressdetails:'0'}))url.searchParams.set(key,value);
    if(language)url.searchParams.set('accept-language',language);
    let response;
    try{response=await fetcher(url.href,{headers:{Accept:'application/json'},signal:AbortSignal.timeout(timeout)});}
    catch{throw new GeocodeError('Address search is unavailable right now. Try latitude, longitude instead.');}
    if(response.status===429)throw new GeocodeError('Address search is busy. Wait a few seconds and try again.');
    if(!response.ok)throw new GeocodeError('Address search is unavailable right now. Try latitude, longitude instead.');
    const rows=await response.json();
    const best=Array.isArray(rows)?rows[0]:null;
    const lon=Number(best?.lon),lat=Number(best?.lat);
    if(!best||!Number.isFinite(lon)||!Number.isFinite(lat)||Math.abs(lat)>90||Math.abs(lon)>180)return null;
    return {name:String(best.display_name||query).slice(0,300),coordinates:[lon,lat],source:'nominatim'};
  }
  return query=>{
    const key=String(query).trim().replace(/\s+/g,' ').slice(0,MAX_QUERY);
    if(key.length<3)return Promise.resolve(null);
    if(!cache.has(key.toLowerCase())){
      // One request at a time, so the interval holds even when searches are submitted quickly.
      const result=queue.then(()=>request(key));
      queue=result.catch(()=>{});
      cache.set(key.toLowerCase(),result);
      result.catch(()=>cache.delete(key.toLowerCase()));   // retry failures on the next submit
    }
    return cache.get(key.toLowerCase());
  };
}
