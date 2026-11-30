#!/usr/bin/env bash
# Persistencia al arranque: bridges L2 (cuando existen) y estado tc/netem
# en cualquier topología, vía wansim-l2-persist.service.

# SECCIÓN 5.1: Persistencia de Bridges L2 y estado Netem
# ------------------------------------------------------
configure_boot_persistence() {
    if [ -z "${BRIDGE_PAIRS_CSV:-}" ]; then
        log_message "INFO" "Sin pares Bridge (topología ${TOPOLOGY_MODE:-nat}); la persistencia reaplicará solo el estado tc/netem."
    fi

    log_message "INFO" "Configurando persistencia systemd para bridges L2, enlaces físicos y estado tc/netem..."

    sudo mkdir -p "$(dirname "$PERSIST_SCRIPT")" >/dev/null 2>&1 || true
    if [ ! -f "$NETEM_STATE_FILE" ]; then
        echo '{}' | sudo tee "$NETEM_STATE_FILE" >/dev/null
        sudo chmod 664 "$NETEM_STATE_FILE" >/dev/null 2>&1 || true
        sudo chown "$CURRENT_USER:$CURRENT_USER" "$NETEM_STATE_FILE" >/dev/null 2>&1 || true
    fi

    sudo tee "$PERSIST_SCRIPT" >/dev/null <<'PERSIST_EOF'
#!/bin/bash
set -euo pipefail

BRIDGE_PAIRS_CSV="__BRIDGE_PAIRS_CSV__"
NETEM_STATE_FILE="__NETEM_STATE_FILE__"
LOG_FILE="/var/log/wansim-persist.log"

echo "[$(date '+%F %T')] Iniciando persistencia L2 WAN Simulator" >> "$LOG_FILE"

sleep 8

# Deshacer bridges WAN Simulator previos sin tocar bridges ajenos.
for br in $(ip -o link show type bridge 2>/dev/null | awk -F': ' '{print $2}' | cut -d'@' -f1 | grep '^br_wan' || true); do
    echo "[$(date '+%F %T')] Eliminando bridge previo $br" >> "$LOG_FILE"
    for port in $(bridge link 2>/dev/null | awk -v br="$br" '$0 ~ "master "br {print $2}' | sed 's/://'); do
        ip link set "$port" nomaster 2>/dev/null || true
    done
    ip link set "$br" down 2>/dev/null || true
    ip link delete "$br" type bridge 2>/dev/null || true
done

IFS=';' read -r -a PAIRS <<< "$BRIDGE_PAIRS_CSV"
for pair in "${PAIRS[@]}"; do
    [ -z "$pair" ] && continue
    IFS=':' read -r br in_if out_if <<< "$pair"
    [ -n "${br:-}" ] && [ -n "${in_if:-}" ] && [ -n "${out_if:-}" ] || continue

    echo "[$(date '+%F %T')] Recreando $br entrada=$in_if salida=$out_if" >> "$LOG_FILE"

    for iface in "$in_if" "$out_if"; do
        if ip link show "$iface" >/dev/null 2>&1; then
            tc qdisc del dev "$iface" root 2>/dev/null || true
            ip link set "$iface" nomaster 2>/dev/null || true
            ip link set "$iface" up 2>/dev/null || true
        else
            echo "[$(date '+%F %T')] WARN: interfaz $iface no existe" >> "$LOG_FILE"
        fi
    done

    ip link add name "$br" type bridge 2>/dev/null || true
    ip link set "$in_if" master "$br" 2>/dev/null || true
    ip link set "$out_if" master "$br" 2>/dev/null || true
    ip link set "$br" up 2>/dev/null || true
    ip link set "$in_if" up 2>/dev/null || true
    ip link set "$out_if" up 2>/dev/null || true
done

# Reaplicar el último estado tc/netem guardado por Flask o Telegram.
if [ -s "$NETEM_STATE_FILE" ]; then
    python3 - "$NETEM_STATE_FILE" <<'PY' | while IFS= read -r cmd; do
import json, re, sys
path=sys.argv[1]
try:
    data=json.load(open(path, 'r', encoding='utf-8'))
except Exception:
    data={}

def num(v):
    try:
        f=float(v)
    except Exception:
        f=0.0
    if f.is_integer():
        return str(int(f))
    return (f'{f:.3f}').rstrip('0').rstrip('.')

for iface, st in data.items():
    if not re.match(r'^[A-Za-z0-9_.:@-]+$', iface or ''):
        continue
    d=float(st.get('delay',0) or 0)
    j=float(st.get('jitter',0) or 0)
    l=float(st.get('loss',0) or 0)
    if d == 0 and j == 0 and l == 0:
        print(f'tc qdisc del dev {iface} root 2>/dev/null || true')
        continue
    parts=[]
    if d > 0 or j > 0:
        parts.append(f'delay {num(d)}ms')
        if j > 0:
            parts.append(f'{num(j)}ms')
    if l > 0:
        parts.append(f'loss {num(l)}%')
    print(f'tc qdisc replace dev {iface} root netem ' + ' '.join(parts))
PY
        echo "[$(date '+%F %T')] Ejecutando: $cmd" >> "$LOG_FILE"
        eval "$cmd" >> "$LOG_FILE" 2>&1 || true
    done
fi

echo "[$(date '+%F %T')] Persistencia L2 completada" >> "$LOG_FILE"
exit 0
PERSIST_EOF

    sudo sed -i "s|__BRIDGE_PAIRS_CSV__|$BRIDGE_PAIRS_CSV|g" "$PERSIST_SCRIPT"
    sudo sed -i "s|__NETEM_STATE_FILE__|$NETEM_STATE_FILE|g" "$PERSIST_SCRIPT"
    sudo chmod 755 "$PERSIST_SCRIPT"

    sudo tee "$PERSIST_SERVICE" >/dev/null <<EOF
[Unit]
Description=Ryuz WAN Simulator Persistence (bridges L2 + netem)
After=network-online.target
Wants=network-online.target
Before=wansim.service

[Service]
Type=oneshot
ExecStart=$PERSIST_SCRIPT
RemainAfterExit=yes
TimeoutStartSec=60

[Install]
WantedBy=multi-user.target
EOF

    sudo systemctl daemon-reload
    sudo systemctl enable wansim-l2-persist.service >/dev/null 2>&1
    sudo systemctl restart wansim-l2-persist.service
    log_message "OK" "Persistencia al arranque configurada (topología ${TOPOLOGY_MODE:-nat}). Servicio: wansim-l2-persist.service. Estado netem: $NETEM_STATE_FILE"
}

