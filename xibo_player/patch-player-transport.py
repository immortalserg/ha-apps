from pathlib import Path
for name in ("xmds-client.js", "rest-client.js"):
    p = Path("/src/packages/xmds/src") / name
    s = p.read_text()
    old = "window.location.hostname === 'localhost'"
    assert old in s, name
    p.write_text(s.replace(old, "window.location.pathname.startsWith('/player/') || window.location.hostname === 'localhost'"))

# This add-on runs in a browser, not in an Electron parent shell.
p = Path("/src/packages/pwa/setup.html")
s = p.read_text()
old = "window.electronAPI || window.parent?.electronAPI"
assert old in s
p.write_text(s.replace(old, "window.electronAPI"))
