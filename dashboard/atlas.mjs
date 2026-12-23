import {EARTH} from './layers.mjs?v=layers-5';
// The one Earth grid in the browser: WGS84 -> block, tile and page, the same answer as
// scripts/global_projection.py, which explains the grid. tests/atlas.mjs checks this file against pyproj.
//
// Transverse Mercator is Krueger's series to sixth order in n (Karney 2011); the conic is Lambert's, both on WGS84.
export const TILE_M=512,PAGE_TILES=32,PAGE_M=TILE_M*PAGE_TILES,ATLAS_ROOT=EARTH,LATITUDE_LIMIT=85;
export const LOBES={
 'north-america':{proj:'lcc',lat_1:30,lat_2:50,lat_0:40,lon_0:-97,origin:[-1000,-600],pages:[-1460,-1058,-585,-334]},
 'south-america':{proj:'tmerc',lat_0:-20,lon_0:-60,origin:[-1000,200],pages:[-1490,-28,-718,562]},
 'africa':{proj:'tmerc',lat_0:0,lon_0:19,origin:[0,300],pages:[-432,-53,455,823]},
 'eurasia':{proj:'lcc',lat_1:20,lat_2:50,lat_0:40,lon_0:70,origin:[100,-600],pages:[-363,-1101,563,-213]},
 'oceania':{proj:'lcc',lat_1:-5,lat_2:-35,lat_0:-20,lon_0:140,origin:[1000,300],pages:[542,-68,1686,725]},
 'antarctica':{proj:'tmerc',lat_0:-90,lon_0:90,origin:[0,1200],pages:[-216,994,216,1407]},
};
// Lines the lobes meet on, all in water, and each lobe's outline made of them ('-' walks a cut backwards).
export const CUTS={
 'america-europe':[[-10,90],[-5,83],[-4,78],[-15,72],[-27.5,66.8],[-33,63],[-36,52],[-36,36]],
 'america-africa':[[-36,36],[-36,12]],
 'south-atlantic':[[-36,12],[-28,6],[-22,0],[-22,-60]],
 'europe-africa':[[-36,36],[-14,35],[-7,35.95],[-5.6,35.95],[-5,36.02],[-4,35.9],[-2,36.2],[1,37.6],[5,38],[9,37.9],[10.6,37.8],[11.5,37.1],[11.85,36.2],[11.9,34.8],[15,34],[22,33.9],[27,33.4],[31,32.6],[32.36,31.9],[32.3263,31.2757],[32.3043,31.22],[32.3177,30.8114],[32.3437,30.7128],[32.344,30.705],[32.3243,30.62],[32.3048,30.5809],[32.3039,30.5656],[32.3088,30.5496],[32.339,30.5061],[32.35,30.4522],[32.3578,30.4352],[32.3729,30.3606],[32.4428,30.2827],[32.5292,30.2532],[32.5654,30.201],[32.5685,30.1865],[32.5731,30.0537],[32.5868,29.9728],[32.5805,29.9506],[32.5607,29.9303],[32.6,29.7],[32.85,29.1],[33.25,28.5],[33.75,27.95],[34.1,27.4],[35.5,25.3],[37.3,22.5],[38.6,20],[39.7,18],[41.1,16],[42,14.6],[42.75,13.9],[43.05,13.2],[43.3,12.68],[43.4,12.55],[44.5,12],[48,12.6],[51.5,13.3],[56,13.3],[60,8],[67,2],[67,-13]],
 'africa-oceania':[[67,-13],[80,-20],[85,-60]],
 'asia-oceania':[[67,-13],[85,-10],[92.5,3],[94.6,6.4],[97,6],[99.2,4.4],[100.6,3.2],[101.6,2.35],[102.6,1.75],[103.3,1.2],[103.55,1.13],[103.75,1.175],[103.9,1.215],[104.05,1.265],[104.35,1.29],[104.6,1.5],[105,2.6],[105.2,4.3],[107.2,6.6],[109.2,8],[110.6,11],[112.6,14.2],[117,18.6],[120.6,21.3],[121.6,21.55],[123,22.3],[135,22.4],[150,22.4],[166,31]],
 'asia-america':[[166,31],[168,45],[169.5,54],[178,60.5],[186.2,63.4],[187.9,63.9],[188.8,64.6],[191.02,65.765],[191.1,66.3],[191,72],[191,90]],
 'america-oceania':[[-194,31],[-184,31],[-184,26],[-168,20],[-150,12],[-118,4]],
 'north-south-america':[[-118,4],[-96,3],[-84,4.8],[-80.5,6.3],[-79.6,7],[-79.36,8.3],[-79.42,8.65],[-79.5,8.8],[-79.5647,8.9429],[-79.5854,8.9903],[-79.6125,9.0118],[-79.6427,9.0379],[-79.6574,9.0568],[-79.6692,9.0662],[-79.6867,9.1001],[-79.6948,9.1098],[-79.7078,9.1153],[-79.7425,9.1207],[-79.7535,9.1203],[-79.7723,9.1122],[-79.8035,9.1214],[-79.8157,9.1602],[-79.8214,9.1671],[-79.8444,9.1831],[-79.8619,9.1793],[-79.8754,9.1831],[-79.9223,9.2092],[-79.9261,9.2202],[-79.9243,9.2638],[-79.9192,9.3073],[-79.924,9.3498],[-79.918,9.4004],[-79.95,9.6],[-78.5,11.3],[-75,13],[-70,13.1],[-65,12.5],[-63.2,11.95],[-61.1,11.75],[-59.5,12.1],[-50,12],[-36,12]],
 'oceania-south-america':[[-118,4],[-118,-60]],
};
export const OUTLINES={
 'north-america':["america-europe","america-africa","-north-south-america","-america-oceania",["asia-america",-360]],
 'south-america':["north-south-america","south-atlantic",[-118,-60],"-oceania-south-america"],
 'africa':["europe-africa","africa-oceania",[-22,-60],"-south-atlantic","-america-africa"],
 'eurasia':["europe-africa","asia-oceania","asia-america","america-europe"],
 'oceania':["africa-oceania",[242,-60],["-oceania-south-america",360],["-america-oceania",360],"-asia-oceania"],
 'antarctica':[[-180,-60],[180,-60],[180,-90],[-180,-90]],
};

