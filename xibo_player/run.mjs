import fs from 'node:fs';
import http from 'node:http';
import {createProxyApp} from './packages/proxy/src/index.js';
const opts=JSON.parse(fs.readFileSync('/data/options.json','utf8'));
const cms=new URL(opts.cms_url);
if (!['http:','https:'].includes(cms.protocol)||cms.username||cms.password||cms.pathname!=='/'||cms.search||cms.hash) throw Error('CMS must be an HTTP(S) origin');
const origins=(opts.pwa_frame_origins||'').split(/\s+/).filter(Boolean).map(s=>{const u=new URL(s);if(!['http:','https:'].includes(u.protocol)||u.origin!==s)throw Error('Invalid frame origin');return u.origin;});
const app=createProxyApp({pwaPath:'/opt/xibo-player/packages/pwa/dist',dataDir:'/data/player',pwaConfig:{cmsUrl:cms.origin},appVersion:'0.1.5'});
const handler=(req,res)=>{
 const u=new URL(req.url,'http://localhost');
 res.setHeader('Content-Security-Policy',"frame-ancestors 'self' "+origins.join(' '));
 const p=u.pathname;
 if(p==='/config' && req.method==='POST'){req.resume();res.writeHead(200,{'Content-Type':'application/json'});return res.end(JSON.stringify({ok:true}));}
 // REST authentication is not supported by this CMS; fall back to XMDS.
 if(p==='/player/api/v2/auth'||p==='/player/api/v2/health'){res.writeHead(404);return res.end();}
 if(p==='/xmds-proxy'){u.searchParams.set('cms',cms.origin);req.url=u.pathname+u.search;}
 else if(p==='/xmds.php'){u.pathname='/xmds-proxy';u.searchParams.set('cms',cms.origin);req.url=u.pathname+u.search;}
 else if(!(p==='/'||p.startsWith('/player/')||p.startsWith('/store/')||/^\/player\/api\/v2\/(layouts|media|widgets|dependencies)\//.test(p)||p==='/system/lan-ip')){res.writeHead(404);return res.end();}
 if(!['GET','HEAD','POST','OPTIONS'].includes(req.method) && !(req.method==='PUT' && p.startsWith('/store/player/api/v2/'))){res.writeHead(405);return res.end();}
 const direct=req.headers['x-cms-download-url'];
 if(direct){try{const target=new URL(direct);if(target.origin!==cms.origin||target.pathname!=='/xmds.php'||target.username||target.password)throw Error();}catch{res.writeHead(403);return res.end();}}
 app(req,res);
};
for(let port=8089;port<=8098;port++) if(port!==8090) http.createServer(handler).listen(port,'0.0.0.0');
