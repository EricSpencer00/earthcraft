// The few Hugging Face Hub reads the gateway makes. All are public.
export const BASE_REPO='EricSpencer00/earthcraft',MAX_SHARDS=64;
export const shardRepo=n=>n===1?BASE_REPO:`${BASE_REPO}-shard-${n}`;

export class HubError extends Error{
  constructor(message,status=502){super(message);this.status=status;}
}

export function hub({endpoint='https://huggingface.co',fetch:fetcher=(...a)=>fetch(...a)}={}){
  const call=(path,init={})=>fetcher(`${endpoint}${path}`,init);
  const ok=async(response,what)=>{
    if(response.ok)return response;
    throw new HubError(`Hugging Face answered ${response.status} to ${what}.`,response.status===429?503:502);
  };
  // Oldest to newest; the newest takes new files.
  async function repos(){
    const found=[BASE_REPO];
    for(let n=2;n<=MAX_SHARDS;n++){
      const response=await call(`/api/datasets/${shardRepo(n)}`);
      if(response.status===401||response.status===404)break;
      await ok(response,'a shard lookup');
      found.push(shardRepo(n));
    }
    return found;
  }
  async function exists(repo,paths){
    const response=await ok(await call(`/api/datasets/${repo}/paths-info/main`,{method:'POST',
      headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams([...paths.map(p=>['paths',p]),['expand','false']])}),'a file lookup');
    return new Set((await response.json()).filter(item=>item?.type==='file').map(item=>item.path));
  }
  // The newest copy of a JSON file, or null.
  async function readJson(all,path){
    for(const repo of [...all].reverse()){
      const response=await call(`/datasets/${repo}/resolve/main/${path}`);
      if(response.status===404)continue;
      await ok(response,`reading ${path}`);
      return {repo,data:await response.json()};
    }
    return null;
  }
  return {repos,exists,readJson};
}
