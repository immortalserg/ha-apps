import fs from 'node:fs';
import http from 'node:http';
import {createProxyApp} from './packages/proxy/src/index.js';
const opts=JSON.parse(fs.readFileSync('/data/options.json','utf8'));
const cms=new URL(opts.cms_url);
if (!['http:','https:'].includes(cms.protocol)||cms.username||cms.password||cms.pathname!=='/'||cms.search||cms.hash) throw Error('CMS must be an HTTP(S) origin');
const origins=(opts.pwa_frame_origins||'').split(/\s+/).filter(Boolean).map(s=>{const u=new URL(s);if(!['http:','https:'].includes(u.protocol)||u.origin!==s)throw Error('Invalid frame origin');return u.origin;});
const app=createProxyApp({pwaPath:'/opt/xibo-player/packages/pwa/dist',dataDir:'/data/player',pwaConfig:{cmsUrl:cms.origin},appVersion:'0.1.6'});

const fixedDir='/data/player/displays';
fs.mkdirSync(fixedDir,{recursive:true,mode:0o700});
function cmsId(url){
 const str=url.origin; let h=2166136261;
 for(let i=0;i<str.length;i++){h^=str.charCodeAt(i);h+=(h<<1)+(h<<4)+(h<<7)+(h<<8)+(h<<24);}
 h=h>>>0; let h2=h+1234567;
 for(let i=0;i<str.length;i++){h2^=str.charCodeAt(i)+1;h2+=(h2<<1)+(h2<<4)+(h2<<7)+(h2<<8)+(h2<<24);}
 return url.hostname+'-'+(h.toString(16).padStart(8,'0')+(h2>>>0).toString(16).padStart(8,'0')).slice(0,12);
}
function fixedDisplay(req,res){
 const port=req.socket.localPort;
 const file=fixedDir+'/'+port+'.json';
 const reply=(status,data)=>{res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(data));};
 if(port<8091||port>8098)return reply(404,{});
 const read=()=>fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):null;
 if(req.method==='GET'){try{return reply(200,{config:read(),cmsId:cmsId(cms)});}catch{return reply(500,{});}}
 if(req.method!=='POST')return reply(405,{});
 // Reject cross-origin writes, including simple form submissions.
 if(req.headers.origin!==('http://'+req.headers.host)||!/^application\/json(?:;|$)/i.test(req.headers['content-type']||''))return reply(403,{});
 let body='';req.setEncoding('utf8');
 req.on('data',chunk=>{body+=chunk;if(body.length>65536)req.destroy();});
 req.on('end',()=>{try{
 const input=JSON.parse(body);
 const fields=['cmsUrl','cmsKey','displayName','hardwareKey','xmrChannel','xmrPubKey','xmrPrivKey'];
 const next=Object.fromEntries(fields.map(k=>[k,input[k]]));
 if(fields.some(k=>typeof next[k]!=='string'||!next[k]||next[k].length>8192)||new URL(next.cmsUrl).origin!==cms.origin)return reply(400,{});
 next.cmsUrl=cms.origin;
 const old=read();
 if(old){if(fields.some(k=>old[k]!==next[k]))return reply(409,{});return reply(200,{ok:true});}
 fs.writeFileSync(file+'.tmp',JSON.stringify(next),{mode:0o600});
 fs.renameSync(file+'.tmp',file);
 return reply(200,{ok:true});
 }catch{return reply(400,{});}});
}

const handler=(req,res)=>{
 const u=new URL(req.url,'http://localhost');
 res.setHeader('Content-Security-Policy',"frame-ancestors 'self' "+origins.join(' '));
 const p=u.pathname;
 if(p==='/fixed-display')return fixedDisplay(req,res);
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
