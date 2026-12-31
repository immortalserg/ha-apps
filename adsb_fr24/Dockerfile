ARG ULTRAFEEDER_TAG=latest
ARG FR24_TAG=latest

FROM ghcr.io/sdr-enthusiasts/docker-flightradar24:${FR24_TAG} AS fr24

FROM ghcr.io/sdr-enthusiasts/docker-adsb-ultrafeeder:${ULTRAFEEDER_TAG}

COPY --from=fr24 /usr/bin/fr24feed /usr/local/bin/fr24feed
COPY rootfs/ /

# - fr24feed вызывает journalctl со страницы статуса, без заглушки он падает
# - /var/globe_history у нас ссылка в /data, а find без "/" на конце по ссылке не идёт
RUN apt-get update -q \
    && apt-get install -y -q --no-install-recommends python3-paho-mqtt \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/true /command/journalctl \
    && sed -i 's|find /var/globe_history -|find /var/globe_history/ -|' \
        /etc/s6-overlay/scripts/cleanup_globe_history \
    && chmod +x /usr/local/bin/ha-* /etc/s6-overlay/scripts/ha-* \
        /etc/s6-overlay/s6-rc.d/fr24feed/run /etc/s6-overlay/s6-rc.d/fr24feed/finish \
        /etc/s6-overlay/s6-rc.d/ha-mqtt/run /etc/s6-overlay/s6-rc.d/ha-mqtt/finish

HEALTHCHECK --start-period=600s --interval=600s CMD ["/usr/local/bin/ha-healthcheck"]

ENTRYPOINT ["/usr/local/bin/ha-entrypoint"]
