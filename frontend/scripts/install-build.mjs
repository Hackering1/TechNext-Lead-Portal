import {existsSync,readFileSync,cpSync,mkdirSync,renameSync,rmSync} from 'node:fs';
import {resolve,dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
const root=resolve(dirname(fileURLToPath(import.meta.url)),'../..');
const dist=resolve(root,'frontend/dist'),target=resolve(root,'static'),backup=resolve(root,'static_legacy'),temp=resolve(root,'static_react_staging');
if(!existsSync(resolve(dist,'index.html'))||!readFileSync(resolve(dist,'index.html'),'utf8').includes('/static/assets/'))throw new Error('No valid production build. Run npm run build first.');
if(existsSync(temp))throw new Error('Staging directory exists. Inspect it before continuing.');
if(!existsSync(backup)&&existsSync(target))cpSync(target,backup,{recursive:true});
mkdirSync(temp);cpSync(dist,temp,{recursive:true});
// Install assets first and index last, preserving old assets for open sessions.
try{mkdirSync(target,{recursive:true});cpSync(resolve(temp,'assets'),resolve(target,'assets'),{recursive:true});cpSync(resolve(temp,'index.html'),resolve(target,'index.react.tmp'));renameSync(resolve(target,'index.react.tmp'),resolve(target,'index.html'));}finally{rmSync(temp,{recursive:true,force:true});}
console.log('React frontend installed in static/. Original static files backed up in static_legacy/. No backend files modified.');
