// The map page in a real browser, on fixtures: one flat layer for everything built, an opening that never moves,
// layouts, keyboard, search, the in-browser builder, and what is left when the network or WebGL is missing.
import assert from 'node:assert/strict';
import {readFile, mkdir} from 'node:fs/promises';
import {createServer} from 'node:http';
import {fileURLToPath} from 'node:url';
import {resolve, extname, sep} from 'node:path';
import {chromium, expect} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import {VERSIONS} from '../dashboard/atlas-versions.mjs';
import {locate,pageBounds} from '../dashboard/atlas.mjs';

const root=fileURLToPath(new URL('../',import.meta.url));
const assets=process.argv[2]?resolve(process.argv[2]):resolve(root,'dashboard');
// New York detailed and newest, Madrid basic (built before the current layers), London being built.
const NEW_YORK=[-74.006,40.7128],MADRID=[-3.7038,40.4168],LONDON=[-.1276,51.5072],id=at=>locate(...at).id;
const LEDGER={pages:{[id(NEW_YORK)]:{state:'complete',tiles:1000,updated_utc:new Date(Date.now()-3*3600e3).toISOString(),...VERSIONS},
  [id(MADRID)]:{state:'complete',tiles:900,updated_utc:'2026-12-10T00:00:00Z'},[id(LONDON)]:{state:'active',tiles:800}}};
