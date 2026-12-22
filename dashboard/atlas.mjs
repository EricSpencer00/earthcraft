import {EARTH} from './layers.mjs?v=layers-4';
// Whole-Earth atlas addressing in the browser: WGS84 -> atlas page -> 512 m tile, the same answer as
// scripts/global_projection.py (address_for, page_generation_envelope, page_coordinates) and
// scripts/atlas_page.py (page_root, TILE_M). tests/atlas.mjs checks it against pyproj fixtures.
//
// Meridian arcs use the rectifying-latitude series and the page charts Krueger's transverse Mercator
// series to sixth order in n (Karney 2011), both on WGS84; they agree with PROJ to well under a
// millimetre across a page. Polar caps (bands 0 and last) use azimuthal equidistant charts in PROJ;
// atlas_page.py defers every page beyond 85 degrees, so they are reported as deferred here.
const A=6378137,F=1/298.257223563,N=F/(2-F),E2=F*(2-F),E=Math.sqrt(E2),RAD=Math.PI/180;
const PAGE_TARGET_SPAN_M=16384,TILE_SIZE_M=256,HALO_M=512,BOUNDARY_SEGMENTS=16;
export const TILE_M=512,ATLAS_ROOT=EARTH,WEB_MERCATOR_LIMIT=85;

// Rectifying radius and the series for meridian distance and its inverse.
const n2=N*N,n3=n2*N,n4=n3*N,n5=n4*N,n6=n5*N;
const AR=A/(1+N)*(1+n2/4+n4/64+n6/256);
const TO_MU=[0,-3*N/2+9*n3/16-3*n5/32,15*n2/16-15*n4/32+135*n6/2048,-35*n3/48+105*n5/256,315*n4/512-189*n6/512,-693*n5/1280,1001*n6/2048];
const KRUEGER=[0,N/2-2*n2/3+5*n3/16+41*n4/180-127*n5/288+7891*n6/37800,13*n2/48-3*n3/5+557*n4/1440+281*n5/630-1983433*n6/1935360,
  61*n3/240-103*n4/140+15061*n5/26880+167603*n6/181440,49561*n4/161280-179*n5/168+6601661*n6/7257600,
  34729*n5/80640-3418889*n6/1995840,212378941*n6/319334400];

function series(angle,coefficients){let sum=angle;for(let j=1;j<coefficients.length;j++)sum+=coefficients[j]*Math.sin(2*j*angle);return sum;}
const meridianArc=phi=>AR*series(phi,TO_MU);                 // equator to latitude phi (radians), metres
const QUARTER=meridianArc(Math.PI/2),MERIDIAN_LENGTH=2*QUARTER;
export const BAND_COUNT=Math.ceil(MERIDIAN_LENGTH/PAGE_TARGET_SPAN_M);
const BAND_HEIGHT=MERIDIAN_LENGTH/BAND_COUNT;

function latitudeAtMeridianDistance(distance){   // distance from the south pole, metres -> degrees
  const target=Math.min(MERIDIAN_LENGTH,Math.max(0,distance))-QUARTER;
  let phi=target/AR;
  for(let step=0;step<6;step++){   // Newton on the arc; dM/dphi = a(1-e^2)/(1-e^2 sin^2)^1.5
    const s=Math.sin(phi);phi-=(meridianArc(phi)-target)*Math.pow(1-E2*s*s,1.5)/(A*(1-E2));
  }
  return Math.max(-90,Math.min(90,phi/RAD));
}
export function bandLatitudes(band){
  if(!Number.isInteger(band)||band<0||band>=BAND_COUNT)throw RangeError('Atlas band outside range');
  return [band,band+.5,band+1].map(k=>latitudeAtMeridianDistance(k*BAND_HEIGHT));   // south, centre, north
}
export function columnsInBand(band){
  const phi=bandLatitudes(band)[1]*RAD,radius=A*Math.cos(phi)/Math.sqrt(1-E2*Math.sin(phi)**2);
  return Math.max(1,Math.ceil(2*Math.PI*Math.max(0,radius)/PAGE_TARGET_SPAN_M));
}
function canonicalLongitude(lon,lat){
  if(!Number.isFinite(lon)||!Number.isFinite(lat))throw RangeError('Finite WGS84 coordinates required');
  if(lat<-90||lat>90)throw RangeError('Latitude outside WGS84 range');
  if(Math.abs(lat)===90)return 0;
  return ((lon+180)%360+360)%360-180;
}
const pad=(value,width)=>String(value).padStart(width,'0');
export function pageId({band,column}){return `ec1/b${pad(band,4)}/c${pad(column,4)}`;}
// The dataset folder of a page (atlas_page.page_root).
export function pageRoot({band,column}){return `${ATLAS_ROOT}/b${pad(band,4)}/c${pad(column,4)}`;}

export function addressFor(lon,lat){
  lon=canonicalLongitude(lon,lat);
  const band=Math.min(BAND_COUNT-1,Math.floor((meridianArc(lat*RAD)+QUARTER)/BAND_HEIGHT));
  const columns=columnsInBand(band);
  return {band,column:Math.min(columns-1,Math.floor((lon+180)/360*columns))};
}
export function pageBounds({band,column}){
  const columns=columnsInBand(band);
  if(!Number.isInteger(column)||column<0||column>=columns)throw RangeError('Atlas column outside band range');
  const [south,center,north]=bandLatitudes(band),west=-180+360*column/columns,east=-180+360*(column+1)/columns;
  return {west,south,east,north,center_longitude:(west+east)/2,center_latitude:center};
}

