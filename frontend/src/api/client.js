import {mockRequest} from './mock.js';
export const MOCK = import.meta.env.MODE === 'mock' || (import.meta.env.DEV && import.meta.env.MODE !== 'real' && import.meta.env.VITE_MOCK_API !== 'false');
export class ApiError extends Error {constructor(message,status=0){super(message);this.name='ApiError';this.status=status;}}
export async function request(path,{method='GET',body,signal,format='json'}={}) {
  if(!path.startsWith('/api/')) throw new Error('API paths must be same-origin');
  const options={method,credentials:'same-origin',cache:'no-store',signal,headers:{'X-Portal-Request':'1',...(body!==undefined?{'Content-Type':'application/json'}:{})},...(body!==undefined?{body:JSON.stringify(body)}:{})};
  let res;try{res=await (MOCK?mockRequest(path,options):fetch(path,options));}catch(error){if(error.name==='AbortError')throw error;throw new ApiError('Connection unavailable. Check your network and retry.');}
  if(!res.ok){let data;try{data=await res.json();}catch{}if(res.status===401 && path!=='/api/login')window.dispatchEvent(new Event('portal:unauthorized'));throw new ApiError(data?.error||`Request failed (${res.status})`,res.status);}
  return format==='blob'?res.blob():res.json();
}
