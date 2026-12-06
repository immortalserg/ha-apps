# LTEngine (experimental)

CPU-only amd64 Home Assistant add-on. Upstream LTEngine AGPL-3.0 source pinned at dc95a4d7e7e5531b1fdaa59528121afcffb8b3f0; build adds Luxembourgish (lb) to the explicit language list. Source and modification are in this repository's Dockerfile. Language listing does not establish model quality. Automatic detection of Luxembourgish is not supported by this patch.

Default Gemma3 4B downloads on first launch into persistent /data/models. Alternatively place a compatible instruction/chat GGUF in /share/ltengine and set model_file to its filename. Check model license and prompt compatibility before use. CPU build and inference have not yet been tested. LAN port 5001; do not expose publicly. API key optional; upstream web UI may not support configured keys.

GET /languages, POST /translate with JSON q, source, target, format. Test en to lb manually before connecting to production. Existing LibreTranslate is unchanged. Gateway and GPU support are future work.
