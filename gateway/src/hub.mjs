// The few Hugging Face Hub calls the gateway makes. Reads are public; writes use the token,
// which only ever lives in the Worker's secrets.
export const BASE_REPO='EricSpencer00/earthcraft',MAX_SHARDS=64;
export const shardRepo=n=>n===1?BASE_REPO:`${BASE_REPO}-shard-${n}`;
const b64=bytes=>{let s='';for(let i=0;i<bytes.length;i+=0x8000)s+=String.fromCharCode(...bytes.subarray(i,i+0x8000));return btoa(s);};

export class HubError extends Error{
  constructor(message,status=502){super(message);this.status=status;}
}

export function hub({token,endpoint='https://huggingface.co',fetch:fetcher=(...a)=>fetch(...a)}){
  const call=async(path,init={},{auth=false}={})=>{
    const headers=new Headers(init.headers||{});
    if(auth)headers.set('Authorization',`Bearer ${token}`);
    return fetcher(`${endpoint}${path}`,{...init,headers});
  };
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
  // Titles of open pull requests (newest first, first page), to skip tiles already proposed.
  async function openPullRequestTitles(repo){
    const response=await ok(await call(`/api/datasets/${repo}/discussions?type=pull_request&status=open`),'listing pull requests');
    const body=await response.json();
    return (body.discussions||[]).map(d=>String(d.title||''));
  }
  // One commit that opens a pull request: LFS for what the Hub asks, inline base64 for the rest.
  async function openPullRequest(repo,files,{title,description}){
    const pre=await ok(await call(`/api/datasets/${repo}/preupload/main`,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({files:files.map(f=>({path:f.path,size:f.bytes.length,sample:b64(f.bytes.subarray(0,512))}))})},{auth:true}),'preupload');
    const modes=new Map(((await pre.json()).files||[]).map(f=>[f.path,f.uploadMode]));
    const lfs=files.filter(f=>modes.get(f.path)==='lfs');
    if(lfs.length){
      const batch=await ok(await fetcher(`${endpoint}/datasets/${repo}.git/info/lfs/objects/batch`,{method:'POST',
        headers:{Authorization:`Bearer ${token}`,Accept:'application/vnd.git-lfs+json','Content-Type':'application/vnd.git-lfs+json'},
        body:JSON.stringify({operation:'upload',transfers:['basic'],hash_algo:'sha256',ref:{name:'main'},
          objects:lfs.map(f=>({oid:f.sha256,size:f.bytes.length}))})}),'the LFS batch');
      const objects=(await batch.json()).objects||[];
      for(const f of lfs){
        const object=objects.find(o=>o.oid===f.sha256);
        if(!object||object.error)throw new HubError(`The LFS batch refused ${f.path}.`);
        const upload=object.actions?.upload,verify=object.actions?.verify;
        if(upload){
          // A multipart answer (chunk_size in the header) is never asked for: transfers is basic only.
          await ok(await fetcher(upload.href,{method:'PUT',headers:upload.header||{},body:f.bytes}),'the LFS upload');
        }
        if(verify){
          await ok(await fetcher(verify.href,{method:'POST',headers:{...(verify.header||{}),Authorization:`Bearer ${token}`,
            'Content-Type':'application/vnd.git-lfs+json'},body:JSON.stringify({oid:f.sha256,size:f.bytes.length})}),'the LFS verify');
        }
      }
    }
    const lines=[{key:'header',value:{summary:title,description}}];
    for(const f of files)lines.push(modes.get(f.path)==='lfs'
      ?{key:'lfsFile',value:{path:f.path,algo:'sha256',oid:f.sha256,size:f.bytes.length}}
      :{key:'file',value:{path:f.path,encoding:'base64',content:b64(f.bytes)}});
    const commit=await ok(await call(`/api/datasets/${repo}/commit/main?create_pr=1`,{method:'POST',
      headers:{'Content-Type':'application/x-ndjson'},body:lines.map(line=>JSON.stringify(line)).join('\n')},{auth:true}),'the commit');
    const result=await commit.json();
    return {url:result.pullRequestUrl||null,commit:result.commitOid||null};
  }
  return {repos,exists,readJson,openPullRequestTitles,openPullRequest};
}
