#!/usr/bin/env bash
# Network primitives used by the compatible V1 entrypoint.

# Consulta la dirección IPv4 asignada a la interfaz.
iface_private_ip() {
    local iface="$1"
    ip -o -4 addr show "$iface" 2>/dev/null | awk '{print $4}' | cut -d'/' -f1 | head -n 1
}

# Normaliza una dirección IPv4 con su longitud de prefijo.
normalize_ipv4_cidr() {
    local ip_addr="$1"
    local mask="$2"
    python3 - "$ip_addr" "$mask" <<'PYCIDR' 2>/dev/null
import ipaddress, sys
ip_addr=sys.argv[1].strip()
mask=sys.argv[2].strip().lstrip("/")
print(ipaddress.ip_interface(f"{ip_addr}/{mask}").with_prefixlen)
PYCIDR
}

# Comprueba que la entrada represente una dirección IPv4 válida.
valid_ipv4() {
    python3 - "$1" <<'PYIP' >/dev/null 2>&1
import ipaddress, sys
ipaddress.ip_address(sys.argv[1].strip())
PYIP
}

# Detecta solapamientos entre la red WAN y las subredes LAN previstas.
wan_cidr_overlaps_lan_range() {
    local wan_cidr="$1"
    local segment_prefix="$2"
    local base_octet="$3"
    local vlan_count="$4"
    python3 - "$wan_cidr" "$segment_prefix" "$base_octet" "$vlan_count" <<'PYOVERLAP' >/dev/null 2>&1
import ipaddress, sys
wan=ipaddress.ip_interface(sys.argv[1]).network
prefix=sys.argv[2]
base=int(sys.argv[3])
count=int(sys.argv[4])
for octet in range(base, base+count):
    if wan.overlaps(ipaddress.ip_network(f"{prefix}.{octet}.0/24")):
        raise SystemExit(1)
PYOVERLAP
}

# Configura la dirección WAN con DHCP o con los parámetros estáticos elegidos.
configure_wan_addressing() {
    local iface="$1"
    local mode="$2"
    local cidr="$3"
    local gateway="$4"
    local link_idx="${5:-1}"
    local metric=$((200 + link_idx))

    sudo ip link set "$iface" up >/dev/null 2>&1 || true
    if [ "$mode" = "manual" ]; then
        wansim_log "INFO" "Configurando WAN $iface en modo manual: $cidr gateway=$gateway metric=$metric"
        sudo ip addr flush dev "$iface" >/tmp/wansim_wan_ip.log 2>&1 || true
        sudo ip addr add "$cidr" dev "$iface" >/tmp/wansim_wan_ip.log 2>&1 || {
            wansim_log "ERROR" "No se pudo asignar $cidr a $iface: $(cat /tmp/wansim_wan_ip.log)"
            return 1
        }
        sudo ip route replace default via "$gateway" dev "$iface" metric "$metric" >/tmp/wansim_wan_route.log 2>&1 || {
            wansim_log "ERROR" "No se pudo agregar gateway $gateway para $iface: $(cat /tmp/wansim_wan_route.log)"
            return 1
        }
    elif command -v dhclient >/dev/null 2>&1; then
        sudo dhclient -r "$iface" >/dev/null 2>&1 || true
        sudo dhclient "$iface" >/tmp/wansim_wan_dhcp.log 2>&1 || wansim_log "ADVERTENCIA" "No se pudo renovar DHCP en $iface; se conserva el lease actual."
    elif [ -z "$(iface_private_ip "$iface")" ]; then
        wansim_log "ADVERTENCIA" "dhclient no esta disponible y $iface no tiene IPv4. Usa modo manual o instala un cliente DHCP."
    fi
}

