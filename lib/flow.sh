#!/usr/bin/env bash
# Pasos del flujo principal de V1, en el mismo orden que la versión monolítica.

# Comprueba los requisitos del sistema antes de iniciar la configuración.
flow_preflight() {
# SECCIÓN 2: Verificaciones Iniciales y Banner
# -----------------------------------------------
log_message "DEBUG" "Verificando permisos de usuario..."
log_message "INFO" "Verificando permisos de usuario..."

# Asegurar que el script sea ejecutable
if ! chmod +x "$0"; then
    log_message "ERROR" "No se pudo hacer el script ejecutable."
    echo "${COLOR_ERROR}Fallo al establecer permisos ejecutables para $0. Revisa con 'ls -l $0'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Permisos ejecutables establecidos para $0."

if [ "$(id -u)" -eq 0 ]; then
    log_message "ERROR" "Este script no debe ejecutarse como root."
    echo "${COLOR_ERROR}Por favor, ejecuta el script como usuario normal (e.g., axis):${COLOR_RESET}"
    echo "${COLOR_ERROR}  ./$(basename "$0")${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Ejecutando como usuario $CURRENT_USER."
detect_platform
wansim_log "DEBUG" "Módulos compartidos cargados: $(wansim_platform_json)"
set_dependency_list

# Configurar permisos de sudo para el usuario actual
log_message "DEBUG" "Configurando permisos de sudo para $CURRENT_USER..."
SUDOERS_FILE="/etc/sudoers.d/wansim"
SUDOERS_CONTENT="$CURRENT_USER ALL=(ALL) NOPASSWD: /usr/bin/apt-get, /usr/bin/dnf, /usr/bin/yum, /usr/bin/debconf-set-selections, /usr/sbin/tc, /usr/bin/tc, /usr/sbin/ip, /usr/bin/ip, /usr/sbin/iptables, /usr/sbin/iptables-save, /usr/sbin/sysctl, /usr/sbin/dhcpd, /usr/sbin/dhclient, /sbin/dhclient, /usr/bin/systemctl, /usr/bin/systemctl stop unattended-upgrades, /usr/bin/systemctl restart wansim.service, /usr/bin/systemctl restart wansim-l2-persist.service, /usr/bin/systemctl restart isc-dhcp-server, /usr/bin/systemctl restart dhcpd, /usr/bin/systemctl restart iptables, /usr/bin/fuser, /usr/bin/kill, /usr/bin/rm, /usr/sbin/dpkg, /usr/bin/tee, /usr/bin/mv, /usr/bin/chmod, /usr/bin/chown"
if ! sudo -n true 2>/dev/null; then
    log_message "INFO" "Configurando permisos de sudo automáticamente..."
    # Intentar configurar sudoers usando una contraseña temporal o existente
    if ! echo "$SUDOERS_CONTENT" | sudo -S tee "$SUDOERS_FILE" >/dev/null 2>&1; then
        log_message "ERROR" "No se pudo configurar permisos de sudo. Se requiere intervención manual."
        echo "${COLOR_ERROR}Por favor, configura permisos de sudo para $CURRENT_USER en $SUDOERS_FILE con el siguiente contenido:${COLOR_RESET}"
        echo "${COLOR_ERROR}$SUDOERS_CONTENT${COLOR_RESET}"
        echo "${COLOR_ERROR}Usa 'sudo visudo -f $SUDOERS_FILE' para editar.${COLOR_RESET}"
        exit 1
    fi
    sudo chmod 440 "$SUDOERS_FILE"
    log_message "OK" "Permisos de sudo configurados automáticamente."
else
    # Verificar si el archivo sudoers ya existe y tiene el contenido correcto
    if [ -f "$SUDOERS_FILE" ] && grep -Fx "$SUDOERS_CONTENT" "$SUDOERS_FILE" >/dev/null; then
        log_message "OK" "Permisos de sudo ya configurados."
    else
        if ! echo "$SUDOERS_CONTENT" | sudo tee "$SUDOERS_FILE" >/dev/null; then
            log_message "ERROR" "No se pudo actualizar el archivo sudoers $SUDOERS_FILE."
            echo "${COLOR_ERROR}Fallo al configurar permisos de sudo. Revisa con 'sudo visudo -f $SUDOERS_FILE'.${COLOR_RESET}"
            exit 1
        fi
        sudo chmod 440 "$SUDOERS_FILE"
        log_message "OK" "Permisos de sudo actualizados."
    fi
fi

# Actualizar repositorios
log_message "INFO" "Actualizando lista de paquetes del sistema..."
if ! pkg_update; then
    log_message "ERROR" "No se pudo actualizar la lista de paquetes."
    echo "${COLOR_ERROR}No se pudo conectar con los servidores de paquetes. Verifica tu conexión a internet.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Lista de paquetes actualizada."

# Verificar e instalar dependencias del sistema
log_message "DEBUG" "Verificando e instalando dependencias..."
for dep in "${DEPENDENCIES[@]}"; do
    if ! pkg_installed "$dep"; then
        log_message "INFO" "Instalando $dep..."
        # Intentar liberar bloqueos de apt/dpkg
        MAX_WAIT=300  # Máximo 5 minutos
        WAIT_INTERVAL=10
        ELAPSED=0
        BLOCKED=false
        for lock in "${LOCK_FILES[@]}"; do
            if [ -e "$lock" ]; then
                BLOCKED=true
                break
            fi
        done
        if [ "$BLOCKED" = true ]; then
            log_message "INFO" "Se detectó un proceso instalando actualizaciones. Preparando sistema..."
            sudo systemctl stop unattended-upgrades 2>/dev/null || true
            for lock in "${LOCK_FILES[@]}"; do
                if [ -e "$lock" ]; then
                    BLOCKING_PID=$(sudo fuser "$lock" 2>/dev/null | awk '{print $1}')
                    if [ -n "$BLOCKING_PID" ]; then
                        log_message "INFO" "Terminando proceso $BLOCKING_PID que bloquea $lock..."
                        sudo kill -9 "$BLOCKING_PID" 2>/dev/null
                    fi
                    sudo rm -f "$lock"
                fi
            done
            sudo dpkg --configure -a
            if ! pkg_update; then
                log_message "ERROR" "No se pudo actualizar la lista de paquetes tras liberar bloqueos."
                echo "${COLOR_ERROR}Fallo al preparar el sistema. Intenta de nuevo más tarde.${COLOR_RESET}"
                exit 1
            fi
            log_message "OK" "Sistema preparado tras liberar bloqueos."
        fi
        if ! pkg_install "$dep"; then
            log_message "ERROR" "No se pudo instalar $dep."
            echo "${COLOR_ERROR}No se pudo instalar $dep. Verifica tu conexión a internet o intenta de nuevo.${COLOR_RESET}"
            exit 1
        fi
        log_message "OK" "$dep instalado."
    else
        log_message "OK" "$dep ya está instalado."
    fi
done

# Crear runtime Python aislado para evitar PEP 668 / externally-managed-environment.
log_message "DEBUG" "Preparando entorno Python aislado en $PYTHON_VENV..."
mkdir -p "$WANSIM_HOME"
if [ ! -x "$PYTHON_BIN" ]; then
    rm -rf "$PYTHON_VENV"
    if ! python3 -m venv "$PYTHON_VENV"; then
        log_message "ERROR" "No se pudo crear el virtualenv en $PYTHON_VENV."
        echo "${COLOR_ERROR}No se pudo crear el entorno Python. En Debian/Ubuntu instala python3-venv.${COLOR_RESET}"
        exit 1
    fi
fi
if [ ! -x "$PIP_BIN" ]; then
    log_message "ERROR" "pip no está disponible dentro del virtualenv $PYTHON_VENV."
    echo "${COLOR_ERROR}El virtualenv no tiene pip. Revisa python3-venv/python3-pip.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Python aislado listo: $PYTHON_BIN"

log_message "DEBUG" "Instalando dependencias Python dentro del virtualenv..."
"$PIP_BIN" install --upgrade pip setuptools wheel >/tmp/wansim_pip_bootstrap.log 2>&1 || {
    log_message "ERROR" "No se pudo actualizar pip/setuptools/wheel. Detalle: $(cat /tmp/wansim_pip_bootstrap.log)"
    exit 1
}
PYTHON_DEPS=("flask" "requests" "pyOpenSSL")
for dep in "${PYTHON_DEPS[@]}"; do
    log_message "INFO" "Asegurando dependencia Python $dep en virtualenv..."
    "$PIP_BIN" install "$dep" --no-warn-script-location >/tmp/wansim_pip_install.log 2>&1 || {
        log_message "ERROR" "Falló la instalación de $dep en virtualenv. Detalle: $(cat /tmp/wansim_pip_install.log)"
        exit 1
    }
done
log_message "OK" "Dependencias Python base instaladas en $PYTHON_VENV."

# Mostrar banner
log_message "DEBUG" "Iniciando configuración interactiva de Ryuz WAN Simulator..."
clear
cat << EOF
┌═════════════════════════════════════════════════════════════┐
│                                                             │
│  Ryuz WAN Simulator - Versión $WANSIM_VERSION                         │
│  Solución Empresarial para Simulación de Redes WAN          │
│  Créditos: decameru@outlook.com                             │
│  Ejecutando en Linux                                        │
│                                                             │
└═════════════════════════════════════════════════════════════┘
EOF

# Preguntar si se desea eliminar archivos generados previamente
echo "┌─────────────────── Limpieza de Archivos ───────────────────┐"
echo "│ ¿Deseas eliminar archivos generados previamente?           │"
echo "│ (s/n) [predeterminado n]                                  │"
echo "└───────────────────────────────────────────────────────────┘"
read -p "Selecciona: " limpiar
limpiar=${limpiar:-n}
if [[ "$limpiar" =~ ^[sS]$ ]]; then
    cleanup
    echo "${COLOR_OK}✔ Limpieza completada. Continuando con la configuración...${COLOR_RESET}"
fi


}

