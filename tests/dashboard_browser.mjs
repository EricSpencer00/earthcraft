// Isolated checks use the committed progress record and a public geographic basemap.
// No private world files or local build records are read or uploaded.
import assert from 'node:assert/strict';
import {readFile, mkdir} from 'node:fs/promises';
import {createServer} from 'node:http';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';
import {resolve, extname, sep} from 'node:path';
import {chromium, expect} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';

const root=fileURLToPath(new URL('../',import.meta.url));
const siteRoot=process.argv[2]?resolve(process.argv[2]):null;
const assets=siteRoot||resolve(root,'dashboard');
const snapshot=JSON.parse(await readFile(resolve(siteRoot||root,'progress/earth.json'),'utf8'));
// Detail levels: a small sampled fixture keyed by 512 m region (two 256 m map cells per side).
const detailTiles={};
for(const cell of snapshot.generated_world?.cells||[]){
  const [x,z]=String(cell.tile_id).split('_').map(Number);
  if((x+z)%3===0)detailTiles[`r.${Math.floor(x/2)}.${Math.floor(z/2)}`]='low';
}
const detailFixture={schema:'earthcraft.detail-levels.v1',sampled:0.1,counts:{none:0,low:Object.keys(detailTiles).length,high:0,hand:0},
  estimated_totals:{none:{estimate:40},low:{estimate:10043},high:{estimate:0},hand:{estimate:0}},tiles:detailTiles};
// The compact map data the Pages workflow writes (scripts/site_cache.py), built here when testing dashboard/.
let worldJson=siteRoot?null:resolve(tmpdir(),'earthcraft-site-cache-'+process.pid);
if(worldJson){execFileSync(process.env.PYTHON||'python3',[resolve(root,'scripts/site_cache.py'),'--offline','--snapshot',resolve(root,'progress/earth.json'),'--out',worldJson]);worldJson=await readFile(resolve(worldJson,'world.json'));}
const mime={'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml','.woff2':'font/woff2','.json':'application/json'};
const server=createServer(async(req,res)=>{
  const pathname=new URL(req.url,'http://localhost').pathname;
  try{
    let body,filename;
    if(pathname==='/progress/earth.json'){
      body=JSON.stringify(snapshot);filename='earth.json';
    }else if(pathname==='/progress/world.json'&&worldJson){
      body=worldJson;filename='world.json';
    }else if(pathname==='/progress/shards.json'&&!siteRoot){  // the published shard list: isolated, the base dataset only
      body='["EricSpencer00/earthcraft"]';filename='shards.json';
    }else if(pathname==='/progress/status.json'){  // isolated: no live pipeline status
      body='{}';filename='status.json';
    }else if(pathname==='/progress/detail.json'){  // the daily copy of the dataset's detail levels
      body=JSON.stringify(detailFixture);filename='detail.json';
    }else{
      filename=resolve(assets,pathname==='/'?'index.html':pathname.slice(1));
      if(!filename.startsWith(assets+sep))throw Error('Outside dashboard');
      body=await readFile(filename);
    }
    res.writeHead(200,{'Content-Type':mime[extname(filename)]||'application/octet-stream',
      'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://ericspencer.us https://tiles.openfreemap.org https://huggingface.co https://nominatim.openstreetmap.org; img-src 'self' data: blob: https://tiles.openfreemap.org; worker-src 'self' blob:; frame-ancestors 'none'"});
    res.end(body);
  }catch{res.writeHead(404);res.end('Not found');}
});
await new Promise(done=>server.listen(0,'127.0.0.1',done));
const url=`http://127.0.0.1:${server.address().port}/?view=published`;
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||undefined,args:['--enable-unsafe-swiftshader']});
await mkdir(resolve(root,'test-results'),{recursive:true});
const problems=[];
const context=await browser.newContext({viewport:{width:1440,height:1000},hasTouch:true});
// Region files are not fetched in isolated checks: every HF region answers with an empty header (no chunks stored).
await context.route('https://huggingface.co/**',route=>route.fulfill({status:206,body:Buffer.alloc(8192),headers:{'Access-Control-Allow-Origin':'*','Content-Range':'bytes 0-8191/8192','Content-Type':'application/octet-stream'}}));
// Packed tiles (.mcp, e.g. the Elmhurst recovery tiles) answer with an empty packed header: no chunks stored.
const emptyPacked=Buffer.alloc(16400);emptyPacked.write('ECRPACK1',0,'ascii');
await context.route('https://huggingface.co/**/*.mcp',route=>route.fulfill({status:206,body:emptyPacked,headers:{'Access-Control-Allow-Origin':'*','Content-Range':'bytes 0-16399/16400','Content-Type':'application/octet-stream'}}));
await context.route('https://huggingface.co/**/world/index/detail-levels.json',route=>route.fulfill({status:200,body:JSON.stringify(detailFixture),headers:{'Access-Control-Allow-Origin':'*','Content-Type':'application/json'}}));
const page=await context.newPage();
page.on('pageerror',error=>problems.push(error.message));
page.on('console',message=>{if(message.type()==='error')problems.push(message.text());});