const A=6378137,F=1/298.257223563,N=F/(2-F),E=Math.sqrt(F*(2-F)),RAD=Math.PI/180;
const n2=N*N,n3=n2*N,n4=n3*N,n5=n4*N,n6=n5*N,AR=A/(1+N)*(1+n2/4+n4/64+n6/256);
const KRUEGER=[0,N/2-2*n2/3+5*n3/16+41*n4/180-127*n5/288+7891*n6/37800,13*n2/48-3*n3/5+557*n4/1440+281*n5/630-1983433*n6/1935360,
  61*n3/240-103*n4/140+15061*n5/26880+167603*n6/181440,49561*n4/161280-179*n5/168+6601661*n6/7257600,
  34729*n5/80640-3418889*n6/1995840,212378941*n6/319334400];
const wrap=lambda=>lambda-2*Math.PI*Math.round(lambda/(2*Math.PI));
const isometric=phi=>Math.atanh(Math.sin(phi))-E*Math.atanh(E*Math.sin(phi));
function latitude(psi){   // inverse of isometric
  let phi=Math.atan(Math.sinh(psi));
  for(let i=0;i<8;i++)phi=Math.asin(Math.tanh(psi+E*Math.atanh(E*Math.sin(phi))));
  return phi;
}
function transverse({lat_0,lon_0}){
  const forward=(phi,lambda)=>{
    const t=Math.sinh(isometric(phi)),xi0=Math.atan2(t,Math.cos(lambda)),eta0=Math.asinh(Math.sin(lambda)/Math.hypot(t,Math.cos(lambda)));
    let xi=xi0,eta=eta0;
    for(let j=1;j<=6;j++){xi+=KRUEGER[j]*Math.sin(2*j*xi0)*Math.cosh(2*j*eta0);eta+=KRUEGER[j]*Math.cos(2*j*xi0)*Math.sinh(2*j*eta0);}
    return [AR*eta,AR*xi];
  };
  const origin=Math.abs(lat_0)===90?Math.sign(lat_0)*AR*Math.PI/2:forward(lat_0*RAD,0)[1];
  return {
    forward(lon,lat){
      const [x,y]=forward(lat*RAD,wrap((lon-lon_0)*RAD));
      // Over the pole from an origin at the south pole, northings run on from -90 degrees.
      return [x,(lat_0===-90&&y>AR*Math.PI/2?y-2*AR*Math.PI:y)-origin];
    },
    inverse(x,y){
      const xi=(y+origin)/AR,eta=x/AR;let xi0=xi,eta0=eta;
      for(let i=0;i<12;i++){
        let dx=0,de=0;
        for(let j=1;j<=6;j++){dx+=KRUEGER[j]*Math.sin(2*j*xi0)*Math.cosh(2*j*eta0);de+=KRUEGER[j]*Math.cos(2*j*xi0)*Math.sinh(2*j*eta0);}
        xi0=xi-dx;eta0=eta-de;
      }
      const t=Math.sin(xi0)/Math.hypot(Math.sinh(eta0),Math.cos(xi0));
      return [lon_0+Math.atan2(Math.sinh(eta0),Math.cos(xi0))/RAD,latitude(Math.asinh(t))/RAD];
    },
  };
}
function conic({lat_0,lon_0,lat_1,lat_2}){
  const m=lat=>Math.cos(lat*RAD)/Math.sqrt(1-(E*Math.sin(lat*RAD))**2),psi=lat=>isometric(lat*RAD);
  const n=(Math.log(m(lat_1))-Math.log(m(lat_2)))/(psi(lat_2)-psi(lat_1)),scale=A*m(lat_1)/n*Math.exp(n*psi(lat_1));
  const radius=value=>scale*Math.exp(-n*value),origin=radius(psi(lat_0));
  return {
    forward(lon,lat){const r=radius(psi(lat)),angle=n*wrap((lon-lon_0)*RAD);return [r*Math.sin(angle),origin-r*Math.cos(angle)];},
    inverse(x,y){
      const s=Math.sign(n),r=s*Math.hypot(x,origin-y);
      return [lon_0+Math.atan2(s*x,s*(origin-y))/n/RAD,latitude(-Math.log(r/scale)/n)/RAD];
    },
  };
}
const charts={},rings={};
for(const [name,lobe] of Object.entries(LOBES)){
  charts[name]=(lobe.proj==='lcc'?conic:transverse)(lobe);
  rings[name]=OUTLINES[name].flatMap(part=>{
    if(Array.isArray(part)&&typeof part[0]==='number')return [part];
    const [key,shift]=Array.isArray(part)?part:[part,0],line=key[0]==='-'?[...CUTS[key.slice(1)]].reverse():CUTS[key];
    return line.map(([lon,lat])=>[lon+shift,lat]);
  });
}
function inside(ring,lon,lat){
  let odd=false;
  for(let i=0,j=ring.length-1;i<ring.length;j=i++){
    const [x1,y1]=ring[i],[x2,y2]=ring[j];
    if(y1>lat!==y2>lat&&lon<(x2-x1)*(lat-y1)/(y2-y1)+x1)odd=!odd;
  }
  return odd;
}
const canonical=lon=>((lon+180)%360+360)%360-180;
const inLobe=(name,lon,lat)=>[0,360,-360].some(shift=>inside(rings[name],lon+shift,lat));
export function lobeOf(lon,lat){
  if(!Number.isFinite(lon)||!Number.isFinite(lat))throw RangeError('Finite WGS84 coordinates required');
  if(lat<-90||lat>90)throw RangeError('Latitude outside WGS84 range');
  // Exactly on a cut or a pole, a nudge decides.
  lon=canonical(lon);lat=Math.max(-90+1e-9,Math.min(90-1e-9,lat));
  const names=Object.keys(LOBES);
  return names.find(name=>inLobe(name,lon,lat))||names.find(name=>inLobe(name,lon+1e-9,lat+1e-9));
}
export function blockAt(lon,lat){
  const name=lobeOf(lon,lat),[px,pz]=LOBES[name].origin,[x,y]=charts[name].forward(canonical(lon),lat);
  return [px*PAGE_M+x,pz*PAGE_M-y];
}
export function lobeAt(x,z){
  return Object.keys(LOBES).find(name=>{const [w,n,e,s]=LOBES[name].pages;return x>=w*PAGE_M&&x<e*PAGE_M&&z>=n*PAGE_M&&z<s*PAGE_M;})||null;
}
// Block -> [longitude, latitude]; null between lobes. name: the lobe, when the point is on its rectangle's far edge.
export function placeAt(x,z,name=lobeAt(x,z)){
  if(!name)return null;
  const [px,pz]=LOBES[name].origin,[lon,lat]=charts[name].inverse(x-px*PAGE_M,pz*PAGE_M-z);
  return [canonical(lon),lat];
}

