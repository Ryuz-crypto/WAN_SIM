#!/usr/bin/env bash
# This wrapper lets new modules share the installer log without owning it.

# Registra el mensaje utilizando el destino de log activo.
wansim_log() {
    local level="$1"
    shift
    if declare -F log_message >/dev/null 2>&1; then
        log_message "$level" "$*"
    else
        printf '[%s] %s\n' "$level" "$*"
    fi
}

# log_message en dos fases: primero a $DEBUG_LOG, luego a $LOGFILE.
# Selecciona un registro temporal para las primeras fases del arranque.
wansim_log_setup_tmp() {
# Asegurar permisos del archivo de log principal
# Registra el mensaje utilizando el destino de log activo.
log_message() {
    local tipo_msg="$1"
    local contenido_msg="$2"
    local marca_tiempo=$(date '+%Y-%m-%d %H:%M:%S')
    local linea=$(caller 0 | awk '{print $1}')
    local mensaje_completo="[$marca_tiempo] [$tipo_msg] Línea $linea: $contenido_msg"
    echo "$mensaje_completo" >> "$DEBUG_LOG"  # Escribir temporalmente en debug log
    case "$tipo_msg" in
        INFO) echo "${COLOR_INFO}[INFO] $contenido_msg${COLOR_RESET}" ;;
        OK) echo "${COLOR_OK}[OK] $contenido_msg${COLOR_RESET}" ;;
        ERROR) echo "${COLOR_ERROR}[ERROR] $contenido_msg${COLOR_RESET}" ;;
        ADVERTENCIA) echo "${COLOR_WARN}[ADVERTENCIA] $contenido_msg${COLOR_RESET}" ;;
        DEBUG) echo "${COLOR_DEBUG}[DEBUG] $contenido_msg${COLOR_RESET}" ;;
    esac
}
}

# Prepara el archivo de registro que usará la ejecución.
init_logfile() {
if [ -f "$LOGFILE" ]; then
    if ! sudo rm -f "$LOGFILE"; then
        log_message "ERROR" "No se pudo eliminar el archivo de log existente $LOGFILE."
        echo "${COLOR_ERROR}No se pudo eliminar $LOGFILE. Revisa permisos con 'ls -l $LOGFILE'.${COLOR_RESET}"
        exit 1
    fi
fi
touch "$LOGFILE" || {
    log_message "ERROR" "No se pudo crear el archivo de log $LOGFILE."
    echo "${COLOR_ERROR}No se pudo crear $LOGFILE. Revisa permisos con 'ls -ld $USER_HOME'.${COLOR_RESET}"
    exit 1
}
chmod 640 "$LOGFILE"
chown "$CURRENT_USER:$CURRENT_USER" "$LOGFILE"

}

# Prepara el archivo de registro que usará la ejecución.
wansim_log_setup_file() {
# Redefinir log_message para usar LOGFILE ahora que existe
# Registra el mensaje utilizando el destino de log activo.
log_message() {
    local tipo_msg="$1"
    local contenido_msg="$2"
    local marca_tiempo=$(date '+%Y-%m-%d %H:%M:%S')
    local linea=$(caller 0 | awk '{print $1}')
    local mensaje_completo="[$marca_tiempo] [$tipo_msg] Línea $linea: $contenido_msg"
    echo "$mensaje_completo" >> "$LOGFILE"
    chmod 640 "$LOGFILE" 2>/dev/null || true
    chown "$CURRENT_USER:$CURRENT_USER" "$LOGFILE" 2>/dev/null || true
    case "$tipo_msg" in
        INFO) echo "${COLOR_INFO}[INFO] $contenido_msg${COLOR_RESET}" ;;
        OK) echo "${COLOR_OK}[OK] $contenido_msg${COLOR_RESET}" ;;
        ERROR) echo "${COLOR_ERROR}[ERROR] $contenido_msg${COLOR_RESET}" ;;
        ADVERTENCIA) echo "${COLOR_WARN}[ADVERTENCIA] $contenido_msg${COLOR_RESET}" ;;
        DEBUG) echo "${COLOR_DEBUG}[DEBUG] $contenido_msg${COLOR_RESET}" ;;
    esac
}
}
