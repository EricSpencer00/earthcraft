// Records for a hyper building, read in the visitor's browser from keyless open services that allow it
// (all answer with Access-Control-Allow-Origin). Each read has a timeout and a byte cap; a source that fails
// is reported and skipped. Never Google Street View or Google tiles (AGENTS.md).
const TIMEOUT_MS=15000;
const OVERPASS='https://overpass-api.de/api/interpreter';
const SOCRATA={cook:'https://datacatalog.cookcountyil.gov/resource/',nyc:'https://data.cityofnewyork.us/resource/'};
const COOK_BOX=[-88.27,41.46,-87.52,42.16],NYC_BOX=[-74.26,40.49,-73.7,40.92];
const PANORAMAX='https://api.panoramax.xyz/api/search';
export const LICENCES={osm:'© OpenStreetMap contributors, ODbL',cook:"Cook County Open Data terms of use; Cook County Assessor's Office",nyc:'NYC Open Data terms of use; NYC Department of City Planning (PLUTO)',wikidata:'Wikidata, CC0'};

function timed(signal,ms=TIMEOUT_MS){const t=AbortSignal.timeout(ms);return signal&&AbortSignal.any?AbortSignal.any([signal,t]):t;}
async function json(fetcher,url,{signal,body,limit=4*2**20}={}){
  const r=await fetcher(url,{signal:timed(signal),credentials:'omit',...(body?{method:'POST',body,headers:{'Content-Type':'application/x-www-form-urlencoded'}}:{})});
  if(!r.ok)throw Error(`${new URL(url).host} answered ${r.status}`);
  const text=await r.text();if(text.length>limit)throw Error(`${new URL(url).host} answered more than ${limit} bytes`);
  return JSON.parse(text);
}
// Degrees around a point that cover `metres` each way.
export function bbox(lon,lat,metres){const dLat=metres/111320,dLon=metres/(111320*Math.max(.01,Math.cos(lat*Math.PI/180)));return [lon-dLon,lat-dLat,lon+dLon,lat+dLat];}
const inBox=([w,s,e,n],lon,lat)=>lon>=w&&lon<=e&&lat>=s&&lat<=n;

// Buildings, building parts, entrances and shops within `metres` of a point: one Overpass request.
export function overpassQuery([w,s,e,n]){
  const b=[s,w,n,e].map(v=>v.toFixed(7)).join(',');
  return `[out:json][timeout:15];(way["building"](${b});relation["building"]["type"="multipolygon"](${b});way["building:part"](${b}););out tags geom;(node["entrance"](${b});node["shop"](${b});node["amenity"](${b}););out;`;
}
export function readOsm(lon,lat,{fetch:fetcher=globalThis.fetch,signal,metres=80}={}){
  return json(fetcher,OVERPASS,{signal,body:'data='+encodeURIComponent(overpassQuery(bbox(lon,lat,metres)))});
}