export const pageId=({x,z})=>`ec2/x${x}/z${z}`;
export const pageRoot=({x,z})=>`${ATLAS_ROOT}/x${x}/z${z}`;   // atlas_page.page_root
export function parsePage(id){
  const match=/^ec2\/x(-?\d{1,4})\/z(-?\d{1,4})$/.exec(String(id));
  const page=match&&{x:Number(match[1]),z:Number(match[2])};
  return page&&pageId(page)===id&&lobeAt(page.x*PAGE_M,page.z*PAGE_M)?page:null;
}
// The ground outline of a square of blocks, as a closed longitude/latitude ring that does not jump at 180 degrees.
export function squareRing(x,z,size){
  const name=lobeAt(x,z),ring=[[0,0],[1,0],[1,1],[0,1],[0,0]].map(([i,j])=>placeAt(x+i*size,z+j*size,name));
  return ring.map(([lon,lat])=>[ring[0][0]+canonical(lon-ring[0][0]),lat]);
}
export const pageRing=({x,z})=>squareRing(x*PAGE_M,z*PAGE_M,PAGE_M);
export const tileRing=({tx,tz})=>squareRing(tx*TILE_M,tz*TILE_M,TILE_M);
export function pageBounds(page){
  const ring=pageRing(page),lons=ring.map(p=>p[0]),lats=ring.map(p=>p[1]);
  return {west:Math.min(...lons),south:Math.min(...lats),east:Math.max(...lons),north:Math.max(...lats)};
}

// Where a WGS84 point falls: its block, 512 m tile and page. polar: past the terrain source, not built.
export function locate(lon,lat){
  const [x,z]=blockAt(lon,lat),tx=Math.floor(x/TILE_M),tz=Math.floor(z/TILE_M),page={x:Math.floor(x/PAGE_M),z:Math.floor(z/PAGE_M)};
  return {page,id:pageId(page),root:pageRoot(page),polar:Math.abs(lat)>LATITUDE_LIMIT,x,z,tile:{tx,tz,id:`${tx}_${tz}`}};
}