// Transverse Mercator (PROJ +proj=tmerc, k_0 = 1, no false origin) about the page centre.
function conformal(phi,lambda){
  const sin=Math.sin(phi),t=Math.sinh(Math.atanh(sin)-E*Math.atanh(E*sin)),cl=Math.cos(lambda);
  return [Math.atan2(t,cl),Math.asinh(Math.sin(lambda)/Math.hypot(t,cl))];
}
function krueger(phi,lambda){
  const [xi0,eta0]=conformal(phi,lambda);let xi=xi0,eta=eta0;
  for(let j=1;j<=6;j++){xi+=KRUEGER[j]*Math.sin(2*j*xi0)*Math.cosh(2*j*eta0);eta+=KRUEGER[j]*Math.cos(2*j*xi0)*Math.sinh(2*j*eta0);}
  return [AR*eta,AR*xi];
}
export function pageProjection(address){
  const b=pageBounds(address),lat0=b.center_latitude*RAD,lon0=b.center_longitude*RAD,northing0=krueger(lat0,0)[1];
  return (lon,lat)=>{
    let lambda=(lon*RAD-lon0)%(2*Math.PI);
    if(lambda>Math.PI)lambda-=2*Math.PI;else if(lambda<-Math.PI)lambda+=2*Math.PI;
    const [x,y]=krueger(lat*RAD,lambda);return [x,y-northing0];
  };
}
export function pageEnvelope(address){
  const b=pageBounds(address),project=pageProjection(address),xs=[],ys=[];
  for(let i=0;i<=BOUNDARY_SEGMENTS;i++){
    const f=i/BOUNDARY_SEGMENTS,lon=b.west+(b.east-b.west)*f,lat=b.south+(b.north-b.south)*f;
    for(const [x,y] of [project(lon,b.south),project(lon,b.north),project(b.west,lat),project(b.east,lat)]){xs.push(x);ys.push(y);}
  }
  const floor=v=>Math.floor(v/TILE_SIZE_M)*TILE_SIZE_M,ceil=v=>Math.ceil(v/TILE_SIZE_M)*TILE_SIZE_M;
  return {west:floor(Math.min(...xs))-HALO_M,south:floor(Math.min(...ys))-HALO_M,east:ceil(Math.max(...xs))+HALO_M,north:ceil(Math.max(...ys))+HALO_M};
}

// Where a WGS84 point falls: its page, page-local block X/Z and the 512 m tile holding it.
// polar is true for pages the atlas defers (beyond 85 degrees: no terrain source there).
export function locate(lon,lat){
  lon=canonicalLongitude(lon,lat);
  return locateOn(addressFor(lon,lat),lon,lat);
}
function locateOn(page,lon,lat){
  const bounds=pageBounds(page);
  const polar=page.band===0||page.band===BAND_COUNT-1||Math.max(Math.abs(bounds.south),Math.abs(bounds.north))>WEB_MERCATOR_LIMIT;
  const result={page,id:pageId(page),root:pageRoot(page),bounds,polar};
  if(page.band===0||page.band===BAND_COUNT-1)return result;
  const envelope=pageEnvelope(page),[easting,northing]=pageProjection(page)(lon,lat);
  const x=easting-envelope.west,z=envelope.north-northing,tx=Math.floor(x/TILE_M),tz=Math.floor(z/TILE_M);
  return {...result,envelope,x,z,tile:{tx,tz,id:`${tx}_${tz}`}};
}

// Every page that builds ground at a point: its own page first, then neighbours whose 512 m halo reaches it.
// A tile near a page edge exists twice, so a published copy on either page is the same ground.
export function locateAll(lon,lat){
  const own=locate(lon,lat);
  if(own.polar||!own.tile)return [own];
  const step=2*HALO_M/111320,seen=new Set([own.id]),found=[own];
  for(const [dx,dy] of [[-1,0],[1,0],[0,-1],[0,1],[-1,-1],[-1,1],[1,-1],[1,1]]){
    const lat2=Math.max(-89,Math.min(89,lat+dy*step)),lon2=lon+dx*step/Math.max(.01,Math.cos(lat*RAD));
    const page=addressFor(canonicalLongitude(lon2,lat2),lat2),id=pageId(page);
    if(seen.has(id))continue;seen.add(id);
    const other=locateOn(page,canonicalLongitude(lon,lat),lat);
    if(other.polar||!other.tile)continue;
    const {envelope:e,x,z}=other;
    if(x>=0&&z>=0&&x<e.east-e.west&&z<e.north-e.south)found.push(other);
  }
  return found;
}

// Inverse of pageProjection: page metres to WGS84, by Newton steps from the page centre (sub-millimetre).
export function pageInverse(address){
  const forward=pageProjection(address),b=pageBounds(address),d=1e-5;
  return (x,y)=>{
    let lon=b.center_longitude,lat=b.center_latitude;
    for(let i=0;i<6;i++){
      const [fx,fy]=forward(lon,lat),[ax,ay]=forward(lon+d,lat),[bx,by]=forward(lon,lat+d);
      const j11=(ax-fx)/d,j21=(ay-fy)/d,j12=(bx-fx)/d,j22=(by-fy)/d,det=j11*j22-j12*j21,ex=x-fx,ey=y-fy;
      lon+=(j22*ex-j12*ey)/det;lat+=(-j21*ex+j11*ey)/det;
    }
    return [lon,lat];
  };
}
