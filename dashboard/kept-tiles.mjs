// Tiles built in this browser and not yet added to the world. A built tile is kept until it is sent or the visitor
// discards it: across closing the card, building elsewhere and reloading the page (IndexedDB). Nothing is dropped to
// make room; past the cap a new tile stays in this tab's memory only, and keep() says so.
export const MAX_BYTES=256*2**20;
const DB='earthcraft-kept',STORE='tiles';
export const keptKey=(page,tile)=>`${page}/${tile}`;
const size=record=>Object.values(record.files).reduce((sum,bytes)=>sum+bytes.length,0);

// A small store over IndexedDB: put, get, delete and all, each a promise. Rejects where there is none.
export function browserStore(){
  let opened=null;
  const open=()=>opened??=new Promise((resolve,reject)=>{
    const request=indexedDB.open(DB,1);
    request.onupgradeneeded=()=>request.result.createObjectStore(STORE,{keyPath:'key'});
    request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);
  }).catch(error=>{opened=null;throw error;});
  const run=async(mode,act)=>{
    const db=await open();
    return new Promise((resolve,reject)=>{
      const change=db.transaction(STORE,mode),request=act(change.objectStore(STORE));
      change.oncomplete=()=>resolve(request.result);change.onerror=change.onabort=()=>reject(change.error||request.error);
    });
  };
  return {put:record=>run('readwrite',s=>s.put(record)),get:key=>run('readonly',s=>s.get(key)),
    delete:key=>run('readwrite',s=>s.delete(key)),all:()=>run('readonly',s=>s.getAll())};
}

export function keptTiles({store=browserStore(),maxBytes=MAX_BYTES}={}){
  const here=new Map();  // this tab's own copies, for when the store has no room or no such thing
  return {
    // tile: {located, name, lonlat, simple, files}. True when it is stored on the device, not only in this tab.
    async keep(tile){
      const record={...tile,key:keptKey(tile.located.id,tile.located.tile.id),at:Date.now(),stored:false};
      here.set(record.key,record);
      try{
        const others=(await store.all()).filter(other=>other.key!==record.key);
        if(others.reduce((sum,other)=>sum+size(other),size(record))>maxBytes)return false;
        await store.put({...record,stored:true});
        return record.stored=true;
      }catch(error){console.warn(error);return false;}
    },
    async find(page,tile){
      const key=keptKey(page,tile);
      return here.get(key)||await store.get(key).catch(()=>null)||null;
    },
    // Only after a successful send, or when the visitor discards the tile.
    async remove(page,tile){
      const key=keptKey(page,tile);
      here.delete(key);await store.delete(key).catch(error=>console.warn(error));
    },
    async list(){
      const stored=await store.all().catch(()=>[]);
      return [...new Map([...stored.map(r=>[r.key,r]),...here]).values()];
    }
  };
}
