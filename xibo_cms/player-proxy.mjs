// Restricted same-origin adapter for the upstream AGPL XiboPlayer proxy.
import { createProxyApp } from './packages/proxy/src/index.js';
import http from 'node:http';
const cms = 'http://127.0.0.1';
const app = createProxyApp({pwaPath:'/var/www/cms/web/player/pwa', dataDir:'/data/xibo/player-cache', pwaConfig:{cmsUrl:cms}, appVersion:'0.2.7'});
http.createServer((req,res)=>{
  const path = new URL(req.url,cms).pathname;
  if (!( /^\/player\/api\/v2\/(layouts|media|widgets|dependencies)\//.test(path) || path.startsWith('/store/') || path === '/system/lan-ip')) {
    res.writeHead(404); return res.end();
  }
  // Never allow the cache proxy to fetch arbitrary hosts.
  delete req.headers['x-local-cms-host'];
  const direct = req.headers['x-cms-download-url'];
  if (direct) {
    try {
      const url = new URL(direct);
      const host = new URL('http://' + req.headers.host);
      if (url.protocol !== 'http:' || url.host !== host.host || url.username || url.password || url.pathname !== '/xmds.php' || !url.searchParams.has('file')) throw Error();
      req.headers['x-cms-download-url'] = cms + url.pathname + url.search;
      req.headers['x-local-cms-host'] = url.host;
    } catch { res.writeHead(403); return res.end(); }
  }
  app(req,res);
}).listen(8765,'127.0.0.1');
