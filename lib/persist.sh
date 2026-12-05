#!/usr/bin/env bash
# Persistencia al arranque: bridges L2 (cuando existen) y estado tc/netem
# en cualquier topología, vía wansim-l2-persist.service.

# SECCIÓN 5.1: Persistencia de Bridges L2 y estado Netem
# ------------------------------------------------------
# Instala los mecanismos que reaplican la configuración al arrancar.
configure_boot_persistence() {
    local bridge_pairs_csv=""
    if [ "${TOPOLOGY_MODE:-nat}" = "bridge" ]; then
        bridge_pairs_csv="${BRIDGE_PAIRS_CSV:-}"
    fi
    if [ -z "$bridge_pairs_csv" ]; then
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
L3_LINKS_CSV="__L3_LINKS_CSV__"
CONFIG_DHCP="__CONFIG_DHCP__"
DHCP_SERVICE="__DHCP_SERVICE__"
NETEM_STATE_FILE="__NETEM_STATE_FILE__"
LOG_FILE="/var/log/wansim-persist.log"

echo "[$(date '+%F %T')] Iniciando persistencia L2 WAN Simulator" >> "$LOG_FILE"

sleep 8

IFS=';' read -r -a PAIRS <<< "$BRIDGE_PAIRS_CSV"
for pair in "${PAIRS[@]}"; do
    [ -z "$pair" ] && continue
    IFS=':' read -r br in_if out_if <<< "$pair"
    [ -n "${br:-}" ] && [ -n "${in_if:-}" ] && [ -n "${out_if:-}" ] || continue

    # Limitar la limpieza a los bridges incluidos en esta configuración.
    if [ -n "$(ip -o link show dev "$br" type bridge 2>/dev/null)" ]; then
        echo "[$(date '+%F %T')] Eliminando bridge previo $br" >> "$LOG_FILE"
        ip link delete "$br" type bridge
    fi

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

# Topología L3/NAT: tras un reinicio se pierden VLAN, direcciones, rutas WAN, ip_forward y las reglas
# NAT del arranque; sin esto el servicio levanta pero el simulador no enruta nada.
if [ -n "$L3_LINKS_CSV" ]; then
    echo "[$(date '+%F %T')] Restaurando topología L3/NAT" >> "$LOG_FILE"
    sysctl -w net.ipv4.ip_forward=1 >> "$LOG_FILE" 2>&1 || true
    IFS=';' read -r -a L3_LINKS <<< "$L3_LINKS_CSV"
    for link in "${L3_LINKS[@]}"; do
        [ -z "$link" ] && continue
        IFS=':' read -r link_idx wan_if lan_if start_vlan base_octet segment wan_mode wan_cidr wan_gw lan_mode link_count <<< "$link"
        lan_mode="${lan_mode:-vlan}"; segment="${segment:-192.168}"; wan_mode="${wan_mode:-dhcp}"
        link_count="${link_count:-1}"
        [ "$lan_mode" = "access" ] && link_count=1
        if ! ip link show "$wan_if" >/dev/null 2>&1 || ! ip link show "$lan_if" >/dev/null 2>&1; then
            echo "[$(date '+%F %T')] WARN: par L3 #$link_idx omitido; falta $wan_if o $lan_if" >> "$LOG_FILE"
            continue
        fi
        ip link set "$wan_if" up 2>/dev/null || true
        ip link set "$lan_if" up 2>/dev/null || true
        if [ "$wan_mode" = "manual" ] && [ -n "$wan_cidr" ] && [ -n "$wan_gw" ]; then
            ip addr replace "$wan_cidr" dev "$wan_if" >> "$LOG_FILE" 2>&1 || true
            ip route replace default via "$wan_gw" dev "$wan_if" metric $((200 + link_idx)) >> "$LOG_FILE" 2>&1 || true
        elif [ -z "$(ip -4 -o addr show dev "$wan_if" scope global 2>/dev/null)" ] && command -v dhclient >/dev/null 2>&1; then
            timeout 40 dhclient "$wan_if" >> "$LOG_FILE" 2>&1 || echo "[$(date '+%F %T')] WARN: DHCP sin lease en $wan_if" >> "$LOG_FILE"
        fi
        for (( i=0; i<link_count; i++ )); do
            octet=$(( base_octet + i ))
            if [ "$lan_mode" = "access" ]; then
                lan_dev="$lan_if"
            else
                lan_dev="v${link_idx}_$(( start_vlan + i ))"
                if ! ip link show "$lan_dev" >/dev/null 2>&1; then
                    ip link add link "$lan_if" name "$lan_dev" type vlan id $(( start_vlan + i )) >> "$LOG_FILE" 2>&1 || {
                        echo "[$(date '+%F %T')] WARN: no se pudo crear $lan_dev" >> "$LOG_FILE"; continue; }
                fi
            fi
            ip addr replace "${segment}.${octet}.1/24" dev "$lan_dev" >> "$LOG_FILE" 2>&1 || true
            ip link set "$lan_dev" up 2>/dev/null || true
            iptables -w 10 -t nat -C POSTROUTING -o "$wan_if" -s "${segment}.${octet}.0/24" -j MASQUERADE 2>/dev/null \
                || iptables -w 10 -t nat -A POSTROUTING -o "$wan_if" -s "${segment}.${octet}.0/24" -j MASQUERADE >> "$LOG_FILE" 2>&1 || true
        done
    done
    if [ "$CONFIG_DHCP" = "s" ] && [ -n "$DHCP_SERVICE" ]; then
        # El servidor DHCP arranca antes que las VLAN y falla sin interfaces: se reinicia con la topología lista.
        systemctl restart "$DHCP_SERVICE" >> "$LOG_FILE" 2>&1 || echo "[$(date '+%F %T')] WARN: no se pudo reiniciar $DHCP_SERVICE" >> "$LOG_FILE"
    fi
fi

# Reaplicar el último estado tc/netem guardado por Flask o Telegram.
if [ -s "$NETEM_STATE_FILE" ]; then
    python3 - "$NETEM_STATE_FILE" <<'PY' | while IFS= read -r cmd; do
import json, re, sys
path=sys.argv[1]
try:
    data=json.load(open(path, 'r', encoding='utf-8'))
except Exception:
    data={}

# Formatea el número para utilizarlo en los parámetros de tc.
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

    local l3_links_csv=""
    if [ "${TOPOLOGY_MODE:-nat}" != "bridge" ]; then
        l3_links_csv="${L3_LINKS_CSV:-}"
    fi
    sudo sed -i "s|__BRIDGE_PAIRS_CSV__|$bridge_pairs_csv|g" "$PERSIST_SCRIPT"
    sudo sed -i "s|__L3_LINKS_CSV__|$l3_links_csv|g" "$PERSIST_SCRIPT"
    sudo sed -i "s|__CONFIG_DHCP__|${CONFIG_DHCP:-n}|g" "$PERSIST_SCRIPT"
    sudo sed -i "s|__DHCP_SERVICE__|${DHCP_SERVICE:-}|g" "$PERSIST_SCRIPT"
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
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
EOF

    sudo systemctl daemon-reload
    sudo systemctl enable wansim-l2-persist.service >/dev/null 2>&1
    sudo systemctl restart wansim-l2-persist.service
    log_message "OK" "Persistencia al arranque configurada (topología ${TOPOLOGY_MODE:-nat}). Servicio: wansim-l2-persist.service. Estado netem: $NETEM_STATE_FILE"
}

