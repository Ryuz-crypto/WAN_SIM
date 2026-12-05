"""Mide el caudal TCP de un sentido entre el host y el espacio de nombres de prueba.

`sink` cuenta los bytes recibidos en una ventana fija que empieza 0.5 s después del
primer byte, para medir el régimen estable y no el llenado de colas. `source` envía
datos hasta que el receptor cierra la conexión o se agota su plazo.
"""
from __future__ import annotations

import json
import socket
import sys
import time

CHUNK = b"\0" * 65536


def sink(bind: str, port: int, window: float) -> None:
    with socket.create_server((bind, port)) as server:
        server.settimeout(20)
        connection, _ = server.accept()
        with connection:
            connection.settimeout(10)
            first = None
            counted = 0
            while True:
                data = connection.recv(65536)
                if not data:
                    break
                now = time.monotonic()
                first = first or now
                if now - first >= 0.5:
                    counted += len(data)
                if now - first >= 0.5 + window:
                    break
    print(json.dumps({"kbit_per_second": counted * 8 / 1000 / window}))


def source(host: str, port: int, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            connection = socket.create_connection((host, port), timeout=2)
            break
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)
    with connection:
        connection.settimeout(2)
        try:
            while time.monotonic() < deadline:
                connection.sendall(CHUNK)
        except OSError:
            pass  # El receptor cerró al terminar su ventana.


if __name__ == "__main__":
    role, address, port, value = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
    (sink if role == "sink" else source)(address, port, value)