const chicago=JSON.parse(await readFile(resolve(assets,'chicago.json')));
const mime={'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml','.woff2':'font/woff2','.json':'application/json'};
const server=createServer(async(req,res)=>{
  const pathname=new URL(req.url,'http://localhost').pathname;
  try{
    const filename=resolve(assets,pathname==='/'?'index.html':pathname.slice(1));
    if(!filename.startsWith(assets+sep))throw Error('Outside the site');
    const body=pathname==='/progress/shards.json'?'["EricSpencer00/earthcraft"]':await readFile(filename);
    res.writeHead(200,{'Content-Type':mime[extname(filename)]||'application/octet-stream','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://ericspencer.us https://tiles.openfreemap.org https://huggingface.co https://nominatim.openstreetmap.org; img-src 'self' data: blob: https://tiles.openfreemap.org; worker-src 'self' blob:; frame-ancestors 'none'"});
    res.end(body);
  }catch{res.writeHead(404);res.end('Not found');}
});
await new Promise(done=>server.listen(0,'127.0.0.1',done));
const url=`http://127.0.0.1:${server.address().port}/`;
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||undefined,args:['--enable-unsafe-swiftshader']});
await mkdir(resolve(root,'test-results'),{recursive:true});
const problems=[],cors={'Access-Control-Allow-Origin':'*','Content-Type':'application/json'};
const context=await browser.newContext({viewport:{width:1440,height:1000},hasTouch:true});
// The dataset, isolated: Chicago's tiles exist, region files hold no chunks, the ledger is the fixture above.
const emptyPacked=Buffer.alloc(16400);emptyPacked.write('ECRPACK1',0,'ascii');
await context.route('https://huggingface.co/**',route=>{
  const request=route.request(),path=new URL(request.url()).pathname,json=(body,status=200)=>route.fulfill({status,headers:cors,body:JSON.stringify(body)});
  if(path.endsWith('/ec1/ledger.json'))return json(LEDGER);
  if(path.includes('/paths-info/'))return json(new URLSearchParams(request.postData()).getAll('paths').filter(p=>p.startsWith('tiles/v2/')).map(path=>({type:'file',path})));
  if(path.endsWith('.mcp'))return route.fulfill({status:206,body:emptyPacked,headers:{'Access-Control-Allow-Origin':'*','Content-Range':'bytes 0-16399/16400','Content-Type':'application/octet-stream'}});
  // The newest publication is New York's page, built 3 h ago: the map's "newest" is this one commit.
  if(path.endsWith('/commits/main'))return json([{id:'a'.repeat(40),date:new Date(Date.now()-3*3600e3).toISOString(),title:`Generate tiles/atlas/v3/${id(NEW_YORK)}: 1 tile(s) 1_2: batch 1`}]);
  if(path.includes('/api/')&&path.includes('/tree/'))return json([]);
  return json({},404);
});
const page=await context.newPage();
const watch=target=>{target.on('pageerror',error=>problems.push(error.message));target.on('console',message=>{if(message.type()==='error'&&!/404 \(/.test(message.text()))problems.push(message.text());});};
watch(page);

async function ready(target=page){
  await target.goto(url);
  await expect(target.locator('body')).toHaveAttribute('data-feed','ready');
  await expect(target.locator('body')).toHaveAttribute('data-basemap','ready',{timeout:45000});
  await expect(target.locator('body')).toHaveAttribute('data-camera','idle',{timeout:15000});
  await expect(target.locator('#details-panel')).toBeHidden();
  await target.evaluate(()=>document.fonts.ready);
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

const look=(lnglat,zoom,target=page)=>target.evaluate(([center,zoom])=>new Promise(done=>{const map=window.__earthcraftMap;map.once('idle',()=>done());map.jumpTo({center,zoom});}),[lnglat,zoom]);
const middleOf=at=>{const b=pageBounds(locate(...at).page);return [(b.west+b.east)/2,(b.south+b.north)/2];};
// The usual colour within a few pixels of a place, as [r, g, b]: streets, water and labels are drawn over the tint.
async function colourAt(lnglat,target=page){
  const at=await target.evaluate(p=>{const {x,y}=window.__earthcraftMap.project(p),box=document.getElementById('map').getBoundingClientRect();return {x:Math.round(x+box.x),y:Math.round(y+box.y)};},lnglat);
  const p=await mapPixels({x:at.x-6,y:at.y-6,width:13,height:13},target),pixels=[];for(let i=0;i<p.length;i+=3)pixels.push(p.slice(i,i+3));
  return pixels.sort((a,b)=>a[0]-b[0])[pixels.length>>1];
}
const greenish=([r,g,b])=>g>r+12&&g>b,amberish=([r,g,b])=>r>g+15&&g>b+20;

try{
  // The opening: from the first frame the camera and the card stay where they are, whatever loads after.
  for(const [name,width,height] of [['desktop',1440,1000],['phone',390,844]]){
    const first=await browser.newContext({viewport:{width,height}}),opening=await first.newPage();watch(opening);
    await first.route('https://huggingface.co/**',async route=>{await new Promise(r=>setTimeout(r,1500));  // slower than the street map
      return route.fulfill({status:route.request().url().endsWith('/ec1/ledger.json')?200:404,headers:cors,body:JSON.stringify(LEDGER)});});
    await opening.addInitScript(()=>{
      window.__opening={camera:new Set(),card:new Set()};
      const frame=()=>{const map=window.__earthcraftMap,card=document.getElementById('progress-card')?.getBoundingClientRect();
        if(map)window.__opening.camera.add([map.getCenter().lng,map.getCenter().lat,map.getZoom()].map(v=>v.toFixed(4)).join());
        if(card&&document.fonts.status==='loaded')window.__opening.card.add([card.top,card.height].map(Math.round).join());requestAnimationFrame(frame);};
      requestAnimationFrame(frame);
    });
    await ready(opening);await expect(opening.locator('#progress-count')).toHaveText('3 places built');await opening.waitForTimeout(1000);
    const seen=await opening.evaluate(()=>({camera:[...window.__opening.camera],card:[...window.__opening.card],bounds:window.__earthcraftMap.getBounds().toArray()}));
    assert.equal(seen.camera.length,1,`${name}: the opening view moved: ${seen.camera.join(' -> ')}`);
    assert.equal(seen.card.length,1,`${name}: the progress card moved: ${seen.card.join(' -> ')}`);
    if(name==='desktop')assert.ok(seen.bounds[0][0]<-120&&seen.bounds[1][0]>150,`opens on the world: ${seen.bounds}`);
    await capture(`open-${name}`,opening);await first.close();
  }
  console.log('The map opens on the world and nothing moves it passed');

  // One layer, one look: Chicago and a page are the same flat tint; the rest of the map has no marks of its own.
  await ready();
  const tiles=chicago.tiles+1900;
  await expect(page.locator('#progress-line')).toHaveText(`${tiles.toLocaleString('en-US')} tiles · 1 building now · newest 3 h ago`);
  for(const zoom of [6,11]){
    const colours={};
    for(const [name,at] of Object.entries({chicago:[-87.75,41.87],newYork:middleOf(NEW_YORK),madrid:middleOf(MADRID)})){await look(at,zoom);colours[name]=await colourAt(at);}
    assert.ok(greenish(colours.chicago)&&greenish(colours.newYork),`zoom ${zoom}: detailed is green ${JSON.stringify(colours)}`);
    assert.ok(colours.chicago.every((v,i)=>Math.abs(v-colours.newYork[i])<30),`zoom ${zoom}: Chicago and New York match ${JSON.stringify(colours)}`);
    assert.ok(amberish(colours.madrid),`zoom ${zoom}: basic is amber ${JSON.stringify(colours)}`);
  }
  const kinds=await page.evaluate(()=>window.__earthcraftMap.getStyle().layers.filter(layer=>['built','hover','chosen','target'].includes(layer.source)).map(layer=>layer.type));
  assert.ok(kinds.includes('raster')&&!kinds.includes('circle'),`no dots: ${kinds}`);
  await look([-81,42],6);await capture('great-lakes');
  // Far out a click on Chicago flies in; close up it opens the tile, like anywhere else.
  await look([-87.75,41.87],6);
  const middle=await page.locator('#map').boundingBox(),click=()=>page.mouse.click(middle.x+middle.width/2,middle.y+middle.height/2);
  await click();await page.waitForFunction(()=>window.__earthcraftMap.getZoom()>10.9&&!window.__earthcraftMap.isMoving(),null,{timeout:20000});
  await click();
  await expect(page.locator('#selection-sub')).toHaveText('512 × 512 m tile · Detailed');
  await expect(page.locator('#cell-view')).toHaveAttribute('data-state','empty',{timeout:20000});
  await expect(page.locator('#cell-blocks')).toHaveAttribute('href',/blocks\.html\?base=.*tiles%2Fv2%2F-?\d+_-?\d+%2Fregion%2F.*area=-?\d+%2C-?\d+%2C512/);
  await capture('tile');
  await page.getByRole('button',{name:'Close details'}).click();await expect(page.locator('#details-panel')).toBeHidden();
  // The tour starts at the newest place and names Chicago in its turn.
  await page.locator('#tour-go').click();await expect(page.locator('#tour-go')).toHaveText('1 of 4');
  await expect(page.locator('#tour-note')).toContainText('1,000 tiles · 3 h ago',{timeout:20000});
  console.log('One layer for every place, clicks, details and tour passed');

  for(const [name,width,height] of [['desktop',1440,1000],['tablet',768,1024],['phone',390,844],['small-phone',320,720]]){
    await page.setViewportSize({width,height});await ready();
    const layout=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,fonts:[...document.fonts].filter(font=>font.status==='loaded').length,
      buttons:[...document.querySelectorAll('.map-controls button,.tour button,#menu-toggle,.location-search button')].filter(b=>b.getClientRects().length).map(b=>b.getBoundingClientRect().height)}));
    assert(layout.scroll<=layout.width,`${name}: horizontal overflow`);
    assert.equal(layout.fonts,2,`${name}: font files did not load`);
    assert(layout.buttons.every(height=>height>=44),`${name}: small touch targets ${layout.buttons}`);
    await expect(page.locator('#map-attribution')).toBeVisible();
    if(width<=600){await expect(page.locator('.viewer-link')).toBeHidden();await page.locator('#menu-toggle').click();}
    for(const link of ['.map-link','.viewer-link','.pipeline-link','#about-open','.source-link'])await expect(page.locator(link)).toBeVisible();
    if(width<=600){await page.keyboard.press('Escape');await expect(page.locator('.viewer-link')).toBeHidden();}
    const covered=await page.evaluate(()=>[...document.querySelectorAll('.site-header a,.site-header button,.tour button,.location-search button,.map-controls button')].filter(element=>{
      const rect=element.getBoundingClientRect();if(!rect.width||!rect.height)return false;
      const target=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);return !target||!element.contains(target);
    }).map(element=>element.id||element.textContent.trim()));
    assert.deepEqual(covered,[],`${name}: controls covered by another element`);
    assert.deepEqual((await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze()).violations,[],`${name}: accessibility violations`);
    await capture(name);
    // About opens over the map and leaves what is drawn behind it alone.
    const before=await page.screenshot({fullPage:true});
    if(width<=600)await page.locator('#menu-toggle').click();
    await page.locator('#about-open').click();
    await page.waitForFunction(()=>document.querySelector('.world-photo img').naturalWidth>0);
    await expect(page.locator('#about-panel')).toContainText('one block is one metre');
    if(width<1024){
      const clip=await page.evaluate(()=>{const top=Math.ceil(document.querySelector('.map-tools').getBoundingClientRect().bottom)+8;
        return {x:16,y:top,width:innerWidth-100,height:Math.floor(document.querySelector('#details-panel').getBoundingClientRect().top)-top-8};});
      const a=await mapPixels(clip,page,before),b=await mapPixels(clip);
      assert(a.reduce((sum,v,i)=>sum+Math.abs(v-b[i]),0)/a.length<2,`${name}: About changed the map behind it`);
    }
    assert.deepEqual((await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze()).violations,[],`${name}: About accessibility violations`);
    await capture(`${name}-about`);
    await page.getByRole('button',{name:'Close details'}).click();
    console.log(`${name}: layout, touch targets, About and accessibility passed`);
  }

  await page.setViewportSize({width:1440,height:1000});await ready();
  await page.locator('.skip-link').focus();await page.locator('.skip-link').press('Enter');
  await expect(page.locator('#map')).toBeFocused();
  const camera=()=>page.evaluate(()=>[window.__earthcraftMap.getCenter().lng,window.__earthcraftMap.getZoom()]),[west,scale]=await camera();
  await page.locator('#map').press('+');await page.waitForTimeout(400);await page.locator('#map').press('ArrowRight');
  const [east,closer]=await camera();assert.ok(east>west&&closer>scale,'arrows pan and + zooms');
  await look([-87.6359,41.8786],13);
  await page.locator('#map').press('Enter');await expect(page.locator('#selection-sub')).toContainText('Detailed');
  await page.locator('#map').press('Escape');await expect(page.locator('#details-panel')).toBeHidden();
  await page.getByRole('button',{name:'Show the whole world'}).click();await page.waitForTimeout(200);
  assert.ok(Math.abs((await camera())[1]-scale)<.01,'World returns to the opening view');
  console.log('Keyboard and World button passed');

  // Address search: Nominatim finds the place, the dataset says whether its tile is built.
  const search=await context.newPage();
  search.on('pageerror',error=>problems.push(error.message));
  const geocoded=[];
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
  await ready(search);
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
  const lagos=await search.evaluate(async()=>{const {locate}=await import('./atlas.mjs?v=atlas-7');const l=locate(3.3947,6.4541);return {id:l.id,tile:l.tile.id};});
  await search.unroute('https://huggingface.co/**/ledger.json');
  await search.route('https://huggingface.co/**/ledger.json',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({pages:{[lagos.id]:{state:'complete'}}})}));
  await search.route('https://huggingface.co/**/plan.json',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({...VERSIONS,tiles:[{id:lagos.tile}]})}));
  const requests=[],refusals=[];
  await search.route('**/v1/pages',route=>route.fulfill({status:200,headers:cors,body:JSON.stringify({status:'known'})}));
  await search.route('**/v1/tiles',route=>{requests.push({url:route.request().url(),body:JSON.parse(route.request().postData())});
    if(refusals.length)return route.fulfill({status:409,headers:cors,body:JSON.stringify({error:refusals.shift()})});
    return route.fulfill({status:202,headers:cors,body:JSON.stringify({status:'building',tiles:17,ids:Array.from({length:17},(_,i)=>`${i}_${i}`)})});});
  const fakeWorker=()=>{
    window.builds=[];
    window.Worker=class{constructor(url){window.builds.push(String(url));}
      postMessage(job){window.builds.push(job);
        setTimeout(()=>this.onmessage({data:{type:'progress',text:'Building the terrain…',phase:'building'}}),10);
        // The live view's first layer: a 2 x 2 ground grid (int16 tops, int16 water, uint8 surface).
        const ground=new Uint8Array(20);new Int16Array(ground.buffer,8,4).fill(-32768);
        setTimeout(()=>this.onmessage({data:{type:'stage',name:'ground',meta:{size:2,cell:256,palette:['air','bedrock','stone']},bytes:ground}}),20);
        setTimeout(()=>this.onmessage({data:{type:'done',files:{'region/r.0.0.mcp':new Uint8Array(4)},summary:{chunks:1024}}}),40);}};
  };
  await search.evaluate(fakeWorker);
  await search.locator('#location-query').fill('Lagos Island');
  await search.locator('#location-query').press('Enter');
  // The builder card: the place, one action, then a preview only this visitor sees. Nothing is sent until
  // they add it, and then only the tile's name.
  await expect(search.locator('#build-card')).toBeVisible();
  await expect(search.locator('#build-title')).toHaveText('Lagos Island, Lagos');
  await search.evaluate(()=>{const line=document.querySelector('#build-eta');window.said=[];
    new MutationObserver(()=>window.said.push(line.textContent)).observe(line,{childList:true,characterData:true,subtree:true});});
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
  assert.match((await search.evaluate(()=>window.said))[0],/^Estimate: about 50 s left · 0:00 elapsed · from a typical build$/);
  await expect(search.locator('#build-eta')).toBeHidden();
  // The built tile is kept until it is sent or discarded: after closing the card, and after reloading the page, the
  // same place offers to add it and builds nothing.
  const again=async()=>{await search.locator('#location-query').fill('Lagos Island');await search.locator('#location-query').press('Enter');
    await expect(search.locator('#build-lede')).toHaveText('Only you can see this.');await expect(search.locator('#build-send')).toBeVisible();
    await expect(search.locator('#build-kept')).toHaveText('Kept on this device until you add it or discard it.');await expect(search.locator('#build-start')).toBeHidden();};
  await search.locator('#build-close').click();await expect(search.locator('#build-card')).toBeHidden();
  await again();assert.equal((await search.evaluate(()=>window.builds)).length,2,'nothing is built twice');
  await search.reload();await expect(search.locator('body')).toHaveAttribute('data-basemap','ready',{timeout:45000});await again();
  // Discarding asks once more, then the offer to build comes back.
  await search.locator('#build-discard').click();await expect(search.locator('#build-discard')).toContainText('Press again');
  await search.locator('#build-discard').click();
  await expect(search.locator('#build-lede')).toHaveText('Not built yet. Your browser can build it now.');await expect(search.locator('#build-result')).toBeHidden();
  await search.evaluate(fakeWorker);await search.locator('#build-start').click();
  await expect(search.locator('#build-lede')).toHaveText('Only you can see this.');
  // A page whose plan went out of date refuses the tile: the card says so and the tile stays.
  refusals.push('That page needs a fresh plan first.');
  await search.locator('#build-send').click();
  await expect(search.locator('#build-privacy')).toContainText('has to be mapped again');
  await expect(search.locator('#build-send')).toHaveText('Try adding it again');await expect(search.locator('#build-kept')).toContainText('Kept on this device');
  await again();requests.length=0;
  // Once the gateway takes it, it is no longer kept here: the place says it is being added.
  await search.locator('#build-send').click();
  await expect(search.locator('#build-privacy')).toHaveText('Built with 16 other tiles of this area.');
  await search.locator('#build-more').click();
  await expect(search.locator('#build-privacy')).toHaveText('17 more tiles of this area on their way.');
  assert.deepEqual(requests.map(r=>r.body),[{page:lagos.id,tile:lagos.tile,simple:true},{page:lagos.id,more:true}],'only names, never blocks');
  assert.ok(requests.every(r=>r.url==='https://ericspencer.us/earthcraft/api/v1/tiles'));
  assert.equal(await search.evaluate(async()=>(await (await import('./kept-tiles.mjs?v=kept-1')).keptTiles().list()).length),0,'a sent tile is let go');
  const a11y=await new AxeBuilder({page:search}).include('.location-search').include('#build-card').analyze();
  assert.deepEqual(a11y.violations.map(v=>v.id),[],'search form accessibility');
  await search.close();
  console.log('Address search, atlas lookup and Nominatim credit passed');

  // The page ledger is out of reach: Chicago is still drawn and the page says what is missing.
  const cut=await context.newPage();cut.on('pageerror',error=>problems.push(error.message));
  await cut.route('https://huggingface.co/**',route=>route.fulfill({status:503,headers:cors,body:'Unavailable'}));
  await cut.goto(url);
  await expect(cut.locator('#progress-line')).toHaveText('Progress could not be read just now.');
  await expect(cut.locator('body')).toHaveAttribute('data-basemap','ready',{timeout:45000});
  await look([-87.75,41.87],9,cut);assert.ok(greenish(await colourAt([-87.75,41.87],cut)),'Chicago is drawn without the ledger');
  await cut.close();
  // No street map: built places are drawn on a plain background.
  const plain=await context.newPage();plain.on('pageerror',error=>problems.push(error.message));
  await plain.route('https://tiles.openfreemap.org/**',route=>route.abort());
  await plain.goto(url);
  await expect(plain.locator('#basemap-state')).toHaveText('Street map unavailable. Built places are still shown.');
  await look([-87.75,41.87],9,plain);assert.ok(greenish(await colourAt([-87.75,41.87],plain)));
  await plain.close();
  // No WebGL: no map, but search still answers.
  const flat=await context.newPage();flat.on('pageerror',error=>problems.push(error.message));
  await flat.addInitScript(()=>{const original=HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext=function(type,...args){return String(type).startsWith('webgl')?null:original.call(this,type,...args);};});
  await flat.goto(url);
  await expect(flat.locator('#basemap-state')).toHaveText('The map could not be loaded here. Search still works.');
  await flat.locator('#location-query').fill('41.8786, -87.6359');await flat.locator('#location-query').press('Enter');
  await expect(flat.locator('#search-status')).toContainText('is built.');
  await flat.close();
  console.log('Missing ledger, street map and WebGL passed');
  assert.deepEqual(problems,[],'Unexpected browser errors');
}catch(error){
  await capture('failure').catch(()=>{});
  throw error;
}finally{
  await browser.close();
  await new Promise(done=>server.close(done));
}
