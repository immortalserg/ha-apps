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

# Fixed-port identity is restored before the PWA or setup modules execute.
bootstrap = """<script>
(function(){
 if (!/^809[1-8]$/.test(location.port)) return;
 var xhr = new XMLHttpRequest();
 xhr.open('GET','/fixed-display',false); xhr.send();
 if(xhr.status!==200) throw new Error('Fixed display configuration unavailable');
 var state=JSON.parse(xhr.responseText);
 if(state.config){
   var c=state.config, g={}, scoped={};
   for(var k in c) (['hardwareKey','xmrPubKey','xmrPrivKey'].includes(k)?g:scoped)[k]=c[k];
   localStorage.setItem('xibo_global',JSON.stringify(g));
   localStorage.setItem('xibo_cms:'+state.cmsId,JSON.stringify(scoped));
   localStorage.setItem('xibo_active_cms',state.cmsId);
   localStorage.setItem('xibo_config',JSON.stringify(c));
 }
 window.__fixedXiboDisplay=true;
})();
</script>"""
for name in ("index.html","setup.html"):
    p=Path("/src/packages/pwa")/name
    s=p.read_text()
    assert "<head>" in s, name
    p.write_text(s.replace("<head>","<head>"+bootstrap,1))
p=Path("/src/packages/utils/src/config.js")
s=p.read_text()
old="    localStorage.setItem('xibo_config', JSON.stringify(data));"
assert old in s
s=s.replace(old,old+"""
    if (typeof window !== 'undefined' && window.__fixedXiboDisplay && data.cmsUrl && data.cmsKey && data.displayName && data.hardwareKey && data.xmrPubKey && data.xmrPrivKey) {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/fixed-display', false);
      xhr.setRequestHeader('Content-Type', 'application/json');
      xhr.send(JSON.stringify(data));
      if (xhr.status !== 200) throw new Error('Fixed display identity conflict or persistence failure');
    }
""")
old="    if (!this._fromEnv) {"
assert old in s
s=s.replace(old,"    if (!this._fromEnv && !(typeof window !== 'undefined' && window.__fixedXiboDisplay)) {",1)
# Adopt an already configured browser on first load, before contacting CMS.
old="    this.data = this.load();"
assert old in s
s=s.replace(old,old+"""
    if (typeof window !== 'undefined' && window.__fixedXiboDisplay) this.save();
""",1)
p.write_text(s)