async function ready(view='published',target=page){
  await target.goto(view==='world'?url.replace('?view=published',''):url);
  await expect(target.locator('body')).toHaveAttribute('data-feed','public');
  await expect(target.locator('#mapwrap')).toHaveAttribute('aria-busy','false');
  await expect(target.locator('#details-panel')).toBeHidden();
  await target.evaluate(()=>document.fonts.ready);
  await expect(target.locator('body')).toHaveAttribute('data-map','geographic');
  await expect(target.locator('body')).toHaveAttribute('data-basemap','ready',{timeout:45000});
}
async function capture(name,target=page){
  await target.evaluate(()=>document.activeElement?.blur());  // no focus ring in the capture
  await target.screenshot({path:resolve(root,`test-results/${name}.png`),fullPage:true});
}
async function mapPixels(clip,target=page,png=null){
  png??=await target.screenshot({fullPage:true});
  return target.evaluate(async({base64,clip})=>{
    const image=new Image();image.src='data:image/png;base64,'+base64;await image.decode();
    const canvas=document.createElement('canvas');canvas.width=clip.width;canvas.height=clip.height;
    const ctx=canvas.getContext('2d');ctx.drawImage(image,clip.x,clip.y,clip.width,clip.height,0,0,clip.width,clip.height);
    const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data,samples=[];
    for(let y=0;y<canvas.height;y+=4)for(let x=0;x<canvas.width;x+=4){
      const i=(y*canvas.width+x)*4;samples.push(pixels[i],pixels[i+1],pixels[i+2]);
    }
    return samples;
  },{base64:png.toString('base64'),clip});
}

