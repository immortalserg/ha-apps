# Home Assistant wrapper around the pinned upstream Xibo CMS image.
# External MySQL and XMR are required. No nested Docker is used.
FROM ghcr.io/xibosignage/xibo-cms:2026.11.88

LABEL io.hass.type="app" \
      io.hass.version="0.1.0" \
      io.hass.arch="amd64" \
      org.opencontainers.image.source="https://github.com/immortalserg/ha-apps"

# Persist all official upstream VOLUME paths under the Supervisor /data volume.
# Remove volume paths from this layer before replacing them with persistent symlinks.
RUN mkdir -p /data/xibo && \
    rm -rf /var/www/cms/library /var/www/cms/custom /var/www/backup \
           /var/www/cms/web/userscripts /var/www/cms/ca-certs && \
    ln -s /data/xibo/library /var/www/cms/library && \
    ln -s /data/xibo/custom /var/www/cms/custom && \
    ln -s /data/xibo/backup /var/www/backup && \
    ln -s /data/xibo/userscripts /var/www/cms/web/userscripts && \
    ln -s /data/xibo/ca-certs /var/www/cms/ca-certs

COPY run.py /usr/local/bin/ha-xibo-run.py
CMD ["python3", "/usr/local/bin/ha-xibo-run.py"]
