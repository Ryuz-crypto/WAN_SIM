#!/usr/bin/env bash
# Configuración persistente de V1: reutilización del archivo existente y
# escritura atómica (tmp + mv) para que un corte nunca deje el archivo vacío.

# Ofrece cargar la configuración guardada antes de iniciar otra sesión.
maybe_reuse_existing_config() {
if [ -f "$CONFIG_FILE" ] && [ -z "$FORCE_INTERACTIVE" ]; then
    echo "${COLOR_CYAN}┌─────────────────── Configuración Previa ───────────────────┐${COLOR_RESET}"
    echo "${COLOR_CYAN}│ Se detectó una configuración previa.                      │${COLOR_RESET}"
    echo "${COLOR_CYAN}│  r) Reutilizar configuración existente                    │${COLOR_RESET}"
    echo "${COLOR_CYAN}│  c) Configurar nuevo modo de operación                    │${COLOR_RESET}"
    echo "${COLOR_CYAN}│  s) Salir                                                │${COLOR_RESET}"
    echo "${COLOR_CYAN}└───────────────────────────────────────────────────────────┘${COLOR_RESET}"
    read -p "${COLOR_INFO}[ENTRADA] Selecciona una opción [r/c/s, predeterminado r]: ${COLOR_RESET}" REINSTALL_OPTION
    REINSTALL_OPTION=${REINSTALL_OPTION:-r}
    case "$REINSTALL_OPTION" in
        r) log_message "INFO" "Reutilizando configuración existente."; source "$CONFIG_FILE"; INTERACTIVE=0 ;;
        c) log_message "INFO" "Configurando nuevo modo de operación."; INTERACTIVE=1 ;;
        s) log_message "INFO" "Saliendo por elección del usuario."; echo "${COLOR_INFO}Ejecución terminada.${COLOR_RESET}"; exit 0 ;;
        *) log_message "ADVERTENCIA" "Opción inválida. Reutilizando configuración predeterminada."; source "$CONFIG_FILE"; INTERACTIVE=0 ;;
    esac
else
    INTERACTIVE=1
fi
}

# Serializa las opciones actuales en el formato de configuración del panel.
config_file_body() {
    cat <<EOF
TOPOLOGY_MODE=$TOPOLOGY_MODE
NUM_L3_LINKS=${NUM_L3_LINKS:-1}
L3_LINKS_CSV=$(printf '%q' "${L3_LINKS_CSV:-}")
NUM_VLANS=${NUM_VLANS:-0}
START_VLAN=${START_VLAN:-0}
CONFIG_DHCP=${CONFIG_DHCP:-n}
SEGMENT_PREFIX=${SEGMENT_PREFIX:-192.168}
BASE_OCTET=${BASE_OCTET:-0}
INTEGRATE_TELEGRAM=$INTEGRATE_TELEGRAM
TELEGRAM_TOKEN=$TELEGRAM_TOKEN
TELEGRAM_CHAT_ID=$TELEGRAM_CHAT_ID
ENABLE_HTTPS=${ENABLE_HTTPS:-n}
TLS_MODE=${TLS_MODE:-none}
TLS_CERT_FILE=$(printf '%q' "${TLS_CERT_FILE:-$TLS_DIR/wansim.crt}")
TLS_KEY_FILE=$(printf '%q' "${TLS_KEY_FILE:-$TLS_DIR/wansim.key}")
TLS_ENABLE_FILE=$(printf '%q' "${TLS_ENABLE_FILE:-$TLS_DIR/enabled}")
WAN_IF=${WAN_IF:-}
LAN_IF=${LAN_IF:-}
DEST_IF=${DEST_IF:-}
CONFIG_TC=${CONFIG_TC:-n}
IS_MGMT=${IS_MGMT:-n}
NUM_BRIDGE_IFACES=${NUM_BRIDGE_IFACES:-0}
NUM_BRIDGE_PAIRS=${NUM_BRIDGE_PAIRS:-0}
BRIDGE_INTERFACES_CSV=$(printf '%q' "${BRIDGE_INTERFACES_CSV:-}")
BRIDGE_PAIRS_CSV=$(printf '%q' "${BRIDGE_PAIRS_CSV:-}")
EOF
}

# Guarda en disco la configuración elegida.
save_config_file() {
    local tmp="$CONFIG_FILE.tmp.$$"
    if ! config_file_body > "$tmp"; then
        rm -f "$tmp"
        log_message "ERROR" "No se pudo escribir la configuración temporal en $tmp."
        return 1
    fi
    chmod 640 "$tmp"
    chown "$CURRENT_USER:$CURRENT_USER" "$tmp"
    if ! mv -f "$tmp" "$CONFIG_FILE"; then
        rm -f "$tmp"
        log_message "ERROR" "No se pudo reemplazar $CONFIG_FILE. Verifica permisos."
        return 1
    fi
    log_message "OK" "Configuración guardada en $CONFIG_FILE."
}
