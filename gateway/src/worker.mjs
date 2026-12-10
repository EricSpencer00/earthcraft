// Earthcraft contribution gateway (Cloudflare Worker entry). The Worker's main module may only
// export handlers and Durable Object classes; the logic is in gateway.mjs.
import {handle,Quota} from './gateway.mjs';
export {Quota};
export default {fetch:(request,env)=>handle(request,env)};
