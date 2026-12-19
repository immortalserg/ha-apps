FROM ghcr.io/immortalserg/finworkspace:1.8.0

LABEL io.hass.type="app" \
      io.hass.version="1.1.10" \
      io.hass.arch="amd64|aarch64" \
      org.opencontainers.image.source="https://github.com/immortalserg/ha-apps"

COPY run.py /app/ha-run.py
CMD ["python", "/app/ha-run.py"]
