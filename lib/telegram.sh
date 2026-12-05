#!/usr/bin/env bash
# Telegram: obtener Chat ID, asegurar el runtime y helpers JSON.

# Función para obtener el Chat ID de Telegram
# Obtiene el identificador del chat a partir de actualizaciones de Telegram.
get_telegram_chat_id() {
    local token="$1"
    log_message "INFO" "Intentando obtener el Chat ID de Telegram automáticamente..."
    local attempts=0
    local max_attempts=5
    while [ $attempts -lt $max_attempts ]; do
        response=$(curl -s "https://api.telegram.org/bot${token}/getUpdates")
        TELEGRAM_CHAT_ID=$(python3 -c "import sys, json; data=json.load(sys.stdin); print(data['result'][-1]['message']['chat']['id']) if data.get('result') else print('')" <<< "$response")
        if [ -n "$TELEGRAM_CHAT_ID" ]; then
            log_message "OK" "Chat ID obtenido: $TELEGRAM_CHAT_ID"
            return 0
        else
            log_message "ADVERTENCIA" "No se obtuvo Chat ID, reintentando..."
            sleep 2
            attempts=$((attempts+1))
        fi
    done
    log_message "ERROR" "No se pudo obtener el Chat ID tras $max_attempts intentos."
    exit 1
}
# Prepara las dependencias necesarias para el bot de Telegram.
ensure_telegram_runtime() {
    if [ "${INTEGRATE_TELEGRAM:-n}" != "s" ]; then
        return 0
    fi
    if "$PYTHON_BIN" -c "import telegram" >/dev/null 2>&1; then
        log_message "OK" "Dependencia opcional Telegram disponible en virtualenv."
        return 0
    fi

    log_message "INFO" "Preparando Telegram con rutinas alternativas dentro del virtualenv..."
    "$PIP_BIN" install "standard-imghdr" --no-warn-script-location >/tmp/wansim_pip_telegram.log 2>&1 || true

    log_message "INFO" "Telegram intento 1/4: instalacion legacy completa."
    if "$PIP_BIN" install "python-telegram-bot==13.15" "standard-imghdr" --no-warn-script-location >>/tmp/wansim_pip_telegram.log 2>&1 \
        && "$PYTHON_BIN" -c "import telegram" >/dev/null 2>&1; then
        log_message "OK" "Telegram listo con python-telegram-bot==13.15."
        return 0
    fi

    log_message "INFO" "Telegram intento 2/4: dependencias modernas y paquete sin dependencias fijadas."
    if "$PIP_BIN" install "tornado>=6.4" "APScheduler<4" "cachetools" "pytz" "certifi" "standard-imghdr" --no-warn-script-location >>/tmp/wansim_pip_telegram.log 2>&1 \
        && "$PIP_BIN" install --force-reinstall --no-deps "python-telegram-bot==13.15" --no-warn-script-location >>/tmp/wansim_pip_telegram.log 2>&1 \
        && "$PYTHON_BIN" -c "import telegram" >/dev/null 2>&1; then
        log_message "OK" "Telegram listo con dependencias compatibles."
        return 0
    fi

    log_message "INFO" "Telegram intento 3/4: reinstalacion sin cache."
    if "$PIP_BIN" install --no-cache-dir --force-reinstall "python-telegram-bot==13.15" "standard-imghdr" --no-warn-script-location >>/tmp/wansim_pip_telegram.log 2>&1 \
        && "$PYTHON_BIN" -c "import telegram" >/dev/null 2>&1; then
        log_message "OK" "Telegram listo con reinstalacion sin cache."
        return 0
    fi

    log_message "INFO" "Telegram intento 4/4: fallback HTTP API con requests."
    if "$PYTHON_BIN" -c "import requests" >/dev/null 2>&1; then
        log_message "ADVERTENCIA" "No se pudo importar python-telegram-bot. Se usara fallback HTTP API; detalle: $(tail -n 20 /tmp/wansim_pip_telegram.log 2>/dev/null)"
        return 0
    fi

    log_message "ERROR" "Telegram no quedo disponible: fallo python-telegram-bot y tambien requests. Detalle: $(cat /tmp/wansim_pip_telegram.log 2>/dev/null)"
    return 1
}
# Añade un elemento a la colección serializada en JSON.
append_json_item() {
    local current="$1"
    local value="$2"
    if [ "$current" = "[" ]; then
        printf '%s"%s"' "$current" "$value"
    else
        printf '%s, "%s"' "$current" "$value"
    fi
}

