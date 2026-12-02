from pathlib import Path
p = Path('/src/packages/proxy/src/proxy.js')
s = p.read_text()
needle = "const fullUrl = directUrl || \`${cmsUrl}${cmsPath}\`;"
needle = needle.replace('\\`','`')
assert s.count(needle) == 1
s = s.replace(needle, "if (!directUrl) return res.status(404).end();\n    const fullUrl = directUrl;")
needle = "const headers = { 'User-Agent': \`XiboPlayer/${appVersion}\` };".replace('\\`','`')
assert s.count(needle) >= 1
# Only change cacheThrough's headers.
start = s.index('const fullUrl = directUrl;')
a,b = s[:start],s[start:]
b = b.replace(needle, needle + "\n    if (req.headers['x-local-cms-host']) headers['Host'] = req.headers['x-local-cms-host'];",1)
b = b.replace('fetch(fullUrl, { headers, signal:', "fetch(fullUrl, { headers, redirect: 'error', signal:",1)
p.write_text(a+b)
