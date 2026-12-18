FROM python:3.13-alpine
LABEL io.hass.type="app" io.hass.version="0.1.3" io.hass.arch="amd64|aarch64"
RUN apk add --no-cache git
COPY setup.py /setup.py
RUN python3 -m py_compile /setup.py
ENTRYPOINT ["python3", "/setup.py"]
CMD []
