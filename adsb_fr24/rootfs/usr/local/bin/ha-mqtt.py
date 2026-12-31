#!/usr/bin/env python3
"""Публикует состояние приёмника в Home Assistant через MQTT Discovery."""

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request

import paho.mqtt.client as mqtt

API = os.environ.get("SUPERVISOR_URL", "http://supervisor")
TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
AIRCRAFT = os.environ.get("AIRCRAFT_JSON", "/run/readsb/aircraft.json")
FR24_STATUS = os.environ.get("FR24_STATUS", "/dev/shm/decoder.txt")
FR24_ENABLED = bool(os.environ.get("FR24KEY"))
INTERVAL = int(os.environ.get("HA_MQTT_INTERVAL", "15"))

NODE = "adsb_fr24"
STATE = f"{NODE}/state"
NEAREST = f"{NODE}/nearest"
AVAILABILITY = f"{NODE}/availability"
DISCOVERY = f"homeassistant/device/{NODE}/config"
KM_PER_NM = 1.852


def broker():
    """Параметры брокера от Supervisor или None, если брокера нет."""
    request = urllib.request.Request(
        f"{API}/services/mqtt", headers={"Authorization": f"Bearer {TOKEN}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.load(response).get("data") or {}
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return data if data.get("host") else None


def discovery():
    def sensor(name, key, icon, **extra):
        return {
            "p": "sensor",
            "name": name,
            "unique_id": f"{NODE}_{key}",
            "value_template": f"{{{{ value_json.{key} }}}}",
            "state_class": "measurement",
            "icon": icon,
            **extra,
        }

    components = {
        "aircraft": sensor("Самолёты", "aircraft", "mdi:airplane"),
        "with_position": sensor(
            "Самолёты с координатами", "with_position", "mdi:airplane-marker"
        ),
        "messages": sensor(
            "Сообщения", "messages", "mdi:radio-tower", unit_of_measurement="msg/s"
        ),
        "max_range": sensor(
            "Дальность приёма",
            "max_range",
            "mdi:signal-distance-variant",
            unit_of_measurement="km",
            device_class="distance",
        ),
        "nearest": sensor(
            "Ближайший самолёт",
            "nearest",
            "mdi:map-marker-distance",
            unit_of_measurement="km",
            device_class="distance",
            json_attributes_topic=NEAREST,
        ),
    }
    if FR24_ENABLED:
        components["fr24"] = {
            "p": "binary_sensor",
            "name": "Связь с Flightradar24",
            "unique_id": f"{NODE}_fr24",
            "device_class": "connectivity",
            "value_template": "{{ 'ON' if value_json.fr24 else 'OFF' }}",
        }
    else:
        # Пустой компонент убирает датчик, созданный раньше
        components["fr24"] = {"p": "binary_sensor"}
    return {
        "dev": {"ids": [NODE], "name": "ADS-B", "mf": "readsb / fr24feed"},
        "o": {"name": "ADS-B + Flightradar24"},
        "availability_topic": AVAILABILITY,
        "state_topic": STATE,
        "cmps": components,
    }


def summarize(data, previous):
    """Сводка по aircraft.json. previous = (now, messages) прошлого замера."""
    fresh = [a for a in data.get("aircraft", []) if a.get("seen", 999) < 60]
    located = [a for a in fresh if a.get("lat") is not None and a.get("seen_pos", 999) < 60]
    ranged = [a for a in located if a.get("r_dst") is not None]
    # Позиции MLAT и TIS-B приняты не нашей антенной
    direct = [
        a for a in ranged
        if not a.get("mlat") and not a.get("tisb")
        and str(a.get("type", "adsb_icao")).startswith("adsb")
    ]

    rate = None
    current = (data.get("now", 0), data.get("messages", 0))
    if previous and current[0] > previous[0] and current[1] >= previous[1]:
        rate = round((current[1] - previous[1]) / (current[0] - previous[0]), 1)

    nearest = min(ranged, key=lambda a: a["r_dst"], default=None)
    state = {
        "aircraft": len(fresh),
        "with_position": len(located),
        "messages": rate,
        "max_range": round(max((a["r_dst"] for a in direct), default=0) * KM_PER_NM, 1),
        "nearest": round(nearest["r_dst"] * KM_PER_NM, 1) if nearest else None,
    }
    attributes = {}
    if nearest:
        attributes = {
            "callsign": (nearest.get("flight") or "").strip() or None,
            "icao": nearest.get("hex"),
            "registration": nearest.get("r"),
            "aircraft_type": nearest.get("t"),
            "altitude_ft": nearest.get("alt_baro"),
            "speed_kt": nearest.get("gs"),
            "track": nearest.get("track"),
            "bearing": nearest.get("r_dir"),
            "latitude": nearest.get("lat"),
            "longitude": nearest.get("lon"),
        }
    return state, attributes, current


def fr24_connected():
    try:
        with open(FR24_STATUS, encoding="utf-8", errors="replace") as file:
            return any(
                line.strip().replace('"', "") == "feed_status=connected" for line in file
            )
    except OSError:
        return False


def make_client():
    if hasattr(mqtt, "CallbackAPIVersion"):  # paho-mqtt 2.x
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=NODE)
    return mqtt.Client(client_id=NODE)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    warned = False
    while (config := broker()) is None:
        if not warned:
            print("MQTT-брокер в Home Assistant не найден, проверяю раз в минуту")
            warned = True
        time.sleep(60)

    client = make_client()
    if config.get("username"):
        client.username_pw_set(config["username"], config.get("password"))
    if config.get("ssl"):
        client.tls_set()
    client.will_set(AVAILABILITY, "offline", retain=True)

    def announce(*_):
        client.publish(DISCOVERY, json.dumps(discovery(), ensure_ascii=False), retain=True)

    def on_connect(_client, _userdata, _flags, code, *_):
        if code != 0:
            print(f"Брокер отказал в подключении: {code}")
            return
        print(f"Подключено к MQTT {config['host']}:{config['port']}")
        client.subscribe("homeassistant/status")
        announce()

    client.on_connect = on_connect
    client.on_message = lambda _c, _u, message: (
        announce() if message.payload == b"online" else None
    )
    client.connect_async(config["host"], int(config["port"]), keepalive=60)
    client.loop_start()

    previous = None
    try:
        while True:
            online = False
            try:
                with open(AIRCRAFT, encoding="utf-8") as file:
                    data = json.load(file)
                online = time.time() - data.get("now", 0) < 60
            except (OSError, ValueError):
                pass
            if online:
                state, attributes, previous = summarize(data, previous)
                state["fr24"] = fr24_connected()
                client.publish(STATE, json.dumps(state))
                client.publish(NEAREST, json.dumps(attributes, ensure_ascii=False))
            client.publish(AVAILABILITY, "online" if online else "offline", retain=True)
            time.sleep(INTERVAL)
    finally:
        client.publish(AVAILABILITY, "offline", retain=True).wait_for_publish(2)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
