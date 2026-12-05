#!/usr/bin/env bash

# Instala las unidades de systemd y recarga sus definiciones.
install_systemd_services() {
  install_managed_source
  atomic_install "$INSTALLER_ROOT/installer/systemd/wansim-agent.service" /etc/systemd/system/wansim-agent.service 0644
  atomic_install "$INSTALLER_ROOT/installer/systemd/wansim-control-plane.service" /etc/systemd/system/wansim-control-plane.service 0644
  atomic_install "$INSTALLER_ROOT/installer/systemd/wansim-backup.service" /etc/systemd/system/wansim-backup.service 0644
  atomic_install "$INSTALLER_ROOT/installer/systemd/wansim-backup.timer" /etc/systemd/system/wansim-backup.timer 0644
  atomic_install "$INSTALLER_ROOT/installer/bin/wansim-compose" /usr/local/libexec/wansim-compose 0755
  atomic_install "$INSTALLER_ROOT/installer/bin/wansim-agent-ready" /usr/local/libexec/wansim-agent-ready 0755
  atomic_install "$INSTALLER_ROOT/installer/bin/wansim" /usr/local/bin/wansim 0755
  systemctl daemon-reload
  systemctl enable wansim-agent.service wansim-control-plane.service
  log_ok "Servicios systemd instalados."
}

# Suspende los respaldos programados durante la intervención del instalador.
pause_scheduled_backups() {
  local state deadline=$((SECONDS + 310))
  [[ -f /etc/systemd/system/wansim-backup.timer ]] || return 0
  systemctl stop wansim-backup.timer || return
  # El servicio de respaldo puede estar usando SQLite y haber pausado el plano de control.
  while :; do
    state="$(systemctl show --property=ActiveState --value wansim-backup.service)" || return
    case "$state" in
      activating|active|deactivating|reloading) ;;
      *) return 0 ;;
    esac
    if (( SECONDS >= deadline )); then
      log_warn "El respaldo programado sigue en ejecución."
      return 1
    fi
    sleep 1
  done
}

# Copia las fuentes administradas que usará la instalación.
install_managed_source() {
  local stage="$WANSIM_OPT_DIR/.source-new"
  rm -rf "$stage"
  install -d -m 0750 -o root -g "$WANSIM_SERVICE_GROUP" "$stage"
  tar -C "$INSTALLER_ROOT" \
    --exclude='node_modules' --exclude='.venv' --exclude='venv' --exclude='dist' --exclude='test-results' \
    -cf - install-v2.sh installer installer.example.yaml VERSION v2 \
    | tar -C "$stage" -xf -
  rm -rf "$WANSIM_OPT_DIR/source"
  mv "$stage" "$WANSIM_OPT_DIR/source"
  chown -R root:"$WANSIM_SERVICE_GROUP" "$WANSIM_OPT_DIR/source"
  chmod -R o-rwx "$WANSIM_OPT_DIR/source"
}

# Inicia las unidades que necesita el plano de control.
start_wansim_services() {
  systemctl restart wansim-agent.service wansim-control-plane.service
}
