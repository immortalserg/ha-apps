/* OAuth redirect URL helpers. Only store the preferred origin; Ingress paths can change. */
(function (root) {
  'use strict';
  function current(pageUrl) {
    return new URL('./oauth-callback', pageUrl);
  }
  function isLoopback(host) {
    return host === 'localhost' || host === '[::1]' || /^127\.(?:\d{1,3}\.){2}\d{1,3}$/.test(host);
  }
  function normalize(value, pageUrl) {
    const callback = current(pageUrl);
    const raw = String(value || '').trim();
    if (!raw) throw new Error('Укажите HTTPS-адрес Home Assistant.');
    const input = /^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : 'https://' + raw;
    let uri;
    try { uri = new URL(input); }
    catch { throw new Error('Некорректный Redirect URI.'); }
    const host = uri.hostname;
    const loopback = isLoopback(host);
    const rawAddress = /^\d+(?:\.\d+){3}$/.test(host) || host.startsWith('[');
    if (uri.username || uri.password || uri.search || uri.hash)
      throw new Error('Redirect URI не должен содержать логин, пароль, параметры или фрагмент.');
    if (uri.protocol !== 'https:' && !(uri.protocol === 'http:' && loopback))
      throw new Error('Google требует HTTPS (кроме localhost). Укажите адрес Tailscale или другой HTTPS-домен.');
    if (!loopback && (rawAddress || !host.includes('.')))
      throw new Error('Google не принимает IP-адрес вместо доменного имени. Укажите HTTPS-домен Home Assistant.');
    if (uri.pathname === '/') uri.pathname = callback.pathname;
    if (!uri.pathname.endsWith('/oauth-callback'))
      throw new Error('Путь должен оканчиваться на /oauth-callback. Введите только HTTPS-домен, чтобы добавить путь Ingress автоматически.');
    return uri.href;
  }
  function preferred(pageUrl, origin) {
    if (!origin) return current(pageUrl).href;
    try { return normalize(origin, pageUrl); }
    catch { return current(pageUrl).href; }
  }
  function matchesReturn(value, redirect, state) {
    try {
      const actual = new URL(value), expected = new URL(redirect);
      return actual.origin === expected.origin && actual.pathname === expected.pathname &&
        !actual.username && !actual.password && !actual.hash &&
        actual.searchParams.getAll('state').length === 1 && actual.searchParams.get('state') === state &&
        (actual.searchParams.getAll('code').length === 1 && !!actual.searchParams.get('code') ||
         actual.searchParams.getAll('error').length === 1 && !!actual.searchParams.get('error'));
    } catch { return false; }
  }
  const api = { current, normalize, preferred, matchesReturn };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.RedirectURI = api;
})(globalThis);
