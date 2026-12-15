import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig(({mode,command})=>({plugins:[react()],base:command==='serve'?'/':mode==='mock'?'./':'/static/',server:{host:'127.0.0.1',proxy:{'/api':{target:'http://127.0.0.1:8000'}}},build:{outDir:mode==='mock'?'dist-mock':'dist',emptyOutDir:true}}));
