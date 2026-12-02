#!/usr/bin/env python3
"""Add an HTTP-compatible RSA implementation to the pinned AGPL player."""
from pathlib import Path

p = Path("/src/packages/crypto/src/rsa.js")
s = p.read_text()
needle = "export async function generateRsaKeyPair() {"
assert s.count(needle) == 1
s = "import forge from 'node-forge';\n" + s.replace(needle, needle + """
  if (!globalThis.crypto?.subtle) {
    // Use browser CSPRNG even on HTTP; never fall back to Math.random.
    if (!globalThis.crypto?.getRandomValues) throw new Error('Secure randomness unavailable');
    const prng = forge.random.createInstance();
    prng.seedFileSync = count => {
      const bytes = new Uint8Array(count);
      for (let i = 0; i < count; i += 65536) {
        globalThis.crypto.getRandomValues(bytes.subarray(i, i + 65536));
      }
      return forge.util.binary.raw.encode(bytes);
    };
    prng.seedFile = (count, callback) => {
      try { callback(null, prng.seedFileSync(count)); }
      catch (error) { callback(error); }
    };
    const pair = forge.pki.rsa.generateKeyPair({bits: 1024, e: 65537, prng});
    return {
      publicKeyPem: forge.pki.publicKeyToPem(pair.publicKey).replace(/\\r\\n/g, '\\n').trim(),
      privateKeyPem: forge.pki.privateKeyInfoToPem(
        forge.pki.wrapRsaPrivateKey(forge.pki.privateKeyToAsn1(pair.privateKey))
      ).replace(/\\r\\n/g, '\\n').trim(),
    };
  }
""")
p.write_text(s)