# Retira los enlaces VLAN gestionados durante la limpieza.
cleanup_vlan_links() {
    if [ -z "${LAN_IF:-}" ]; then
        return 0
    fi
    local vlan_links=""
    vlan_links=$(ip -o link show 2>/dev/null | awk -F': ' -v parent="$LAN_IF" '$2 ~ ("@" parent "$") {print $2}' | cut -d'@' -f1 || true)
    while IFS= read -r vlan; do
        [ -z "$vlan" ] && continue
        case "$vlan" in
            vlan*|"$LAN_IF".*)
                log_message "INFO" "Eliminando VLAN generada $vlan..."
                sudo tc qdisc del dev "$vlan" root >/dev/null 2>&1 || true
                sudo ip link delete "$vlan" >/dev/null 2>&1 || true
                ;;
        esac
    done <<< "$vlan_links"
}
# Inicia la limpieza tras un fallo y conserva el código de salida original.
cleanup_failed_run() {
    local line="${1:-unknown}"
    local cmd="${2:-unknown}"
    trap - ERR
    set +e
    log_message "ERROR" "Fallo controlado en linea $line durante: $cmd"
    log_message "INFO" "Ejecutando rollback automatico de recursos generados por WAN Simulator..."
    sudo systemctl disable --now wansim.service >/dev/null 2>&1 || true
    sudo systemctl disable --now wansim-l2-persist.service >/dev/null 2>&1 || true
    cleanup_bridges
    cleanup_vlan_links
    sudo rm -f "$SERVICE_FILE" "$PERSIST_SERVICE" "$PERSIST_SCRIPT" >/dev/null 2>&1 || true
    rm -f "$CONFIG_FILE" "$WANSIM_DASHBOARD" "$API_TOKENS" "$NETEM_STATE_FILE" >/dev/null 2>&1 || true
    rm -rf "$PYTHON_VENV" >/dev/null 2>&1 || true
    rm -f /tmp/wansim_dashboard.log /tmp/wansim_service.log /tmp/server.crt /tmp/server.key \
        /tmp/vlan_error.log /tmp/ip_error.log /tmp/iptables_error.log /tmp/tc_error.log \
        /tmp/bridge_error.log >/dev/null 2>&1 || true
    sudo systemctl daemon-reload >/dev/null 2>&1 || true
    log_message "OK" "Rollback completado. Log conservado en $LOGFILE"
    echo "${COLOR_ERROR}La ejecucion fallo y se limpiaron los recursos generados. Revisa $LOGFILE.${COLOR_RESET}"
}
# Rutina robusta para deshacer bridges L2 generados por WAN Simulator
# Desvincula las interfaces y retira los puentes gestionados.
cleanup_bridges() {
    log_message "INFO" "Restaurando bridges L2 generados por WAN Simulator..."
    local bridge_list=""
    bridge_list=$(ip -o link show type bridge 2>/dev/null | awk -F': ' '{print $2}' | cut -d'@' -f1 | grep '^br_wan' || true)
    if [ -z "$bridge_list" ]; then
        log_message "DEBUG" "No se encontraron bridges br_wan* existentes."
        return 0
    fi
    while IFS= read -r br; do
        [ -z "$br" ] && continue
        log_message "INFO" "Deshaciendo bridge $br..."
        local members=""
        members=$(find /sys/class/net/"$br"/brif -maxdepth 1 -mindepth 1 -printf '%f\n' 2>/dev/null || true)
        while IFS= read -r iface; do
            [ -z "$iface" ] && continue
            log_message "INFO" "Liberando interfaz $iface de $br y limpiando qdisc..."
            sudo tc qdisc del dev "$iface" root >/dev/null 2>&1 || true
            sudo ip link set "$iface" nomaster >/dev/null 2>&1 || true
            sudo ip link set "$iface" up >/dev/null 2>&1 || true
        done <<< "$members"
        sudo ip link set "$br" down >/dev/null 2>&1 || true
        sudo ip link delete "$br" type bridge >/dev/null 2>&1 || true
        if ip link show "$br" >/dev/null 2>&1; then
            log_message "ADVERTENCIA" "No se pudo eliminar completamente $br. Verifica con 'ip link show type bridge'."
        else
            log_message "OK" "Bridge $br eliminado y miembros restaurados."
        fi
    done <<< "$bridge_list"
}
# Función de limpieza
# Libera los recursos de red creados para la topología.
cleanup() {
    cleanup_bridges
    log_message "INFO" "Iniciando limpieza de archivos generados..."
    local archivos=("$CONFIG_FILE" "$WANSIM_DASHBOARD" "$API_TOKENS" "$LOGFILE" "$DEBUG_LOG" "/tmp/server.crt" "/tmp/server.key")
    for archivo in "${archivos[@]}"; do
        if [ -f "$archivo" ]; then
            shred -u "$archivo" 2>/dev/null || rm -f "$archivo" 2>/dev/null
            [ ! -f "$archivo" ] && log_message "OK" "Eliminado $archivo" || log_message "ERROR" "No se pudo eliminar $archivo"
        fi
    done
    if [ -f "/tmp/wansim_dashboard.log" ]; then
        if ! sudo rm -f "/tmp/wansim_dashboard.log"; then
            log_message "ERROR" "No se pudo eliminar /tmp/wansim_dashboard.log."
            echo "${COLOR_ERROR}No se pudo eliminar /tmp/wansim_dashboard.log. Revisa permisos con 'ls -l /tmp/wansim_dashboard.log'.${COLOR_RESET}"
        else
            log_message "OK" "Eliminado /tmp/wansim_dashboard.log"
        fi
    fi
    sudo systemctl disable --now wansim-l2-persist.service >/dev/null 2>&1 || true
    sudo rm -f "$PERSIST_SERVICE" "$PERSIST_SCRIPT" "$NETEM_STATE_FILE" 2>/dev/null || true
    sudo rm -f "$SERVICE_FILE" 2>/dev/null && log_message "OK" "Eliminado $SERVICE_FILE" || log_message "ERROR" "No se pudo eliminar $SERVICE_FILE"
    log_message "OK" "Limpieza completada."
    echo "${COLOR_OK}✔ Todos los archivos generados han sido eliminados${COLOR_RESET}"
}
# Función para liberar puertos
# Libera los puertos que necesita el servicio antes de iniciarlo.
free_port() {
    local puertos=(5000 5001 5002)
    for puerto in "${puertos[@]}"; do
        DASHBOARD_PORT=$puerto
        log_message "INFO" "Verificando puerto $DASHBOARD_PORT..."
        local pid
        if command -v ss >/dev/null 2>&1; then
            pid=$(ss -tuln | grep ":$DASHBOARD_PORT" | awk '{print $NF}' | head -n 1)
        elif command -v lsof >/dev/null 2>&1; then
            pid=$(sudo lsof -t -i :$DASHBOARD_PORT 2>/dev/null)
        else
            log_message "ERROR" "No se encontraron ss ni lsof. No se puede verificar el puerto."
            return 1
        fi
        if [ -n "$pid" ]; then
            log_message "INFO" "Puerto $DASHBOARD_PORT en uso por PID $pid. Intentando terminar..."
            sudo kill -15 "$pid" 2>/dev/null
            sleep 1
            if kill -0 "$pid" 2>/dev/null; then
                log_message "ADVERTENCIA" "PID $pid no terminó. Forzando terminación..."
                sudo kill -9 "$pid" 2>/dev/null
                sleep 1
            fi
            if ! ss -tuln | grep -q ":$DASHBOARD_PORT"; then
                log_message "OK" "Puerto $DASHBOARD_PORT liberado."
                return 0
            fi
        else
            log_message "OK" "Puerto $DASHBOARD_PORT está libre."
            return 0
        fi
    done
    log_message "ERROR" "No hay puertos disponibles (5000-5002). Saliendo."
    echo "${COLOR_ERROR}No hay puertos disponibles para el dashboard.${COLOR_RESET}"
    exit 1
}
# Función genérica y robusta para restaurar una interfaz
# Restablece la interfaz para que pueda utilizarse en la nueva topología.
reset_interface() {
    local iface="$1"
    local max_attempts=3
    local attempt=1

    # Registrar estado de AppArmor
    if command -v aa-status >/dev/null 2>&1; then
        aa_status=$(sudo aa-status 2>/dev/null | head -n 1)
        log_message "DEBUG" "Estado de AppArmor: $aa_status"
    fi

    while [ $attempt -le $max_attempts ]; do
        log_message "INFO" "Intento $attempt/$max_attempts: Restaurando interfaz $iface..."
        local changes_made=0
        local errors=0

        # Eliminar VLANs asociadas
        local existing_vlans=$(ip link show | grep "@$iface" | awk '{print $2}' | cut -d':' -f1 | cut -d'@' -f1)
        if [ -n "$existing_vlans" ]; then
            for vlan in $existing_vlans; do
                if ip link show "$vlan" >/dev/null 2>&1; then
                    log_message "INFO" "Eliminando VLAN $vlan en $iface..."
                    sudo ip link delete "$vlan" >/tmp/vlan_error.log 2>&1
                    if [ $? -eq 0 ]; then
                        log_message "OK" "VLAN $vlan eliminada correctamente."
                        changes_made=1
                    else
                        vlan_error=$(cat /tmp/vlan_error.log)
                        log_message "ERROR" "No se pudo eliminar VLAN $vlan. Error: $vlan_error"
                        errors=1
                    fi
                fi
            done
        else
            log_message "DEBUG" "No se encontraron VLANs en $iface."
        fi

        # Limpiar reglas de iptables con manejo robusto de bloqueos
        log_message "INFO" "Limpiando reglas de iptables para $iface..."
        local iptables_cleared=0
        local lock_attempts=3
        local lock_attempt=1
        while [ $lock_attempt -le $lock_attempts ]; do
            if [ -f /run/xtables.lock ]; then
                log_message "INFO" "Archivo de bloqueo /run/xtables.lock encontrado. Intentando liberarlo..."
                if command -v lsof >/dev/null 2>&1; then
                    lock_pid=$(sudo lsof /run/xtables.lock | awk '{print $2}' | tail -n 1)
                    if [ -n "$lock_pid" ]; then
                        log_message "INFO" "Proceso $lock_pid bloqueando /run/xtables.lock. Intentando terminarlo..."
                        sudo kill -15 "$lock_pid" >/dev/null 2>&1
                        sleep 1
                        if kill -0 "$lock_pid" >/dev/null 2>&1; then
                            log_message "WARN" "Proceso $lock_pid no terminó. Forzando terminación..."
                            sudo kill -9 "$lock_pid" >/dev/null 2>&1
                        fi
                    fi
                fi
                sudo rm -f /run/xtables.lock >/dev/null 2>&1
                sleep 1
                if [ -f /run/xtables.lock ]; then
                    log_message "ERROR" "No se pudo liberar /run/xtables.lock en el intento $lock_attempt."
                    lock_attempt=$((lock_attempt + 1))
                    continue
                fi
            fi

            # Verificar si hay reglas para limpiar
            local nat_rules=$(sudo iptables -t nat -S POSTROUTING | grep -v "^-P" || true)
            local filter_rules=$(sudo iptables -S | grep -v "^-P" || true)
            if [ -n "$nat_rules" ] || [ -n "$filter_rules" ]; then
                if sudo iptables -t nat -F POSTROUTING >/tmp/iptables_error.log 2>&1 && sudo iptables -F >/tmp/iptables_error.log 2>&1; then
                    log_message "OK" "Reglas de iptables limpiadas correctamente."
                    changes_made=1
                    iptables_cleared=1
                else
                    iptables_error=$(cat /tmp/iptables_error.log)
                    log_message "ERROR" "Fallo al limpiar reglas de iptables. Error: $iptables_error"
                    errors=1
                fi
            else
                log_message "DEBUG" "No se encontraron reglas de iptables para limpiar."
                iptables_cleared=1
            fi
            break
        done

        if [ $iptables_cleared -eq 0 ]; then
            log_message "WARN" "No se pudieron limpiar las reglas de iptables tras $lock_attempts intentos."
            errors=1
        fi

        # Verificar y activar la interfaz
        if ! ip link show "$iface" | grep -q "UP"; then
            log_message "INFO" "Activando interfaz $iface..."
            sudo ip link set "$iface" up >/dev/null 2>&1
            if [ $? -eq 0 ]; then
                log_message "OK" "Interfaz $iface activada."
                changes_made=1
            else
                log_message "ERROR" "No se pudo activar la interfaz $iface."
                errors=1
            fi
        fi

        # Limpiar configuraciones de tráfico (tc)
        log_message "INFO" "Eliminando configuraciones de tráfico (tc) en $iface..."
        if sudo tc qdisc show dev "$iface" | grep -E "tbf|netem" >/dev/null 2>&1; then
            sudo tc qdisc del dev "$iface" root >/tmp/tc_error.log 2>&1
            if [ $? -eq 0 ]; then
                log_message "OK" "Configuraciones de tráfico eliminadas."
                changes_made=1
            else
                tc_error=$(cat /tmp/tc_error.log)
                log_message "WARN" "No se pudieron eliminar configuraciones de tráfico. Error: $tc_error"
            fi
        else
            log_message "DEBUG" "No se encontraron configuraciones de tráfico configuradas por el usuario (tbf/netem) en $iface."
        fi

        # Verificar estado final
        local remaining_vlans=$(ip link show | grep "@$iface" | awk '{print $2}' | cut -d':' -f1 | cut -d'@' -f1)
        local iptables_nat=$(sudo iptables -t nat -S POSTROUTING | grep -v "^-P" || true)
        local tc_rules=$(sudo tc qdisc show dev "$iface" | grep -E "tbf|netem" | wc -l)

        log_message "DEBUG" "Estado final - VLANs: '$remaining_vlans', iptables NAT: '$iptables_nat', tc_rules: $tc_rules"

        # Salir si la interfaz está limpia
        if [ -z "$remaining_vlans" ] && [ -z "$iptables_nat" ] && [ "$tc_rules" -eq 0 ]; then
            log_message "OK" "Interfaz $iface restaurada completamente en el intento $attempt."
            rm -f /tmp/vlan_error.log /tmp/iptables_error.log /tmp/tc_error.log
            return 0
        fi

        # Reintentar solo si hubo errores críticos o cambios significativos
        if [ $errors -eq 1 ]; then
            log_message "WARN" "Errores detectados en el intento $attempt. Reintentando..."
        elif [ $changes_made -eq 1 ]; then
            log_message "INFO" "Se realizaron cambios significativos. Reintentando para asegurar limpieza completa..."
        else
            log_message "ERROR" "Estado no limpio pero no se hicieron cambios ni hubo errores. Algo está mal configurado."
            errors=1
        fi

        sleep 2
        attempt=$((attempt + 1))
    done

    log_message "ERROR" "No se pudo restaurar la interfaz $iface tras $max_attempts intentos."
    echo "No se pudo restaurar la interfaz $iface. Verifica con 'ip link', 'iptables -t nat -S', 'tc qdisc show dev $iface', 'lsof /run/xtables.lock', y 'aa-status'."
    exit 1
}
# Función para liberar puertos
# Busca y libera el proceso que ocupa el puerto indicado.
free_port_single() {
    local port="$1"
    log_message "INFO" "Verificando puerto $port..."
    local pids=""
    if command -v fuser >/dev/null 2>&1; then
        pids=$(sudo fuser "${port}/tcp" 2>/dev/null || true)
    fi
    if [ -z "$pids" ] && command -v lsof >/dev/null 2>&1; then
        pids=$(sudo lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)
    fi
    if [ -n "$pids" ]; then
        log_message "INFO" "Puerto $port en uso por PID(s): $pids. Intentando terminar..."
        sudo kill -15 $pids 2>/dev/null || true
        sleep 1
        for pid in $pids; do
            if kill -0 "$pid" 2>/dev/null; then sudo kill -9 "$pid" 2>/dev/null || true; fi
        done
        sleep 1
    fi
    if ss -tuln | grep -q ":$port"; then
        log_message "ERROR" "No se pudo liberar el puerto $port."
        exit 1
    fi
    log_message "OK" "Puerto $port liberado o disponible."
}

# Liberar el puerto 5000 al arrancar (igual que en V4)
# Libera el puerto configurado antes de iniciar el panel web.
free_dashboard_port_at_start() {
# Intentar detener cualquier proceso en el puerto 5000
echo "Intentando liberar el puerto 5000..."
for attempt in {1..20}; do
    pid=$(sudo fuser 5000/tcp 2>/dev/null | awk '{print $1}')
    if [ -n "$pid" ]; then
        echo "Terminando proceso $pid en puerto 5000..."
        sudo kill -9 "$pid" 2>/dev/null
        sleep 1
    else
        echo "Puerto 5000 liberado."
        break
    fi
    if [ "$attempt" -eq 20 ]; then
        echo "ERROR: No se pudo liberar el puerto 5000 después de 20 intentos."
        echo "Intenta manualmente con 'sudo fuser -k 5000/tcp'."
        exit 1
    fi
done

}

