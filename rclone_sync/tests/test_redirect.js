'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const redirects = require('../web/redirect.js');
const page = 'http://192.168.1.50:8123/api/hassio_ingress/current-token/';
const path = '/api/hassio_ingress/current-token/oauth-callback';
test('Tailscale domain preserves the active Ingress path', () => {
    assert.equal(redirects.normalize('https://home.tailnet.ts.net', page), 'https://home.tailnet.ts.net' + path);
    assert.equal(redirects.normalize('home.tailnet.ts.net', page), 'https://home.tailnet.ts.net' + path);
});
test('full callback is editable and retains explicit path', () => {
    const full = 'https://home.tailnet.ts.net/api/hassio_ingress/other-token/oauth-callback';
    assert.equal(redirects.normalize(full, page), full);
});
test('preferred domain uses the new Ingress token', () => {
    assert.equal(redirects.preferred(page.replace('current-token','new-token'),'https://home.tailnet.ts.net'), 'https://home.tailnet.ts.net'+path.replace('current-token','new-token'));
});
test('Google invalid redirect addresses are rejected', () => {
    for(const url of ['http://home.tailnet.ts.net','https://192.168.1.50','https://[fd00::1]','https://host','https://home.tailnet.ts.net/?open=1','https://user:pass@home.tailnet.ts.net','https://home.tailnet.ts.net/wrong-path']) assert.throws(()=>redirects.normalize(url,page),url);
    assert.equal(redirects.normalize('http://127.0.0.1:8123',page),'http://127.0.0.1:8123'+path);
});