try{
  // The current save is independent of the older generation journal.
  if(snapshot.generated_world){
    for(const [name,width,height] of [['world-desktop',1440,1000],['world-phone',390,844]]){
      await page.setViewportSize({width,height});
      await ready('world');
      await expect(page.locator('#map-title')).toHaveText('What’s built');
      await expect(page.locator('#grid-size')).toHaveText(snapshot.generated_world.unique_cells.toLocaleString()+' cells');
      await page.locator('#places-menu').evaluate(el=>el.open=true);
      await page.locator('#place-elmhurst').click();
      await expect(page.locator('#selection-title')).toHaveText('Elmhurst');
      await expect(page.locator('#selection-details')).toContainText('-103, -2');
      await expect(page.locator('#selection-details')).not.toContainText('Street-photo');
      await expect(page.locator('#cell-blocks')).toHaveText('Open in 3D');
      await expect(page.locator('#cell-view')).toHaveAttribute('data-state','empty',{timeout:20000});
      await expect(page.locator('#cell-view-status')).toHaveText('Not built yet.');
      await expect(page.locator('#selection-details')).toContainText('-26,368 / -512');
      // Elmhurst may read the saved world or, once republished, its tiles/v2 package (2026-11-11 recovery).
      await expect(page.locator('#cell-blocks')).toHaveAttribute('href',/^\.\/blocks\.html\?area=-26368,-512,256(&base=https%3A%2F%2Fhuggingface\.co%2Fdatasets%2FEricSpencer00%2Fearthcraft%2Fresolve%2F[0-9a-f]{40}%2Ftiles%2Fv2%2F-52_-1%2Fregion%2F&layout=flat-auto)?$/);
      await expect(page.locator('body')).toHaveAttribute('data-camera','idle',{timeout:15000});
      const accessibility=await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze();
      assert.deepEqual(accessibility.violations,[],`${name}: accessibility violations`);
      await capture(name+'-elmhurst');
      await page.getByRole('button',{name:'Close details'}).click();
      await page.getByRole('button',{name:'Fit the map'}).click();
      await capture(name);
    }
    console.log('Complete saved footprint, Elmhurst coordinates, and 3D link passed');
  }
  for(const [name,width,height] of [['desktop',1440,1000],['tablet',768,1024],['phone',390,844],['small-phone',320,720]]){
    await page.setViewportSize({width,height});
    await ready();
    const layout=await page.evaluate(()=>({
      width:innerWidth,scroll:document.documentElement.scrollWidth,
      headingOverflow:(h=>h.clientWidth>1&&h.scrollWidth>h.clientWidth)(document.querySelector('h1')),  // a visually hidden title clips by design
      fonts:[...document.fonts].map(font=>({family:font.family,status:font.status})),
      buttons:[...document.querySelectorAll('.map-controls button,#refresh,.place-switch button,.layer-switch button,.tour button,#menu-toggle,#browse-open,#places-menu summary,.location-search button')].filter(button=>button.getClientRects().length>0).map(button=>button.getBoundingClientRect().height),
      canvasWidth:document.querySelector('#map').width,
      canvasHeight:document.querySelector('#map').height,
      attributionVisible:!document.querySelector('#map-attribution').hidden
    }));
    assert(layout.scroll<=layout.width,`${name}: horizontal overflow`);
    assert(!layout.headingOverflow,`${name}: heading overflow`);
    assert(layout.fonts.filter(font=>font.status==='loaded').length===2,`${name}: font files did not load`);
    assert(layout.buttons.every(height=>height>=44),`${name}: small touch targets`);
    assert(layout.canvasWidth>0&&layout.canvasHeight>0,`${name}: empty canvas size`);
    assert(layout.attributionVisible,`${name}: missing basemap credits`);
    // One nav; under 600 px it sits behind the Menu button.
    const menu=width<=600;
    if(menu){await expect(page.locator('.viewer-link')).toBeHidden();await page.locator('#menu-toggle').click();}
    await expect(page.locator('.viewer-link')).toBeVisible();
    await expect(page.locator('.viewer-link')).toHaveAttribute('href','./blocks.html');
    await expect(page.locator('.map-link')).toBeVisible();
    await expect(page.locator('.contribute-link')).toBeVisible();
    await expect(page.locator('#about-open')).toBeVisible();
    await expect(page.locator('.source-link')).toBeVisible();
    if(menu){await page.keyboard.press('Escape');await expect(page.locator('.viewer-link')).toBeHidden();}
    await expect(page.locator('#progress-card')).toBeVisible();
    const coveredControls=await page.evaluate(()=>[...document.querySelectorAll('.site-header a,.site-header button,.place-switch button,.layer-switch button,.tour button,.location-search button,.map-controls button')].filter(element=>{
      const rect=element.getBoundingClientRect();
      if(!rect.width||!rect.height)return false;
      const target=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);
      return !target||!element.contains(target);
    }).map(element=>element.id||element.textContent.trim()));
    assert.deepEqual(coveredControls,[],`${name}: controls covered by another element`);
    const accessibility=await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze();
    assert.deepEqual(accessibility.violations,[],`${name}: accessibility violations`);
    await capture(name);
    if(name==='phone'){
      await page.locator('#places-menu').evaluate(el=>el.open=true);
      await page.locator('#place-chicago').tap();
      await expect(page.locator('#selection-title')).toHaveText('Chicago');
      await expect(page.locator('#selection-coords')).toBeVisible();
      await expect(page.locator('body')).toHaveAttribute('data-camera','idle',{timeout:15000});
      const headingVisible=await page.locator('#selection-title').evaluate(heading=>{
        const title=heading.getBoundingClientRect(),scroller=heading.closest('.panel-content').getBoundingClientRect();
        return title.top>=scroller.top&&title.bottom<=scroller.bottom;
      });
      assert(headingVisible,'Selected-cell heading opened outside the bottom sheet viewport');
      await capture('phone-selected');
      await page.getByRole('button',{name:'Close details'}).click();
      await expect(page.locator('#details-panel')).toBeHidden();
      console.log('Touch inspection and bottom sheet passed');
    }
    console.log(`${name}: geographic map, layout, assets, and accessibility passed`);
  }

  // Loaded map metadata can survive a lost composited canvas. Compare the
  // uncovered geography pixels while the opaque About sheet opens and reopens.
  for(const [name,width,height] of [['phone',390,844],['small-phone',320,720],['tablet',768,1024]]){
    const reviewContext=await browser.newContext({viewport:{width,height},hasTouch:true});
    // Whole-Earth progress reads the Hub on every page. Answer it here so these pages
    // never reach the real Hub, whose 401 for a shard that does not exist yet is a console error.
    await reviewContext.route('https://huggingface.co/api/datasets/**',route=>route.fulfill({status:200,headers:{'Access-Control-Allow-Origin':'*','Content-Type':'application/json'},body:'{}'}));
    await reviewContext.route('https://huggingface.co/**/*ledger.json',route=>route.fulfill({status:200,headers:{'Access-Control-Allow-Origin':'*','Content-Type':'application/json'},body:'{"pages":{}}'}));
    const review=await reviewContext.newPage();
    review.on('pageerror',error=>problems.push(error.message));
    review.on('console',message=>{if(message.type()==='error')problems.push(message.text());});
    await review.goto(url.replace('?view=published',''));
    await expect(review.locator('body')).toHaveAttribute('data-feed','public');
    await expect(review.locator('#details-panel')).toBeHidden();
    await expect(review.locator('body')).toHaveAttribute('data-basemap','ready',{timeout:45000});
    await review.evaluate(()=>document.fonts.ready);
    await expect(review.locator('body')).toHaveAttribute('data-camera','idle',{timeout:15000});
    const baseline=await review.screenshot({fullPage:true});
    const openAbout=async()=>{if(width<=600)await review.locator('#menu-toggle').click();await review.locator('#about-open').click();};
    await openAbout();
    await review.waitForFunction(()=>document.querySelector('.world-photo img').naturalWidth>0);
    const clip=await review.evaluate(()=>{
      const top=Math.ceil(document.querySelector('.map-tools').getBoundingClientRect().bottom)+42;
      return {x:16,y:top,width:innerWidth-32,height:Math.floor(document.querySelector('#details-panel').getBoundingClientRect().top)-top-8};
    });
    assert(clip.height>=32,`${name}: no uncovered map above the sheet`);
    const before=await mapPixels(clip,review,baseline);
    const colors=new Set();for(let i=0;i<before.length;i+=3)colors.add(before.slice(i,i+3).join(','));
    assert(colors.size>8,`${name}: map did not paint varied geography before About`);
    for(let cycle=0;cycle<2;cycle++){
      if(cycle)await openAbout();
      const after=await mapPixels(clip,review);assert.equal(after.length,before.length);
      const difference=after.reduce((sum,value,i)=>sum+Math.abs(value-before[i]),0)/after.length;
      assert(difference<2,`${name}: About erased or changed uncovered geography (mean RGB difference ${difference.toFixed(2)})`);
      const accessibility=await new AxeBuilder({page:review}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze();
      assert.deepEqual(accessibility.violations,[],`${name}: About accessibility violations`);
      if(cycle===0)await capture(`${name}-about`,review);
      await review.locator('#panel-close').click();
    }
    await reviewContext.close();
    console.log(`${name}: About preserves painted geography on open and reopen`);
  }

  await page.setViewportSize({width:1440,height:1000});
  await ready();
  await page.locator('.skip-link').focus();
  await expect(page.locator('.skip-link')).toBeInViewport();
  await page.locator('.skip-link').press('Enter');
  await expect(page.locator('#map')).toBeFocused();
  const fitScale=await page.locator('#map-scale').textContent();
  await page.locator('#map').press('ArrowRight');
  await expect(page.locator('#selection-title')).not.toHaveText('Choose a place');
  await expect(page.locator('#selection-details')).toContainText('World X / Z');
  await expect(page.locator('#cell-panel')).not.toContainText(/Minecraft check|unverified|Pending|Queued|Not recorded/);
  const selected=await page.locator('#selection-title').textContent();
  await page.getByRole('button',{name:'Zoom in',exact:true}).click();
  assert.notEqual(await page.locator('#map-scale').textContent(),fitScale,'Zoom did not change the map scale');
  await page.getByRole('button',{name:'Refresh snapshot'}).click();
  await expect(page.locator('#selection-title')).toHaveText(selected);
  await expect(page.getByRole('button',{name:'Zoom out',exact:true})).toBeEnabled();
  await page.locator('#map').press('Escape');
  await expect(page.locator('#selection-title')).toHaveText('Choose a place');
  await page.getByRole('button',{name:'Fit the map'}).click();
  await expect(page.locator('#map-scale')).toHaveText(fitScale);
  console.log('Keyboard inspection, zoom, fit, and refresh persistence passed');

  await page.locator('#places-menu').evaluate(el=>el.open=true);

  await page.locator('#place-elmhurst').click();
  // Elmhurst entered the published record with the 2026-11-11 recovery; before that it was absent.
  // A place off the Chicago map is answered like a search for it.
  await expect(page.locator('#selection-title, #search-status').filter({hasText:/Elmhurst/}).first()).toBeVisible();
  await page.locator('#places-menu').evaluate(el=>el.open=true);
  await page.locator('#place-chicago').click();
  await expect(page.locator('#selection-details')).toContainText('41.');
  await expect(page.locator('body')).toHaveAttribute('data-camera','idle',{timeout:15000});
  await expect(page.locator('#selection-title')).toHaveText('Chicago');
  const centerCell=await page.locator('#selection-details').textContent();
  await page.getByRole('button',{name:'Close details'}).click();
  const mapBox=await page.locator('#basemap').boundingBox();
  await page.locator('#basemap').click({position:{x:mapBox.width/2,y:mapBox.height/2}});
  await expect(page.locator('#selection-details')).toHaveText(centerCell);
  await capture('chicago-selected');
  await page.getByRole('button',{name:'Close details'}).click();
  await page.getByRole('button',{name:'Fit the map'}).click();
  await expect(page.locator('#detail-count')).toHaveText(/Detail:\s*none ≈40\s*low ≈10,043\s*high 0\s*hand 0/);
  await page.locator('#layer-detail').click();
  await expect(page.locator('#layer-detail')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#legend-finished')).toBeHidden();
  await capture('detail-levels');
  await page.locator('#places-menu summary').click();
  await page.locator('#place-chicago').click();
  await expect(page.locator('#selection-details')).toContainText(/Detail(low|not checked yet)/);
  await page.getByRole('button',{name:'Close details'}).click();
  await page.locator('#layer-build').click();
  await page.locator('#about-open').click();
  await page.waitForFunction(()=>document.querySelector('.world-photo img').naturalWidth>0);
  await expect(page.locator('#about-panel')).toContainText('one block is one metre');
  await expect(page.locator('#about-panel a[href="https://huggingface.co/datasets/EricSpencer00/earthcraft"]')).toBeVisible();
  // One dataset only: the retired preview and backup repositories must not reappear.
  const html=await page.content();
  for(const retired of ['earthcraft-oakbrook','earthcraft-minecraft-world','Oakbrook'])assert(!html.includes(retired),`page still mentions ${retired}`);
  await capture('about');
  await page.getByRole('button',{name:'Close details'}).click();
  console.log('Geographic shortcuts, detail levels, About copy and single dataset link passed');

  // Address search beyond the Chicago map: Nominatim finds it, the atlas lookup says whether its tile is built.
  const search=await context.newPage();
  search.on('pageerror',error=>problems.push(error.message));
  const geocoded=[],cors={'Access-Control-Allow-Origin':'*','Content-Type':'application/json'};
  await search.route('https://nominatim.openstreetmap.org/**',route=>{
    const q=new URL(route.request().url()).searchParams.get('q');geocoded.push(q);
    const rows={'Eiffel Tower':[{lat:'48.8584',lon:'2.2945',display_name:'Eiffel Tower, Avenue Gustave Eiffel, Paris, France'}],
      'Lagos Island':[{lat:'6.4541',lon:'3.3947',display_name:'Lagos Island, Lagos, Nigeria'}]}[q]||[];
    return route.fulfill({status:200,headers:cors,body:JSON.stringify(rows)});
  });
  await search.route('https://huggingface.co/api/datasets/**',route=>{
    const request=route.request(),path=new URL(request.url()).pathname;
    if(!path.includes('/paths-info/'))return route.fulfill({status:path.endsWith('/earthcraft')?200:401,headers:cors,body:'{}'});
    const asked=new URLSearchParams(request.postData()).getAll('paths');
    return route.fulfill({status:200,headers:cors,body:JSON.stringify(asked.filter(p=>p.startsWith('tiles/atlas/v3/ec1/b0')&&geocoded.at(-1)==='Eiffel Tower').map(path=>({type:'file',path})))});
  });
  await search.route('**/progress/shards.json',route=>route.fulfill({status:200,headers:cors,body:'["EricSpencer00/earthcraft"]'}));  // as the Hub above
  await search.route('https://huggingface.co/**/ledger.json',route=>route.fulfill({status:404,headers:cors,body:'Not found'}));
  // No visitor has asked for these pages to be planned either.
  await search.route(/https:\/\/huggingface\.co\/.*\/(plan|skip)\.json$/,route=>route.fulfill({status:404,headers:cors,body:'Not found'}));
  // Published tiles declare current layers (atlas-versions.mjs).
  await search.route('https://huggingface.co/**/tile.json',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({layers:VERSIONS})}));
  await ready('published',search);
  await search.locator('#location-query').fill('Eiffel Tower');
  await search.locator('#location-query').press('Enter');
  await expect(search.locator('#search-status')).toHaveText('Eiffel Tower, Avenue Gustave Eiffel is built.');
  const open=new URL(await search.locator('#search-open').getAttribute('href'),'http://x/');
  assert.equal(open.pathname,'/blocks.html');
  assert.match(open.searchParams.get('base'),/^https:\/\/huggingface\.co\/datasets\/EricSpencer00\/earthcraft\/resolve\/main\/tiles\/atlas\/v3\/ec1\/b\d{4}\/c\d{4}\/-?\d+_-?\d+\/region\/$/);
  await expect(search.locator('#search-open')).toBeVisible();
  await search.locator('#search-open').click({trial:true});  // not covered by the details panel
  await expect(search.locator('.search-credit')).toContainText('OpenStreetMap Nominatim');
  await capture('search-built',search);
  await search.locator('#location-query').fill('Lagos Island');
  await search.locator('#location-query').press('Enter');
  // A region nobody has mapped: the build card offers to map it and build here.
  await expect(search.locator('#build-title')).toHaveText('Lagos Island, Lagos');
  await expect(search.locator('#build-lede')).toHaveText('Not built yet. Your browser can build it now.');
  await expect(search.locator('#search-status')).toHaveText('');
  await expect(search.locator('#search-open')).toBeHidden();
  assert.deepEqual(geocoded,['Eiffel Tower','Lagos Island'],'one Nominatim request per search');
  // A finished page whose tile is missing offers a build in this browser. The worker is faked here;
  // tests/tile_worker_browser.mjs runs the real one. The gateway is faked: it starts a build.
  const lagos=await search.evaluate(async()=>{const {locate}=await import('./atlas.mjs?v=atlas-5');const l=locate(3.3947,6.4541);return {id:l.id,tile:l.tile.id};});
  await search.unroute('https://huggingface.co/**/ledger.json');
  await search.route('https://huggingface.co/**/ledger.json',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({pages:{[lagos.id]:{state:'complete'}}})}));
  await search.route('https://huggingface.co/**/plan.json',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({...VERSIONS,tiles:[{id:lagos.tile}]})}));
  const requests=[];
  await search.route('**/v1/tiles',route=>{requests.push({url:route.request().url(),body:JSON.parse(route.request().postData())});
    return route.fulfill({status:202,headers:cors,body:JSON.stringify({status:'building',tiles:17,ids:Array.from({length:17},(_,i)=>`${i}_${i}`)})});});
  await search.evaluate(()=>{
    window.builds=[];
    window.Worker=class{constructor(url){window.builds.push(String(url));}
      postMessage(job){window.builds.push(job);
        setTimeout(()=>this.onmessage({data:{type:'progress',text:'Building the terrain…'}}),10);
        // The live view's first layer: a 2 x 2 ground grid (int16 tops, int16 water, uint8 surface).
        const ground=new Uint8Array(20);new Int16Array(ground.buffer,8,4).fill(-32768);
        setTimeout(()=>this.onmessage({data:{type:'stage',name:'ground',meta:{size:2,cell:256,palette:['air','bedrock','stone']},bytes:ground}}),20);
        setTimeout(()=>this.onmessage({data:{type:'done',files:{'region/r.0.0.mcp':new Uint8Array(4)},summary:{chunks:1024}}}),40);}};
  });
  await search.locator('#location-query').fill('Lagos Island');
  await search.locator('#location-query').press('Enter');
  // The builder card: the place, one action, then a preview only this visitor sees. Nothing is sent until
  // they add it, and then only the tile's name.
  await expect(search.locator('#build-card')).toBeVisible();
  await expect(search.locator('#build-title')).toHaveText('Lagos Island, Lagos');
  await search.locator('#build-start').click();
  await expect(search.locator('#build-title')).toHaveText('Lagos Island, Lagos');
  await expect(search.locator('#build-lede')).toHaveText('Only you can see this.');
  await expect(search.locator('#build-privacy')).toContainText('48 random tiles');
  await expect(search.locator('#build-steps li[data-state=done]')).toHaveCount(1);
  await expect(search.locator('#build-live')).toBeHidden();  // the finished blocks replace the live view
  await expect(search.locator('#build-start')).toBeHidden();
  const builds=await search.evaluate(()=>window.builds);
  assert.match(builds[0],/tile-worker\.mjs\?v=/);
  assert.deepEqual(builds[1],{page:lagos.id,tile:lagos.tile,revision:'site'});
  assert.deepEqual(requests,[],'nothing sent before the visitor adds it');
  await search.locator('#build-send').click();
  await expect(search.locator('#build-privacy')).toHaveText('Built with 16 other tiles of this area.');
  await search.locator('#build-more').click();
  await expect(search.locator('#build-privacy')).toHaveText('17 more tiles of this area on their way.');
  assert.deepEqual(requests.map(r=>r.body),[{page:lagos.id,tile:lagos.tile,simple:true},{page:lagos.id,more:true}],'only names, never blocks');
  assert.ok(requests.every(r=>r.url==='https://ericspencer.us/earthcraft/api/v1/tiles'));
  const a11y=await new AxeBuilder({page:search}).include('.location-search').include('#build-card').analyze();
  assert.deepEqual(a11y.violations.map(v=>v.id),[],'search form accessibility');
  await search.close();
  console.log('Address search, atlas lookup and Nominatim credit passed');

  await page.route('**/progress/earth.json',route=>route.fulfill({status:503,body:'Unavailable'}));
  await page.getByRole('button',{name:'Refresh snapshot'}).click();
  await expect(page.locator('#warning')).toContainText('The last loaded map is still shown');
  await capture('disconnected');
  await page.reload();
  await expect(page.locator('#warning')).toContainText('Check your connection');
  await expect(page.locator('#map-title')).toHaveText('Map unavailable');
  await expect(page.getByRole('button',{name:'Zoom in',exact:true})).toBeDisabled();
  await expect(page.locator('#mapwrap')).toHaveAttribute('aria-busy','false');
  await expect(page.getByRole('button',{name:'Refresh snapshot'})).toBeEnabled();
  await capture('unavailable');
  await page.unroute('**/progress/earth.json');
  await page.getByRole('button',{name:'Refresh snapshot'}).click();
  await expect(page.locator('body')).toHaveAttribute('data-feed','public');
  await expect(page.locator('#warning')).toBeHidden();
  console.log('Disconnected map, initial failure, and retry passed');

  await page.route('**/progress/earth.json',route=>route.fulfill({contentType:'application/json',body:JSON.stringify({...snapshot,cells:[]})}));
  await page.getByRole('button',{name:'Refresh snapshot'}).click();
  await expect(page.locator('#map-title')).toHaveText('No cells recorded');
  await expect(page.locator('#selection-title')).toHaveText('Choose a place');
  await expect(page.locator('#map-scale')).toBeEmpty();
  await capture('empty');
  console.log('Empty record passed');

  const offline=await context.newPage();
  const offlineErrors=[];offline.on('pageerror',error=>offlineErrors.push(error.message));
  await offline.route('https://tiles.openfreemap.org/**',route=>route.abort());
  await offline.goto(url);
  await expect(offline.locator('body')).toHaveAttribute('data-feed','public');
  await expect(offline.locator('#basemap-state')).toContainText('Street map unavailable');
  await offline.locator('#map').press('ArrowRight');
  await expect(offline.locator('#selection-coords')).toBeVisible();
  await expect(offline.getByRole('button',{name:'Zoom in',exact:true})).toBeEnabled();
  await offline.screenshot({path:resolve(root,'test-results/basemap-offline.png')});
  assert.deepEqual(offlineErrors,[],'Basemap failure broke cell inspection');
  await offline.close();
  console.log('Basemap outage preserves cell inspection');

  const noWebGL=await context.newPage();
  await noWebGL.addInitScript(()=>{
    const original=HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext=function(type,...args){return String(type).startsWith('webgl')?null:original.call(this,type,...args);};
  });
  await noWebGL.goto(url);
  await expect(noWebGL.locator('body')).toHaveAttribute('data-feed','public');
  await expect(noWebGL.locator('body')).toHaveAttribute('data-map','grid');
  await expect(noWebGL.locator('#basemap-state')).toContainText('Showing the generation grid');
  await noWebGL.locator('#layer-detail').click();
  await expect(noWebGL.locator('#legend-finished')).toBeHidden();
  await noWebGL.locator('#map').press('ArrowRight');
  await expect(noWebGL.locator('#selection-coords')).toBeVisible();
  await noWebGL.close();
  console.log('WebGL fallback preserves the generation and detail views');

  // Expected snapshot failures appear in Chromium's console; other errors do not.
  assert.deepEqual(problems.filter(message=>!message.includes('503 (Service Unavailable)')),[],'Unexpected browser errors');
}catch(error){
  await capture('failure');
  throw error;
}finally{
  await browser.close();
  await new Promise(done=>server.close(done));
}
