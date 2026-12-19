// End to end: the map's 3D preview draws real published blocks for every kind of place the map shows.
// Reads the live dataset, so it runs against an assembled site with progress data (the Pages deploy job).
//   node tests/preview_e2e.mjs <site-root>
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';
import {chromium} from '@playwright/test';
import {createRangeServer,CSP} from './range_server.mjs';

const root=fileURLToPath(new URL('../',import.meta.url));
const site=resolve(process.argv[2]||resolve(root,'site'));
// Each place is searched as "lat, lon"; the preview draws the whole square the map outlines: a 256 m cell or a 512 m tile.
const PLACES=[
  {name:'Chicago cell (256 m, tiles/v2)',query:'41.8789, -87.6359',size:256},
  {name:'whole-Earth tile near sea level',query:'-34.79501, -58.46424',size:512},
  {name:'whole-Earth tile 6 m from its west edge',query:'-34.79496, -58.46697',size:512},
  {name:'high-ground tile (sea level at Y -2048)',query:'-1.44692, 36.79249',size:512,below:-64},
];

// The dataset and basemap are read from the network here, as on the live site.
const server=createRangeServer({mounts:[{prefix:'/',dir:site}],headers:{'Content-Security-Policy':CSP.replace("connect-src 'self'","connect-src 'self' https:").replace("img-src 'self'","img-src 'self' https:")}});
await new Promise(done=>server.listen(0,'127.0.0.1',done));
const origin=`http://127.0.0.1:${server.address().port}`;
await mkdir(resolve(root,'test-results'),{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||undefined,args:['--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const problems=[];
try{
  const page=await browser.newPage({viewport:{width:1400,height:900}});
  page.on('pageerror',error=>problems.push(error.message));
  await page.goto(origin+'/');
  await page.waitForFunction(()=>document.body.dataset.camera==='idle',null,{timeout:60000});
  for(const [i,place] of PLACES.entries()){
    await page.evaluate(()=>{window.__earthcraftPreview=null;});
    await page.fill('#location-query',place.query);await page.press('#location-query','Enter');
    await page.waitForFunction(()=>window.__earthcraftPreview&&window.__earthcraftPreview.status!=='loading',null,{timeout:90000});
    const result=await page.evaluate(()=>window.__earthcraftPreview);
    assert.equal(result.status,'done',`${place.name}: ${JSON.stringify(result)}`);
    assert.ok(result.faces>500,`${place.name}: blocks drawn (${result.faces} faces)`);
    if(place.size){const [x,z,size]=result.area||[];assert.equal(size,place.size,`${place.name}: the whole square (${JSON.stringify(result.area)})`);assert.ok(x%size===0&&z%size===0,`${place.name}: aligned to the grid`);}
    if(place.below!==undefined)assert.ok(result.floorY<place.below,`${place.name}: floor follows the ground (${result.floorY})`);
    assert.equal(await page.locator('#cell-view').getAttribute('data-state'),'done');
    const canvas=page.locator('#cell-canvas'),png=await canvas.screenshot({path:resolve(root,`test-results/preview-${i}.png`)});
    const look=await page.evaluate(async base64=>{
      const image=new Image();image.src='data:image/png;base64,'+base64;await image.decode();
      const c=document.createElement('canvas');c.width=image.width;c.height=image.height;const ctx=c.getContext('2d');ctx.drawImage(image,0,0);
      const data=ctx.getImageData(0,0,c.width,c.height).data;let sky=0,total=0;
      for(let j=0;j<data.length;j+=4*7){total++;if(Math.abs(data[j]-201)<4&&Math.abs(data[j+1]-217)<4&&Math.abs(data[j+2]-227)<4)sky++;}
      return sky/total;
    },png.toString('base64'));
    assert.ok(look<.9,`${place.name}: preview is not an empty sky (${(look*100).toFixed(0)}% sky)`);
  }
  assert.deepEqual(problems,[]);
  console.log(`Map 3D previews drew real blocks for ${PLACES.length} places: Chicago cell, whole-Earth tiles at sea level, at a tile edge and on high ground.`);
}finally{await browser.close();server.close();}