# Recoge las interfaces, la topología y las opciones elegidas por el operador.
flow_interactive_config() {
# SECCIÓN 4: Configuración Interactiva
# ------------------------------------
log_message "DEBUG" "Iniciando configuración interactiva de Ryuz WAN Simulator..."
echo "${COLOR_CYAN}┌─────────────────── Configuración Interactiva ──────────────┐${COLOR_RESET}"
echo "${COLOR_CYAN}│ Por favor, ingresa los parámetros solicitados a continuación │${COLOR_RESET}"
echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"


    maybe_reuse_existing_config

if [ "$INTERACTIVE" -eq 1 ]; then
    echo "${COLOR_CYAN}┌─────────────────── Topología de Red ───────────────────────┐${COLOR_RESET}"
    echo "${COLOR_CYAN}│ Selecciona la topología de red:                           │${COLOR_RESET}"
    echo "${COLOR_CYAN}│  1) L3 / NAT único (VLANs + DHCP + salida a Internet)     │${COLOR_RESET}"
    echo "${COLOR_CYAN}│  2) Bridge (intervenir interfaces físicas, 1 a 3)         │${COLOR_RESET}"
    echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
    while true; do
        read -p "${COLOR_INFO}[ENTRADA] Opción [1-2, predeterminado 1]: ${COLOR_RESET}" TOPOLOGY
        TOPOLOGY=${TOPOLOGY:-1}
        case "$TOPOLOGY" in
            1) TOPOLOGY_MODE="nat"; break ;;
            2) TOPOLOGY_MODE="bridge"; break ;;
            *) log_message "ERROR" "Opción inválida. Ingresa 1 o 2." ;;
        esac
    done
    echo ""

    echo "${COLOR_CYAN}┌─────────────────── Interfaces de Red ─────────────────────┐${COLOR_RESET}"
    echo "${COLOR_CYAN}│ Interfaces de red disponibles en el sistema local:       │${COLOR_RESET}"
    DEFAULT_IF=$(ip route | awk '/default/ {print $5; exit}')
    VALID_INTERFACES=()
    while IFS= read -r iface; do
        if ip link show "$iface" >/dev/null 2>&1; then
            VALID_INTERFACES+=("$iface")
            IP_ADDR=$(ip -o -4 addr show "$iface" 2>/dev/null | awk '{print $4}' | cut -d'/' -f1 | head -n 1)
            MAC_ADDR=$(cat "/sys/class/net/$iface/address" 2>/dev/null || echo "N/A")
            STATE=$(cat "/sys/class/net/$iface/operstate" 2>/dev/null || echo "unknown")
            if [ -n "$IP_ADDR" ]; then
                echo "${COLOR_GREEN}  - $iface (IP: $IP_ADDR, MAC: $MAC_ADDR, Estado: $STATE)${COLOR_RESET}"
            else
                echo "${COLOR_GREEN}  - $iface (Sin IP, MAC: $MAC_ADDR, Estado: $STATE)${COLOR_RESET}"
            fi
            if [ "$iface" = "$DEFAULT_IF" ]; then
                echo "${COLOR_CYAN}    Salida a Internet detectada${COLOR_RESET}"
            fi
        fi
    done < <(find /sys/class/net -maxdepth 1 -type l -printf '%f\n' | grep -Ev '^(lo|docker.*|br-[a-f0-9]+|veth.*|virbr.*|tun.*|tap.*)$' | sort)
    echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"

    if [ "$TOPOLOGY_MODE" = "bridge" ]; then
        echo "${COLOR_CYAN}┌─────────────────── Modo Bridge L2 ────────────────────────┐${COLOR_RESET}"
        echo "${COLOR_CYAN}│ Define de 1 a 3 bridges. Cada bridge usa 2 interfaces:    │${COLOR_RESET}"
        echo "${COLOR_CYAN}│ una de ENTRADA y una de SALIDA.                           │${COLOR_RESET}"
        echo "${COLOR_CYAN}│ Flask y Telegram controlarán cada puerto físico del par.   │${COLOR_RESET}"
        echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
        while true; do
            read -p "${COLOR_INFO}[ENTRADA] ¿Cuántos bridges L2 deseas crear? [1-3, predeterminado 1]: ${COLOR_RESET}" NUM_BRIDGE_PAIRS
            NUM_BRIDGE_PAIRS=${NUM_BRIDGE_PAIRS:-1}
            if [[ "$NUM_BRIDGE_PAIRS" =~ ^[1-3]$ ]]; then break; else log_message "ERROR" "Ingresa un número válido entre 1 y 3."; fi
        done
        BRIDGE_IN_IFS=(); BRIDGE_OUT_IFS=(); BRIDGE_INTERFACES=()
        for (( idx=1; idx<=NUM_BRIDGE_PAIRS; idx++ )); do
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Bridge #$idx - interfaz de ENTRADA: ${COLOR_RESET}" in_iface
                if [[ -n "$in_iface" && " ${VALID_INTERFACES[*]} " =~ " $in_iface " && ! " ${BRIDGE_INTERFACES[*]} " =~ " $in_iface " ]]; then break; fi
                log_message "ERROR" "Interfaz $in_iface inválida o ya seleccionada."
            done
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Bridge #$idx - interfaz de SALIDA: ${COLOR_RESET}" out_iface
                if [[ -n "$out_iface" && " ${VALID_INTERFACES[*]} " =~ " $out_iface " && "$out_iface" != "$in_iface" && ! " ${BRIDGE_INTERFACES[*]} " =~ " $out_iface " ]]; then break; fi
                log_message "ERROR" "Interfaz $out_iface inválida, duplicada o igual a la entrada."
            done
            BRIDGE_IN_IFS+=("$in_iface"); BRIDGE_OUT_IFS+=("$out_iface"); BRIDGE_INTERFACES+=("$in_iface" "$out_iface")
            in_mac=$(cat "/sys/class/net/$in_iface/address" 2>/dev/null || echo "N/A")
            out_mac=$(cat "/sys/class/net/$out_iface/address" 2>/dev/null || echo "N/A")
            log_message "OK" "Bridge #$idx: entrada=$in_iface/$in_mac salida=$out_iface/$out_mac"
        done
        LAN_IF="${BRIDGE_IN_IFS[0]}"; WAN_IF=""; DEST_IF="${BRIDGE_OUT_IFS[0]}"; CONFIG_TC="s"; CONFIG_DHCP="n"
        NUM_VLANS=0; START_VLAN=0; SEGMENT_PREFIX="192.168"; BASE_OCTET=0
    else
        echo "${COLOR_CYAN}┌─────────────────── Configuración L3 / VLANs ──────────────┐${COLOR_RESET}"
        echo "${COLOR_CYAN}│ En este contexto, cada VLAN representa un enlace simulado │${COLOR_RESET}"
        while true; do
            read -p "${COLOR_INFO}[ENTRADA] ¿Cuántos pares WAN/LAN L3 deseas configurar? [1-2, predeterminado 1]: ${COLOR_RESET}" NUM_L3_LINKS
            NUM_L3_LINKS=${NUM_L3_LINKS:-1}
            if [[ "$NUM_L3_LINKS" =~ ^[1-2]$ ]]; then break; else log_message "ERROR" "Ingresa 1 o 2."; fi
        done
        NUM_VLANS=10
        while true; do
            read -p "${COLOR_INFO}[ENTRADA] ¿Configurar DHCP? (s/n) [predeterminado s]: ${COLOR_RESET}" CONFIG_DHCP
            CONFIG_DHCP=${CONFIG_DHCP:-s}
            if [[ "$CONFIG_DHCP" =~ ^[sSnN]$ ]]; then CONFIG_DHCP=$(echo "$CONFIG_DHCP" | tr '[:upper:]' '[:lower:]'); break; else log_message "ERROR" "Ingresa 's' o 'n'."; fi
        done
        if [ "$CONFIG_DHCP" = "s" ]; then
            echo "${COLOR_CYAN}┌─────────────────── Segmento de Red ────────────────────────┐${COLOR_RESET}"
            echo "${COLOR_CYAN}│  1) 10.254.X.0/24                                        │${COLOR_RESET}"
            echo "${COLOR_CYAN}│  2) 172.16.X.0/24                                        │${COLOR_RESET}"
            echo "${COLOR_CYAN}│  3) 192.168.X.0/24                                       │${COLOR_RESET}"
            echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Opción [1-3, predeterminado 3]: ${COLOR_RESET}" SEGMENT_OPTION
                SEGMENT_OPTION=${SEGMENT_OPTION:-3}
                case "$SEGMENT_OPTION" in 1) SEGMENT_PREFIX="10.254"; break ;; 2) SEGMENT_PREFIX="172.16"; break ;; 3) SEGMENT_PREFIX="192.168"; break ;; *) log_message "ERROR" "Opción inválida. Ingresa 1, 2 o 3." ;; esac
            done
            BASE_OCTET=10
            echo "${COLOR_INFO}El tercer octeto se definira por cada par WAN/LAN para evitar rangos repetidos.${COLOR_RESET}"
        else
            SEGMENT_PREFIX="192.168"
            BASE_OCTET=10
        fi
        L3_LINKS_CSV=""; USED_INTERFACES=""; USED_VLAN_RANGES=""; USED_OCTET_RANGES=""
        next_octet=$BASE_OCTET
        for (( link_idx=1; link_idx<=NUM_L3_LINKS; link_idx++ )); do
            echo "${COLOR_CYAN}--- Par L3 #$link_idx ---${COLOR_RESET}"
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - interfaz WAN: ${COLOR_RESET}" wan_iface
                if [[ -n "$wan_iface" && " ${VALID_INTERFACES[*]} " =~ " $wan_iface " && ! " $USED_INTERFACES " =~ " $wan_iface " ]]; then log_message "OK" "WAN $wan_iface válida."; break; else log_message "ERROR" "WAN inválida o ya seleccionada."; fi
            done
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - interfaz LAN: ${COLOR_RESET}" lan_iface
                if [[ -n "$lan_iface" && " ${VALID_INTERFACES[*]} " =~ " $lan_iface " && "$lan_iface" != "$wan_iface" && ! " $USED_INTERFACES " =~ " $lan_iface " ]]; then log_message "OK" "LAN $lan_iface válida."; break; else log_message "ERROR" "LAN inválida, duplicada o igual a WAN."; fi
            done
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - modo LAN (vlan/access) [vlan=etiquetada, access=sin etiqueta; predeterminado vlan]: ${COLOR_RESET}" lan_mode
                lan_mode=${lan_mode:-vlan}
                case "$lan_mode" in vlan|access) break ;; *) log_message "ERROR" "Ingresa vlan o access." ;; esac
            done
            link_count=1; start_vlan=0
            if [ "$lan_mode" = "vlan" ]; then
                while true; do
                    read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - numero de VLANs [predeterminado 10]: ${COLOR_RESET}" link_count
                    link_count=${link_count:-10}
                    if [[ "$link_count" =~ ^[1-9][0-9]*$ && "$link_count" -le 254 ]]; then break; fi
                    log_message "ERROR" "Ingresa un numero entre 1 y 254."
                done
                while true; do
                    read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - ID inicial VLAN (1-4094): ${COLOR_RESET}" start_vlan
                    if [[ "$start_vlan" =~ ^[0-9]+$ && "$start_vlan" -ge 1 && "$start_vlan" -le 4094 && $((start_vlan + link_count - 1)) -le 4094 ]]; then
                        overlap=0
                        for range in $USED_VLAN_RANGES; do
                            IFS='-' read -r r_start r_end <<< "$range"
                            if [ "$start_vlan" -le "$r_end" ] && [ $((start_vlan + link_count - 1)) -ge "$r_start" ]; then overlap=1; fi
                        done
                        [ "$overlap" -eq 0 ] && break
                    fi
                    log_message "ERROR" "Rango VLAN inválido o repetido. Debe caber en 1-4094 y no solaparse."
                done
            fi
            while true; do
                default_octet=$next_octet
                read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - tercer octeto inicial [predeterminado $default_octet]: ${COLOR_RESET}" base_octet_link
                base_octet_link=${base_octet_link:-$default_octet}
                if [[ "$base_octet_link" =~ ^[0-9]+$ && "$base_octet_link" -ge 1 && $((base_octet_link + link_count - 1)) -le 254 ]]; then
                    overlap=0
                    for range in $USED_OCTET_RANGES; do
                        IFS='-' read -r r_start r_end <<< "$range"
                        if [ "$base_octet_link" -le "$r_end" ] && [ $((base_octet_link + link_count - 1)) -ge "$r_start" ]; then overlap=1; fi
                    done
                    [ "$overlap" -eq 0 ] && break
                fi
                log_message "ERROR" "Rango de octetos inválido o repetido. Debe caber en 1-254 y no solaparse."
            done
            while true; do
                read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - direccionamiento WAN para $wan_iface (dhcp/manual) [predeterminado dhcp]: ${COLOR_RESET}" wan_addr_mode
                wan_addr_mode=${wan_addr_mode:-dhcp}
                wan_addr_mode=$(echo "$wan_addr_mode" | tr '[:upper:]' '[:lower:]')
                case "$wan_addr_mode" in
                    dhcp)
                        wan_cidr=""
                        wan_gateway=""
                        break
                        ;;
                    manual|static|estatico)
                        wan_addr_mode="manual"
                        while true; do
                            read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - IP WAN de $wan_iface: ${COLOR_RESET}" wan_ip
                            valid_ipv4 "$wan_ip" && break
                            log_message "ERROR" "IP WAN invalida."
                        done
                        while true; do
                            read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - mascara o prefijo WAN (ej. 24 o 255.255.255.0): ${COLOR_RESET}" wan_mask
                            wan_cidr=$(normalize_ipv4_cidr "$wan_ip" "$wan_mask" || true)
                            [ -n "$wan_cidr" ] && break
                            log_message "ERROR" "Mascara/prefijo invalido."
                        done
                        while true; do
                            read -p "${COLOR_INFO}[ENTRADA] Par #$link_idx - gateway WAN: ${COLOR_RESET}" wan_gateway
                            valid_ipv4 "$wan_gateway" && break
                            log_message "ERROR" "Gateway invalido."
                        done
                        if ! wan_cidr_overlaps_lan_range "$wan_cidr" "$SEGMENT_PREFIX" "$base_octet_link" "$link_count"; then
                            log_message "ERROR" "La red WAN $wan_cidr se solapa con las VLAN LAN ${SEGMENT_PREFIX}.${base_octet_link}.0/24..."
                            continue
                        fi
                        break
                        ;;
                    *)
                        log_message "ERROR" "Ingresa dhcp o manual."
                        ;;
                esac
            done
            USED_INTERFACES="$USED_INTERFACES $wan_iface $lan_iface"
            if [ "$lan_mode" = "vlan" ]; then
                USED_VLAN_RANGES="$USED_VLAN_RANGES $start_vlan-$((start_vlan + link_count - 1))"
            fi
            USED_OCTET_RANGES="$USED_OCTET_RANGES $base_octet_link-$((base_octet_link + link_count - 1))"
            next_octet=$((base_octet_link + link_count))
            [ -n "$L3_LINKS_CSV" ] && L3_LINKS_CSV+=";"
            L3_LINKS_CSV+="$link_idx:$wan_iface:$lan_iface:$start_vlan:$base_octet_link:$SEGMENT_PREFIX:$wan_addr_mode:$wan_cidr:$wan_gateway:$lan_mode:$link_count"
        done
        IFS=':' read -r __idx WAN_IF LAN_IF START_VLAN BASE_OCTET SEGMENT_PREFIX WAN_ADDR_MODE WAN_CIDR WAN_GATEWAY LAN_MODE NUM_VLANS <<< "${L3_LINKS_CSV%%;*}"
        BRIDGE_INTERFACES=(); BRIDGE_IN_IFS=(); BRIDGE_OUT_IFS=()
        NUM_BRIDGE_IFACES=0; NUM_BRIDGE_PAIRS=0; BRIDGE_PAIRS_CSV=""
    fi

    echo "${COLOR_CYAN}┌─────────────────── Integración con Telegram ───────────────┐${COLOR_RESET}"
    echo "${COLOR_CYAN}│ Configura la integración con Telegram (opcional):         │${COLOR_RESET}"
    while true; do
        read -p "${COLOR_INFO}[ENTRADA] ¿Integrar con Telegram Bot para actualizaciones de parámetros? (s/n) [predeterminado n]: ${COLOR_RESET}" INTEGRATE_TELEGRAM
        INTEGRATE_TELEGRAM=${INTEGRATE_TELEGRAM:-n}
        if [[ "$INTEGRATE_TELEGRAM" =~ ^[sSnN]$ ]]; then INTEGRATE_TELEGRAM=$(echo "$INTEGRATE_TELEGRAM" | tr '[:upper:]' '[:lower:]'); break; else log_message "ERROR" "Ingresa 's' o 'n'."; fi
    done
    if [ "$INTEGRATE_TELEGRAM" = "s" ]; then
        ensure_telegram_runtime
        if [ "$INTEGRATE_TELEGRAM" = "s" ]; then
            read -p "${COLOR_INFO}[ENTRADA] Ingresa el token del Bot de Telegram: ${COLOR_RESET}" TELEGRAM_TOKEN
            read -p "${COLOR_INFO}[ENTRADA] Ingresa el Chat ID (deja vacío para obtenerlo automáticamente): ${COLOR_RESET}" TELEGRAM_CHAT_ID
            if [ -z "$TELEGRAM_CHAT_ID" ]; then get_telegram_chat_id "$TELEGRAM_TOKEN"; fi
        fi
    else
        TELEGRAM_TOKEN=""
        TELEGRAM_CHAT_ID=""
    fi
    echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
