#!/bin/bash

## WAN_SIM V5 - entrypoint orquestador.
## Toda la lógica vive en módulos de funciones bajo lib/ (ver docs/V5_0_0.md).
## El comportamiento y el comando de instalación son idénticos a V4: ./WANsim2.sh

set -Ee

# SECCIÓN 1: Configuración Inicial y Funciones Auxiliares
# -----------------------------------------------
# Variables de configuración
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WANSIM_VERSION="$(cat "$SCRIPT_DIR/VERSION" 2>/dev/null || echo "5.0.1-rc.3")"
USER_HOME="${HOME:-$(getent passwd "$(whoami)" | cut -d: -f6)}"
WANSIM_HOME="$USER_HOME/.wansim"
PYTHON_VENV="$WANSIM_HOME/venv"
PYTHON_BIN="$PYTHON_VENV/bin/python"
PIP_BIN="$PYTHON_VENV/bin/pip"
LOGFILE="$USER_HOME/emix_abundix.log"
CONFIG_FILE="$USER_HOME/emix_abundix.conf"
WANSIM_DASHBOARD="$USER_HOME/wansim_dashboard.py"
API_TOKENS="$USER_HOME/api_tokens.json"
SERVICE_FILE="/etc/systemd/system/wansim.service"
PERSIST_SCRIPT="/usr/local/sbin/wansim_l2_persist.sh"
PERSIST_SERVICE="/etc/systemd/system/wansim-l2-persist.service"
NETEM_STATE_FILE="$USER_HOME/wansim_netem_state.json"
PREBETA_STATE_FILE="$WANSIM_HOME/reactui_prebeta.json"
TLS_DIR="$WANSIM_HOME/tls"
TLS_CERT_FILE="$TLS_DIR/wansim.crt"
TLS_KEY_FILE="$TLS_DIR/wansim.key"
TLS_ENABLE_FILE="$TLS_DIR/enabled"
CURRENT_USER=$(whoami)
DASHBOARD_PORT=5000
HOST_IP=$(ip addr show | grep 'inet ' | grep -v '127.0.0.1' | awk '{print $2}' | cut -d'/' -f1 | head -n 1)
IS_RASPBERRY=$(grep -qi "Raspberry Pi" /proc/cpuinfo && echo "si" || echo "no")
OS_FAMILY=""
PKG_MANAGER=""
DHCP_SERVICE=""
DHCP_DEFAULT_FILE=""
IPTABLES_SAVE_FILE="/etc/iptables/rules.v4"

# Colores para la salida en consola
COLOR_INFO=$(tput setaf 6)
COLOR_OK=$(tput setaf 2)
COLOR_ERROR=$(tput setaf 1)
COLOR_WARN=$(tput setaf 3)
COLOR_DEBUG=$(tput setaf 4)
COLOR_GREEN=$(tput setaf 2)
COLOR_CYAN=$(tput setaf 6)
COLOR_RESET=$(tput sgr0)

DEBUG_LOG="$WANSIM_HOME/wansim_debug.log"

WANSIM_LIB_DIR="$SCRIPT_DIR/lib"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/logging.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/platform.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/network.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/config.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/persist.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/services.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/telegram.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/tls.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/dashboard.sh"
# shellcheck disable=SC1091
source "$WANSIM_LIB_DIR/flow.sh"

mkdir -p "$WANSIM_HOME"
exec > >(tee -a "$DEBUG_LOG") 2>&1

wansim_log_setup_tmp
init_logfile
wansim_log_setup_file

# Coordina la configuración interactiva, la aplicación de la topología y el arranque del panel.
main() {
    local failure_status
    free_dashboard_port_at_start
    flow_preflight
    flow_interactive_config

    trap '
        failure_status=$?
        if (( BASH_SUBSHELL == 0 )); then
            cleanup_failed_run "$LINENO" "$BASH_COMMAND"
            exit "$failure_status"
        fi
    ' ERR
    flow_apply_network
    flow_save_state
    flow_runtime_checks
    flow_dashboard
    flow_finalize
    trap - ERR
}

main "$@"