// Assessor records for parcels inside a footprint. inside(lon, lat) says whether a parcel point lies in the
// building. Cook County: residential characteristics (one card) by parcel point; New York City: PLUTO lots.
export async function readAssessor(lon,lat,inside,{fetch:fetcher=globalThis.fetch,signal,metres=60}={}){
  const [w,s,e,n]=bbox(lon,lat,metres),between=(f,a,b)=>`${f} between ${a.toFixed(7)} and ${b.toFixed(7)}`;
  if(inBox(COOK_BOX,lon,lat)){
    const q=new URLSearchParams({$select:'pin,lat,lon,year',$where:`${between('lat',s,n)} AND ${between('lon',w,e)}`,$order:'year DESC',$limit:'500'});
    const parcels=await json(fetcher,`${SOCRATA.cook}pabr-t5kh.json?${q}`,{signal});
    const latest=parcels.length?parcels[0].year:null,pins=[...new Set(parcels.filter(p=>p.year===latest&&inside(Number(p.lon),Number(p.lat))).map(p=>p.pin))].slice(0,20);
    if(!pins.length)return null;
    const c=new URLSearchParams({$where:`pin in (${pins.map(p=>`'${p.replace(/\D/g,'')}'`).join(',')})`,$order:'year DESC, card ASC',$limit:'20'});
    const rows=await json(fetcher,`${SOCRATA.cook}x54s-btds.json?${c}`,{signal});
    return rows.length?{source:'cook',row:rows[0],pins,url:`https://datacatalog.cookcountyil.gov/d/x54s-btds`}:null;
  }
  if(inBox(NYC_BOX,lon,lat)){
    const q=new URLSearchParams({$select:'bbl,numfloors,yearbuilt,bldgclass,latitude,longitude',$where:`${between('latitude',s,n)} AND ${between('longitude',w,e)}`,$limit:'200'});
    const rows=(await json(fetcher,`${SOCRATA.nyc}64uk-42ks.json?${q}`,{signal})).filter(r=>inside(Number(r.longitude),Number(r.latitude)));
    return rows.length?{source:'nyc',row:rows[0],url:'https://data.cityofnewyork.us/d/64uk-42ks'}:null;
  }
  return null;
}

export async function readWikidata(qid,{fetch:fetcher=globalThis.fetch,signal}={}){
  if(!/^Q\d{1,12}$/.test(qid||''))return null;
  const data=await json(fetcher,`https://www.wikidata.org/w/api.php?action=wbgetentities&ids=${qid}&props=claims&format=json&origin=*`,{signal});
  return data?.entities?.[qid]||null;
}

// 360° street photos near a point, nearest first, decoded to pixels. Only photos that state a heading and
// a 360° field of view are used: the geometry of any other photo is not guessed.
export async function readPhotos(lon,lat,{fetch:fetcher=globalThis.fetch,signal,metres=45,max=4,maxBytes=4*2**20}={}){
  const [w,s,e,n]=bbox(lon,lat,metres);
  const found=await json(fetcher,`${PANORAMAX}?bbox=${[w,s,e,n].map(v=>v.toFixed(6)).join(',')}&limit=60`,{signal});
  const metresTo=f=>{const [x,y]=f.geometry.coordinates;return Math.hypot((x-lon)*111320*Math.cos(lat*Math.PI/180),(y-lat)*111320);};
  const usable=(found.features||[]).filter(f=>f.geometry?.type==='Point'&&Number.isFinite(f.properties?.['view:azimuth'])&&(f.properties['pers:interior_orientation']?.field_of_view||0)>=359&&f.assets?.sd?.href)
    .sort((a,b)=>metresTo(a)-metresTo(b)).slice(0,max);
  const out=[];
  for(const f of usable){
    try{
      const r=await fetcher(f.assets.sd.href,{signal:timed(signal),credentials:'omit',mode:'cors'});if(!r.ok)continue;
      const blob=await r.blob();if(blob.size>maxBytes)continue;
      const bitmap=await createImageBitmap(blob),width=Math.min(2048,bitmap.width),height=Math.round(bitmap.height*width/bitmap.width);
      const canvas=new OffscreenCanvas(width,height),ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(bitmap,0,0,width,height);bitmap.close?.();
      const p=f.properties,author=(f.providers||[]).find(x=>x.roles?.includes('producer'))?.name||p.exif?.['Exif.Image.Artist']||'Panoramax contributor';
      out.push({id:f.id,lon:f.geometry.coordinates[0],lat:f.geometry.coordinates[1],heading:p['view:azimuth'],width,height,data:ctx.getImageData(0,0,width,height).data,
        author,licence:p.license||'CC BY-SA 4.0',link:`https://api.panoramax.xyz/#focus=pic&pic=${f.id}`,taken:p.datetime||null});
    }catch(error){if(signal?.aborted)throw error;}
  }
  return out;
}
