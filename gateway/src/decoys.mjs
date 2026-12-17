// Decoys for a contributed tile. A visitor's tile is published with random other tiles of the same page,
// spread over the whole page (about 16 km), never a ring around it, so the dataset does not point at
// anyone's house. Simple tiles (rural, few buildings) build fast, so they hide among more.
import {DECOYS,SIMPLE_DECOYS} from '../../dashboard/contribute-tile.mjs';
export {DECOYS,SIMPLE_DECOYS};

// Up to `count` tile ids of plan, other than tileId and those in exclude, chosen uniformly at random.
export function pickDecoys(plan,tileId,{count=DECOYS,exclude=new Set(),random=Math.random}={}){
  const pool=(plan?.tiles||[]).map(t=>String(t.id)).filter(id=>id!==tileId&&!exclude.has(id));
  for(let i=pool.length-1;i>0;i--){const j=Math.floor(random()*(i+1));[pool[i],pool[j]]=[pool[j],pool[i]];}
  return pool.slice(0,count);
}

// The build request: the asked-for tile and its decoys, sorted so the order says nothing.
export const buildSet=(tileId,decoys)=>[...new Set([tileId,...decoys])].sort();
