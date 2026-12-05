#!/usr/bin/env bash
# Unidades systemd del dashboard V1.

# Instala la unidad de systemd que ejecuta el panel.
install_dashboard_service() {
# Configurar servicio systemd
log_message "DEBUG" "Configurando servicio systemd..."
L2_UNIT_LINES=""
if [ "${TOPOLOGY_MODE:-}" = "bridge" ]; then
    L2_UNIT_LINES="After=network-online.target wansim-l2-persist.service
Wants=network-online.target
Requires=wansim-l2-persist.service"
else
    # En L3/NAT la persistencia también restaura VLAN, NAT y netem; se espera sin bloquear el dashboard si falla.
    L2_UNIT_LINES="After=network-online.target wansim-l2-persist.service
Wants=network-online.target wansim-l2-persist.service"
fi
if ! sudo bash -c "cat > $SERVICE_FILE" <<SERVICEEOF
[Unit]
Description=Ryuz WAN Simulator Dashboard
$L2_UNIT_LINES
# Sin límite de reintentos: antes, 5 caídas rápidas en el arranque dejaban el dashboard muerto hasta intervenir.
StartLimitIntervalSec=0

[Service]
User=$CURRENT_USER
WorkingDirectory=$USER_HOME
Environment=PATH=$PATH
ExecStart=$PYTHON_BIN $WANSIM_DASHBOARD
Restart=always
RestartSec=5
StandardOutput=append:$WANSIM_HOME/wansim_service.log
StandardError=append:$WANSIM_HOME/wansim_service.log

[Install]
WantedBy=multi-user.target
SERVICEEOF
then
    log_message "ERROR" "No se pudo crear el archivo de servicio systemd $SERVICE_FILE."
    echo "${COLOR_ERROR}No se pudo crear $SERVICE_FILE. Revisa permisos con 'ls -ld $(dirname $SERVICE_FILE)'.${COLOR_RESET}"
    exit 1
fi

if ! sudo systemctl daemon-reload; then
    log_message "ERROR" "No se pudo recargar la configuración de systemd."
    echo "${COLOR_ERROR}Fallo al recargar systemd. Revisa con 'sudo systemctl status'.${COLOR_RESET}"
    exit 1
fi
if ! sudo systemctl enable wansim.service; then
    log_message "ERROR" "No se pudo habilitar el servicio wansim.service."
    echo "${COLOR_ERROR}Fallo al habilitar wansim.service. Revisa con 'sudo systemctl status wansim.service'.${COLOR_RESET}"
    exit 1
fi
if ! sudo systemctl restart wansim.service; then
    log_message "ERROR" "No se pudo iniciar el servicio wansim.service."
    echo "${COLOR_ERROR}Fallo al iniciar wansim.service. Revisa con 'sudo systemctl status wansim.service'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "wansim.service configurado y iniciado."
}

# Comprueba que el servicio del panel haya arrancado.
verify_dashboard_running() {
# Verificar despliegue del servidor Flask
log_message "INFO" "Verificando despliegue de Flask..."
sleep 5
if ss -tuln | grep -q ":$DASHBOARD_PORT"; then
    log_message "OK" "Flask desplegado correctamente."
    echo "${COLOR_OK}Flask - Desplegado correctamente.${COLOR_RESET}"
else
    log_message "ERROR" "Flask no se desplegó. Revisa los logs en $WANSIM_HOME/wansim_dashboard.log y $WANSIM_HOME/wansim_service.log."
    echo "${COLOR_ERROR}Flask no se desplegó. Revisa con 'cat $WANSIM_HOME/wansim_service.log' y '$WANSIM_HOME/wansim_dashboard.log'.${COLOR_RESET}"
    exit 1
fi


}