fi

ensure_telegram_runtime


# SECCIÓN 5: Configuración de Red
# -------------------------------

}

# Aplica al host la topología de red seleccionada.
flow_apply_network() {
# Configurar VLANs, NAT, DHCP o puente según la topología seleccionada
if [ "$TOPOLOGY_MODE" = "nat" ]; then
    NUM_L3_LINKS=${NUM_L3_LINKS:-1}
    if [ -z "${L3_LINKS_CSV:-}" ]; then
        L3_LINKS_CSV="1:${WAN_IF}:${LAN_IF}:${START_VLAN:-100}:${BASE_OCTET:-10}:${SEGMENT_PREFIX:-192.168}:dhcp::"
    fi
    log_message "INFO" "Configurando modo L3/NAT con $NUM_L3_LINKS par(es) WAN/LAN..."

    if ! lsmod | grep -q "8021q"; then
        log_message "INFO" "Cargando módulo 8021q para soporte de VLANs..."
        sudo modprobe 8021q >/dev/null 2>&1
        lsmod | grep -q "8021q" || { log_message "ERROR" "No se pudo cargar 8021q."; exit 1; }
    fi

    PYTHON_VLAN_LIST="["
    PYTHON_INTERFACE_META="{}"
    VALID_VLANS=()
    DHCP_INTERFACES=()
    META_TSV="/tmp/wansim_nat_meta.tsv"
    DHCP_TSV="/tmp/wansim_dhcp.tsv"
    NAT_TSV="/tmp/wansim_nat.tsv"
    : > "$META_TSV"; : > "$DHCP_TSV"; : > "$NAT_TSV"

    IFS=';' read -r -a L3_LINKS <<< "$L3_LINKS_CSV"
    for link in "${L3_LINKS[@]}"; do
        [ -z "$link" ] && continue
        IFS=':' read -r link_idx wan_iface lan_iface start_vlan base_octet_link segment_prefix_link wan_addr_mode wan_cidr wan_gateway lan_mode link_count <<< "$link"
        lan_mode=${lan_mode:-vlan}
        link_count=${link_count:-${NUM_VLANS:-10}}
        case "$lan_mode" in
            access) link_count=1 ;;
            vlan) ;;
            *) log_message "ERROR" "Modo LAN invalido: $lan_mode"; exit 1 ;;
        esac
        segment_prefix_link=${segment_prefix_link:-192.168}
        wan_addr_mode=${wan_addr_mode:-dhcp}
        log_message "INFO" "Preparando L3#$link_idx WAN=$wan_iface LAN=$lan_iface VLAN_START=$start_vlan OCTETO=$base_octet_link..."
        ip link show "$wan_iface" >/dev/null 2>&1 || { log_message "ERROR" "WAN $wan_iface no existe."; exit 1; }
        ip link show "$lan_iface" >/dev/null 2>&1 || { log_message "ERROR" "LAN $lan_iface no existe."; exit 1; }
        sudo ip link set "$wan_iface" up >/dev/null 2>&1 || true
        sudo ip link set "$lan_iface" up >/dev/null 2>&1 || true
        reset_interface "$lan_iface"
        if [ "$wan_addr_mode" = "manual" ]; then
            if [ -z "$wan_cidr" ] || [ -z "$wan_gateway" ] || ! valid_ipv4 "$wan_gateway"; then
                log_message "ERROR" "WAN $wan_iface esta en modo manual pero faltan CIDR o gateway validos."
                exit 1
            fi
            if ! wan_cidr_overlaps_lan_range "$wan_cidr" "$segment_prefix_link" "$base_octet_link" "$link_count"; then
                log_message "ERROR" "La red WAN $wan_cidr se solapa con las VLAN LAN del par #$link_idx."
                exit 1
            fi
        fi
        configure_wan_addressing "$wan_iface" "$wan_addr_mode" "$wan_cidr" "$wan_gateway" "$link_idx"
        wan_private=$(iface_private_ip "$wan_iface"); wan_private=${wan_private:-N/D}
        wan_public=$(iface_public_ip "$wan_iface")
        wan_bw=$(iface_bw_probe "$wan_iface")
        wan_mac=$(cat "/sys/class/net/$wan_iface/address" 2>/dev/null || echo "N/D")
        lan_mac=$(cat "/sys/class/net/$lan_iface/address" 2>/dev/null || echo "N/D")
        log_message "OK" "L3#$link_idx WAN $wan_iface privada=$wan_private publica=$wan_public bw=$wan_bw"

        for (( i=0; i<link_count; i++ )); do
            current_vlan_id=$(( start_vlan + i ))
            subnet_octet=$(( base_octet_link + i ))
            if [ "$lan_mode" = "access" ]; then
                vlan_name="$lan_iface"
                lan_label="Acceso sin etiqueta ($lan_iface -> $wan_iface)"
            else
                vlan_name="v${link_idx}_${current_vlan_id}"
                lan_label="VLAN $current_vlan_id ($lan_iface -> $wan_iface)"
                [ ${#vlan_name} -le 15 ] || { log_message "ERROR" "Nombre VLAN $vlan_name excede 15 caracteres."; exit 1; }
                sudo ip link add link "$lan_iface" name "$vlan_name" type vlan id "$current_vlan_id" >/tmp/vlan_error.log 2>&1 || {
                    log_message "ERROR" "No se pudo crear $vlan_name: $(cat /tmp/vlan_error.log)"
                    exit 1
                }
            fi
            sudo ip addr add "${segment_prefix_link}.${subnet_octet}.1/24" dev "$vlan_name" >/tmp/ip_error.log 2>&1 || {
                log_message "ERROR" "No se pudo asignar IP a $vlan_name: $(cat /tmp/ip_error.log)"
                exit 1
            }
            sudo ip link set "$vlan_name" up >/dev/null 2>&1
            VALID_VLANS+=("$vlan_name")
            DHCP_INTERFACES+=("$vlan_name")
            PYTHON_VLAN_LIST=$(append_json_item "$PYTHON_VLAN_LIST" "$vlan_name")
            subnet="${segment_prefix_link}.${subnet_octet}.0/24"
            printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
                "$vlan_name" "$lan_label" "" "L3/NAT" "$wan_iface" "$wan_mac" \
                "$wan_iface" "$lan_iface" "$wan_private" "$wan_public" "$wan_bw" "$subnet" "$lan_mac" "$wan_addr_mode" "$wan_cidr" "$wan_gateway" >> "$META_TSV"
            printf '%s\t%s\t%s\n' "$segment_prefix_link" "$subnet_octet" "$vlan_name" >> "$DHCP_TSV"
            printf '%s\t%s.%s.0/24\n' "$wan_iface" "$segment_prefix_link" "$subnet_octet" >> "$NAT_TSV"
            log_message "OK" "Configurada $vlan_name modo=$lan_mode subnet=${segment_prefix_link}.${subnet_octet}.0/24 WAN=$wan_iface"
        done
    done
    PYTHON_VLAN_LIST+="]"

    if [ ${#VALID_VLANS[@]} -eq 0 ]; then
        log_message "ERROR" "No se configuro ninguna LAN valida en modo L3."
        exit 1
    fi

    if [ "$CONFIG_DHCP" = "s" ]; then
        log_message "INFO" "Configurando DHCP para ${#DHCP_INTERFACES[@]} red(es) LAN..."
        [ -f /etc/dhcp/dhcpd.conf ] && sudo cp /etc/dhcp/dhcpd.conf /etc/dhcp/dhcpd.conf.bak
        sudo tee /etc/dhcp/dhcpd.conf > /dev/null <<EOL
default-lease-time 600;
max-lease-time 7200;
authoritative;
EOL
        while IFS=$'\t' read -r segment_prefix_link subnet_octet vlan_name; do
            [ -z "$segment_prefix_link" ] && continue
            sudo tee -a /etc/dhcp/dhcpd.conf > /dev/null <<EOF
subnet ${segment_prefix_link}.${subnet_octet}.0 netmask 255.255.255.0 {
    range ${segment_prefix_link}.${subnet_octet}.100 ${segment_prefix_link}.${subnet_octet}.200;
    option routers ${segment_prefix_link}.${subnet_octet}.1;
}
EOF
        done < "$DHCP_TSV"
        sudo tee "$DHCP_DEFAULT_FILE" > /dev/null <<EOF
INTERFACESv4="${DHCP_INTERFACES[*]}"
DHCPDARGS="${DHCP_INTERFACES[*]}"
EOF
        dhcpd -t -cf /etc/dhcp/dhcpd.conf >/tmp/wansim_dhcp_validate.log 2>&1 || {
            log_message "ERROR" "Configuración DHCP inválida: $(cat /tmp/wansim_dhcp_validate.log)"
            exit 1
        }
        sudo systemctl enable "$DHCP_SERVICE" >/dev/null 2>&1
        sudo systemctl restart "$DHCP_SERVICE" >/dev/null 2>&1 || {
            log_message "ERROR" "No se pudo iniciar $DHCP_SERVICE: $(journalctl -u "$DHCP_SERVICE" -n 50 --no-pager 2>&1)"
            exit 1
        }
        log_message "OK" "DHCP configurado para modo L3 multi enlace."
    fi

    log_message "INFO" "Configurando NAT multi WAN..."
    sudo sysctl -w net.ipv4.ip_forward=1 >/dev/null
    IPTABLES_SAVE_DIR="$(dirname "$IPTABLES_SAVE_FILE")"
    sudo mkdir -p "$IPTABLES_SAVE_DIR" >/dev/null 2>&1
    sudo iptables -t nat -F POSTROUTING >/dev/null 2>&1
    while IFS=$'\t' read -r wan_iface subnet; do
        [ -z "$wan_iface" ] && continue
        sudo iptables -t nat -A POSTROUTING -o "$wan_iface" -s "$subnet" -j MASQUERADE
    done < "$NAT_TSV"
    temp_rules="/tmp/iptables_rules.v4"
    sudo iptables-save > "$temp_rules" 2>/tmp/iptables_error.log || {
        log_message "ERROR" "Error al guardar reglas NAT: $(cat /tmp/iptables_error.log)"
        exit 1
    }
    sudo mv "$temp_rules" "$IPTABLES_SAVE_FILE"
    sudo chmod 644 "$IPTABLES_SAVE_FILE" >/dev/null 2>&1
    [ "$OS_FAMILY" = "rhel" ] && sudo systemctl enable iptables >/dev/null 2>&1 || true

    export META_TSV
    PYTHON_INTERFACE_META=$(python3 - <<'PYJSON'
import json, os
meta={}
path=os.environ.get('META_TSV','')
try:
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            parts=line.rstrip('\n').split('\t')
            if len(parts) < 12:
                continue
            iface,label,bridge,role,peer,mac,wan,lan,wan_private,wan_public,wan_bw,subnet=parts[:12]
            lan_mac=parts[12] if len(parts) > 12 else ""
            wan_addr_mode=parts[13] if len(parts) > 13 else "dhcp"
            wan_cidr=parts[14] if len(parts) > 14 else ""
            wan_gateway=parts[15] if len(parts) > 15 else ""
            meta[iface]={
                "label":label,"bridge":bridge,"role":role,"peer":peer,"mac":mac,
                "wan":wan,"lan":lan,"wan_private":wan_private,"wan_public":wan_public,
                "wan_bw":wan_bw,"subnet":subnet,"lan_mac":lan_mac,
                "wan_addr_mode":wan_addr_mode,"wan_cidr":wan_cidr,"wan_gateway":wan_gateway
            }
except FileNotFoundError:
    pass
print(json.dumps(meta, ensure_ascii=False))
PYJSON
)
    log_message "OK" "Modo L3/NAT multi enlace configurado. Interfaces controladas: ${VALID_VLANS[*]}"
elif [ "$TOPOLOGY_MODE" = "bridge" ]; then
    log_message "INFO" "Configurando modo Bridge L2 por pares entrada/salida..."
    if [ ${#BRIDGE_IN_IFS[@]} -eq 0 ] && [ -n "${BRIDGE_PAIRS_CSV:-}" ]; then
        BRIDGE_IN_IFS=(); BRIDGE_OUT_IFS=(); BRIDGE_INTERFACES=()
        IFS=';' read -r -a __pairs <<< "$BRIDGE_PAIRS_CSV"
        for pair in "${__pairs[@]}"; do
            [ -z "$pair" ] && continue
            IFS=':' read -r __br __in __out <<< "$pair"
            [ -n "$__in" ] && [ -n "$__out" ] || continue
            BRIDGE_IN_IFS+=("$__in"); BRIDGE_OUT_IFS+=("$__out"); BRIDGE_INTERFACES+=("$__in" "$__out")
        done
        NUM_BRIDGE_PAIRS=${#BRIDGE_IN_IFS[@]}
    fi
    if [ ${#BRIDGE_IN_IFS[@]} -lt 1 ] || [ ${#BRIDGE_IN_IFS[@]} -gt 3 ]; then
        log_message "ERROR" "Modo Bridge requiere entre 1 y 3 pares entrada/salida."
        echo "${COLOR_ERROR}Modo Bridge requiere entre 1 y 3 pares entrada/salida válidos.${COLOR_RESET}"; exit 1
    fi
    cleanup_bridges
    VALID_BRIDGE_INTERFACES=(); PYTHON_VLAN_LIST="[]"; PYTHON_INTERFACE_META="{}"; BRIDGE_PAIRS_CSV=""
    META_TSV="/tmp/wansim_bridge_meta.tsv"
    : > "$META_TSV"
    for idx in "${!BRIDGE_IN_IFS[@]}"; do
        bridge_num=$((idx + 1)); br_name="br_wan${bridge_num}"; in_iface="${BRIDGE_IN_IFS[$idx]}"; out_iface="${BRIDGE_OUT_IFS[$idx]}"
        for iface in "$in_iface" "$out_iface"; do
            if ! ip link show "$iface" >/dev/null 2>&1; then log_message "ERROR" "La interfaz $iface no existe."; echo "${COLOR_ERROR}La interfaz $iface no está disponible.${COLOR_RESET}"; exit 1; fi
            sudo tc qdisc del dev "$iface" root >/dev/null 2>&1 || true
            sudo ip link set "$iface" nomaster >/dev/null 2>&1 || true
            sudo ip link set "$iface" up >/dev/null 2>&1 || true
        done
        log_message "INFO" "Creando $br_name con entrada=$in_iface y salida=$out_iface..."
        sudo ip link add name "$br_name" type bridge >/tmp/bridge_error.log 2>&1 || { bridge_error=$(cat /tmp/bridge_error.log); log_message "ERROR" "No se pudo crear $br_name: $bridge_error"; exit 1; }
        sudo ip link set "$in_iface" master "$br_name" >/dev/null 2>&1
        sudo ip link set "$out_iface" master "$br_name" >/dev/null 2>&1
        sudo ip link set "$br_name" up >/dev/null 2>&1; sudo ip link set "$in_iface" up >/dev/null 2>&1; sudo ip link set "$out_iface" up >/dev/null 2>&1
        for role_idx in 0 1; do
            if [ "$role_idx" -eq 0 ]; then iface="$in_iface"; role="entrada"; peer="$out_iface"; else iface="$out_iface"; role="salida"; peer="$in_iface"; fi
            VALID_BRIDGE_INTERFACES+=("$iface")
            label="Bridge ${bridge_num} - ${role} (${iface})"
            mac=$(cat "/sys/class/net/$iface/address" 2>/dev/null || echo "N/A")
            printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$iface" "$label" "$br_name" "$role" "$peer" "$mac" >> "$META_TSV"
            log_message "OK" "$label / peer=$peer / MAC=$mac"
        done
        [ -n "$BRIDGE_PAIRS_CSV" ] && BRIDGE_PAIRS_CSV+=";"; BRIDGE_PAIRS_CSV+="$br_name:$in_iface:$out_iface"
    done
    BRIDGE_INTERFACES=("${VALID_BRIDGE_INTERFACES[@]}"); BRIDGE_INTERFACES_CSV=$(IFS=,; echo "${BRIDGE_INTERFACES[*]}")
    export BRIDGE_INTERFACES_CSV META_TSV
    PYTHON_VLAN_LIST=$(python3 - <<'PYJSON'
import json, os
items=[x for x in os.environ.get('BRIDGE_INTERFACES_CSV','').split(',') if x]
print(json.dumps(items, ensure_ascii=False))
PYJSON
)
    PYTHON_INTERFACE_META=$(python3 - <<'PYJSON'
import json, os
meta={}
path=os.environ.get('META_TSV','')
try:
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line=line.rstrip('\n')
            if not line:
                continue
            parts=line.split('\t')
            if len(parts) != 6:
                continue
            iface,label,bridge,role,peer,mac=parts
            meta[iface]={"label":label,"bridge":bridge,"role":role,"peer":peer,"mac":mac}
except FileNotFoundError:
    pass
print(json.dumps(meta, ensure_ascii=False))
PYJSON
)
    python3 - <<'PYVALID' "$PYTHON_VLAN_LIST" "$PYTHON_INTERFACE_META" || { log_message "ERROR" "No se pudo generar JSON válido para Flask Bridge."; exit 1; }
import json, sys
json.loads(sys.argv[1]); json.loads(sys.argv[2])
PYVALID
    NUM_BRIDGE_IFACES=${#BRIDGE_INTERFACES[@]}; CONFIG_TC="s"
    log_message "OK" "Modo Bridge L2 configurado. Pares: $BRIDGE_PAIRS_CSV"
fi
PYTHON_INTERFACE_META=${PYTHON_INTERFACE_META:-{}}
}

# Guarda los parámetros necesarios para recuperar la topología.
flow_save_state() {
# Establecer bandera de Telegram habilitado
if [ -n "$TELEGRAM_TOKEN" ]; then
    TELEGRAM_ENABLED=1
else
    TELEGRAM_ENABLED=0
fi


    # Guardar configuración (escritura atómica en lib/config.sh)
    if [ "$INTERACTIVE" -eq 1 ]; then
        log_message "INFO" "Guardando configuración localmente..."
        save_config_file
    fi

    configure_boot_persistence
}

# Verifica el estado de ejecución después de aplicar la red.
flow_runtime_checks() {
# SECCIÓN 6.1A: Liberación de Puerto y Verificación de Dependencias
# ----------------------------------------------------------------
log_message "INFO" "Liberando puerto y verificando dependencias..."

# Liberar puerto para Flask
free_port

# Verificar dependencias de Python dentro del virtualenv.
log_message "INFO" "Verificando dependencias de Python en $PYTHON_VENV..."
for module in flask requests OpenSSL; do
    "$PYTHON_BIN" -c "import $module" >/dev/null 2>&1 || {
        log_message "ERROR" "Módulo Python $module no encontrado en $PYTHON_VENV."
        echo "${COLOR_ERROR}El runtime Python aislado no contiene $module. Se limpiará el despliegue parcial.${COLOR_RESET}"
        exit 1
    }
    log_message "OK" "$module disponible en virtualenv."
done
if [ "${INTEGRATE_TELEGRAM:-n}" = "s" ]; then
    ensure_telegram_runtime
fi
log_message "OK" "Dependencias de Python verificadas en virtualenv."

# SECCIÓN 6.1B: Configuración de Archivos de Log
# ---------------------------------------------
log_message "INFO" "Configurando archivo de log /tmp/wansim_dashboard.log..."
if [ -f "$WANSIM_HOME/wansim_dashboard.log" ]; then
    if ! sudo rm -f "$WANSIM_HOME/wansim_dashboard.log"; then
        log_message "ERROR" "No se pudo eliminar el archivo de log existente."
        echo "${COLOR_ERROR}No se pudo eliminar /tmp/wansim_dashboard.log. Revisa permisos con 'ls -l /tmp/wansim_dashboard.log'.${COLOR_RESET}"
        exit 1
    fi
fi
touch "$WANSIM_HOME/wansim_dashboard.log"
if ! chmod 664 "$WANSIM_HOME/wansim_dashboard.log"; then
    log_message "ERROR" "No se pudo establecer permisos para /tmp/wansim_dashboard.log."
    echo "${COLOR_ERROR}No se pudo establecer permisos para /tmp/wansim_dashboard.log. Revisa con 'ls -l /tmp/wansim_dashboard.log'.${COLOR_RESET}"
    exit 1
fi
if ! chown "$CURRENT_USER:$CURRENT_USER" "$WANSIM_HOME/wansim_dashboard.log"; then
    log_message "ERROR" "No se pudo cambiar propietario de /tmp/wansim_dashboard.log."
    echo "${COLOR_ERROR}No se pudo cambiar propietario de /tmp/wansim_dashboard.log. Revisa con 'ls -l /tmp/wansim_dashboard.log'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Archivo de log configurado."

# SECCIÓN 6.1C: Generación del Script Python
# -----------------------------------------
log_message "INFO" "Generando script Python para el Dashboard Flask..."

}

# Prepara el panel para administrar la simulación desde el navegador.
flow_dashboard() {
    generate_dashboard
}

# Completa la puesta en marcha y muestra el resultado al operador.
flow_finalize() {
# Liberar el puerto del dashboard
log_message "INFO" "Liberando puerto $DASHBOARD_PORT..."
for port in "$DASHBOARD_PORT"; do
    free_port_single $port
done

    install_dashboard_service
    verify_dashboard_running
# SECCIÓN 7: Finalización y Notificaciones
# ---------------------------------------
# Generar tokens de API
log_message "INFO" "Generando tokens de API..."
cat > "$API_TOKENS" <<EOF
{
    "tokens": [
        {"token": "$(openssl rand -hex 16)", "role": "admin"},
        {"token": "$(openssl rand -hex 16)", "role": "viewer"}
    ]
}
EOF
chmod 640 "$API_TOKENS"
chown "$CURRENT_USER:$CURRENT_USER" "$API_TOKENS"
log_message "OK" "Tokens de API generados en $API_TOKENS."

# Mostrar resumen de configuración
if [ ${#BRIDGE_INTERFACES[@]} -eq 0 ] && [ -n "${BRIDGE_INTERFACES_CSV:-}" ]; then IFS="," read -r -a BRIDGE_INTERFACES <<< "$BRIDGE_INTERFACES_CSV"; fi
HOSTNAME=$(hostname)
echo "${COLOR_CYAN}┌════════════════════ Resumen de Configuración ═══════════┐${COLOR_RESET}"
echo "${COLOR_CYAN}│                                                        │${COLOR_RESET}"
if [ "$TOPOLOGY_MODE" = "bridge" ]; then
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Interfaces Bridge:${COLOR_RESET} ${BRIDGE_INTERFACES_CSV:-${BRIDGE_INTERFACES[*]}}${COLOR_CYAN}         │${COLOR_RESET}"
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Control de Tráfico:${COLOR_RESET} Habilitado${COLOR_CYAN}               │${COLOR_RESET}"
else
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}$HOSTNAME - pares L3/NAT configurados${COLOR_CYAN}             │${COLOR_RESET}"
    if [ -n "${L3_LINKS_CSV:-}" ]; then
        IFS=';' read -r -a SUMMARY_L3_LINKS <<< "$L3_LINKS_CSV"
    else
        SUMMARY_L3_LINKS=("1:${WAN_IF}:${LAN_IF}:${START_VLAN:-100}:${BASE_OCTET:-10}:${SEGMENT_PREFIX:-192.168}")
    fi
    for summary_link in "${SUMMARY_L3_LINKS[@]}"; do
        IFS=':' read -r summary_idx summary_wan summary_lan summary_start_vlan summary_base_octet summary_segment summary_wan_mode summary_wan_cidr summary_wan_gateway summary_lan_mode summary_count <<< "$summary_link"
        summary_count=${summary_count:-${NUM_VLANS:-0}}
        echo "${COLOR_CYAN}│ ${COLOR_GREEN}Par #$summary_idx:${COLOR_RESET} LAN $summary_lan -> WAN $summary_wan${COLOR_CYAN}                  │${COLOR_RESET}"
        if [ "${summary_wan_mode:-dhcp}" = "manual" ]; then
            echo "${COLOR_CYAN}│   ${COLOR_CYAN}WAN manual:${COLOR_RESET} ${summary_wan_cidr:-N/D} gw ${summary_wan_gateway:-N/D}${COLOR_CYAN}        │${COLOR_RESET}"
        else
            echo "${COLOR_CYAN}│   ${COLOR_CYAN}WAN DHCP:${COLOR_RESET} lease dinamico${COLOR_CYAN}                         │${COLOR_RESET}"
        fi
        if [ "${summary_lan_mode:-vlan}" = "access" ]; then
            echo "${COLOR_CYAN}│   Acceso sin etiqueta: ${summary_segment}.${summary_base_octet}.0/24${COLOR_RESET}"
            continue
        fi
        for (( i=0; i<summary_count && i<3; i++ )); do
            current_vlan_id=$(( summary_start_vlan + i ))
            subnet_octet=$(( summary_base_octet + i ))
            printf "${COLOR_CYAN}│   ${COLOR_CYAN}VLAN %-4s${COLOR_RESET} %-18s ${COLOR_CYAN}│${COLOR_RESET}\n" "$current_vlan_id" "${summary_segment}.${subnet_octet}.0/24"
        done
        if [ "$summary_count" -gt 3 ]; then
            echo "${COLOR_CYAN}│   ${COLOR_CYAN}... total $summary_count VLANs para este par${COLOR_CYAN}                  │${COLOR_RESET}"
        fi
    done
fi
echo "${COLOR_CYAN}│                                                        │${COLOR_RESET}"
echo "${COLOR_CYAN}│ ${COLOR_CYAN}Topología:${COLOR_RESET} $TOPOLOGY_MODE${COLOR_CYAN}                              │${COLOR_RESET}"
if [ "$TOPOLOGY_MODE" = "bridge" ]; then
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Interfaz LAN:${COLOR_RESET} $LAN_IF${COLOR_CYAN}                            │${COLOR_RESET}"
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Interfaz Destino:${COLOR_RESET} $DEST_IF${COLOR_CYAN}                      │${COLOR_RESET}"
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Control de Tráfico:${COLOR_RESET} $( [ "$CONFIG_TC" = "s" ] && echo "Habilitado" || echo "Deshabilitado")${COLOR_CYAN}               │${COLOR_RESET}"
    echo "${COLOR_CYAN}│ ${COLOR_CYAN}Gestión con Salida a Internet:${COLOR_RESET} $( [ "$IS_MGMT" = "s" ] && echo "Sí" || echo "No")${COLOR_CYAN}          │${COLOR_RESET}"
else
    echo "${COLOR_CYAN}│ Pares L3: ${NUM_L3_LINKS:-1} / modo LAN independiente por par${COLOR_RESET}"
    if [ "$CONFIG_DHCP" = "s" ]; then
        echo "${COLOR_CYAN}│ ${COLOR_CYAN}DHCP:${COLOR_RESET} Sí (segmento base: ${SEGMENT_PREFIX:-192.168}.X.0/24)${COLOR_CYAN} │${COLOR_RESET}"
    else
        echo "${COLOR_CYAN}│ ${COLOR_CYAN}DHCP:${COLOR_RESET} No${COLOR_CYAN}                                       │${COLOR_RESET}"
    fi
fi
echo "${COLOR_CYAN}│ ${COLOR_CYAN}Bot de Telegram:${COLOR_RESET} $( [ "$INTEGRATE_TELEGRAM" = "s" ] && echo "Sí" || echo "No")${COLOR_CYAN}                        │${COLOR_RESET}"
echo "${COLOR_CYAN}│                                                        │${COLOR_RESET}"
echo "${COLOR_CYAN}└════════════════════ Configuración Completada ══════════┘${COLOR_RESET}"

# Confirmar generación de archivos
if [ "$INTERACTIVE" -eq 1 ]; then
    echo "${COLOR_CYAN}┌─────────────────── Continuar Generación ───────────────────┐${COLOR_RESET}"
    read -p "${COLOR_INFO}[ENTRADA] ¿Continuar con la generación de archivos? (s/n): ${COLOR_RESET}" CONFIRM
    echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
    if [[ ! "$CONFIRM" =~ ^[sS]$ ]]; then
        log_message "INFO" "Generación cancelada por el usuario."
        echo "${COLOR_INFO}Ejecución terminada.${COLOR_RESET}"
        exit 0
    fi
fi

# Mostrar URL del dashboard y código QR
URL_SCHEME="http"
if [ "${ENABLE_HTTPS:-n}" = "s" ]; then
    URL_SCHEME="https"
fi
HTTP_URL="$URL_SCHEME://$HOST_IP:$DASHBOARD_PORT"
echo "${COLOR_INFO}Dashboard disponible en: $HTTP_URL${COLOR_RESET}"
if command -v qrencode >/dev/null 2>&1; then
    qrencode -t ANSIUTF8 "$HTTP_URL"
else
    log_message "ADVERTENCIA" "qrencode no está instalado. No se puede generar el código QR."
    echo "${COLOR_WARN}No se pudo generar el código QR. Instala qrencode para habilitar esta función.${COLOR_RESET}"
fi

# Mensaje final
echo "${COLOR_OK}Script completado. Revisa $LOGFILE para más detalles.${COLOR_RESET}"
}
