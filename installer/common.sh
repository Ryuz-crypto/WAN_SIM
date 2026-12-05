#!/usr/bin/env bash

WANSIM_INSTALL_MODE="${WANSIM_INSTALL_MODE:-install}"
WANSIM_NON_INTERACTIVE="${WANSIM_NON_INTERACTIVE:-0}"
WANSIM_BIND_ADDRESS="${WANSIM_BIND_ADDRESS:-0.0.0.0}"
WANSIM_HTTP_PORT="${WANSIM_HTTP_PORT:-8080}"
WANSIM_HTTPS_PORT="${WANSIM_HTTPS_PORT:-443}"
WANSIM_HTTPS_MODE="${WANSIM_HTTPS_MODE:-self-signed}"
WANSIM_TLS_CERT="${WANSIM_TLS_CERT:-}"
WANSIM_TLS_KEY="${WANSIM_TLS_KEY:-}"
WANSIM_TLS_PASSWORD="${WANSIM_TLS_PASSWORD:-}"
WANSIM_ADMIN_KEY="${WANSIM_ADMIN_KEY:-}"
WANSIM_EXECUTION_MODE="${WANSIM_EXECUTION_MODE:-dry-run}"
WANSIM_CONFIGURE_FIREWALL="${WANSIM_CONFIGURE_FIREWALL:-0}"
WANSIM_PURGE="${WANSIM_PURGE:-0}"
WANSIM_SKIP_CONNECTIVITY="${WANSIM_SKIP_CONNECTIVITY:-0}"
WANSIM_CONFIRM_HOST_APPLY="${WANSIM_CONFIRM_HOST_APPLY:-0}"
WANSIM_ANSWER_FILE="${WANSIM_ANSWER_FILE:-}"
WANSIM_DOCTOR_REPORT="${WANSIM_DOCTOR_REPORT:-}"

WANSIM_ETC_DIR="/etc/wansim"
WANSIM_DATA_DIR="/var/lib/wansim"
WANSIM_LOG_DIR="/var/log/wansim"
WANSIM_OPT_DIR="/opt/wansim"
WANSIM_RUN_DIR="/run/wansim"
WANSIM_BACKUP_DIR="/var/backups/wansim"
WANSIM_INSTALLER_STATE_DIR="/var/lib/wansim-installer"
WANSIM_SERVICE_USER="wansim"
WANSIM_SERVICE_GROUP="wansim"
export WANSIM_ETC_DIR WANSIM_DATA_DIR WANSIM_LOG_DIR WANSIM_OPT_DIR WANSIM_RUN_DIR WANSIM_BACKUP_DIR WANSIM_INSTALLER_STATE_DIR

# Escribe un mensaje informativo en la salida estándar.
log_info() { printf '[INFO] %s\n' "$*"; }
# Identifica una operación satisfactoria en la salida del instalador.
log_ok() { printf '[OK] %s\n' "$*"; }
# Envía un aviso a la salida de errores.
log_warn() { printf '[AVISO] %s\n' "$*" >&2; }
# Imprime el motivo del fallo y termina con código de error.
die() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }

# Detiene la operación si el proceso carece de privilegios de administrador.
require_root() {
  [[ "${EUID:-$(id -u)}" -eq 0 ]] || die "Ejecuta este modo con sudo."
}

# Interrumpe el análisis si la opción carece de argumento.
require_option_value() {
  [[ -n "$2" ]] || die "$1 requiere un valor."
}

# Comprueba que el puerto sea un entero decimal entre 1 y 65535.
validate_port() {
  [[ "$1" =~ ^[0-9]+$ ]] && ((10#$1 >= 1 && 10#$1 <= 65535)) || die "Puerto $2 no válido: $1"
}

# Indica mediante el código de salida si el comando está disponible.
command_exists() { command -v "$1" >/dev/null 2>&1; }

# Convierte las variantes aceptadas de sí y no en 1 y 0.
boolean_value() {
  case "${1,,}" in
    1|true|yes|si|sí|on) printf 1 ;;
    0|false|no|off) printf 0 ;;
    *) die "Valor booleano no válido: $1" ;;
  esac
}

# Provoca un fallo en la fase indicada por la prueba de integración.
maybe_fail_for_test() {
  [[ "${WANSIM_TEST_FAIL_PHASE:-}" == "$1" ]] || return 0
  die "Fallo controlado de integración en fase $1."
}

# Instala una copia temporal y la renombra para publicar el archivo completo.
atomic_install() {
  local source="$1" target="$2" mode="${3:-0644}"
  install -D -m "$mode" "$source" "${target}.tmp"
  mv -f "${target}.tmp" "$target"
}

# Protege barras y comillas antes de escribir un valor entre comillas dobles.
escape_env_value() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '"%s"' "$value"
}
