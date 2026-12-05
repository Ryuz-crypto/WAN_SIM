#!/usr/bin/env bash

# Copia consistente de SQLite sin detener el plano de control (API de respaldo en línea de sqlite3).
# Detener el servicio para cada respaldo tiraba el panel justo después de cada arranque (el timer es
# Persistent) y lo dejaba apagado si el respaldo moría por timeout.
# Copia SQLite mediante su API de respaldo para incluir las transacciones confirmadas.
snapshot_state_database() {
  local source="$1" target="$2"
  python3 - "$source" "$target" <<'PY'
import sqlite3, sys
source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
target = sqlite3.connect(sys.argv[2])
with target:
    source.backup(target)
check = target.execute("PRAGMA integrity_check").fetchone()[0]
target.close(); source.close()
if check != "ok":
    raise SystemExit(f"integrity_check: {check}")
PY
  chown --reference="$source" "$target" 2>/dev/null || true
  chmod --reference="$source" "$target" 2>/dev/null || chmod 0660 "$target"
}

# Empaqueta el estado instalado y guarda su suma SHA-256 junto al archivo.
create_backup() {
  local destination="${1:-}" timestamp version list archive checksum checksum_tmp stage db="$WANSIM_DATA_DIR/state.db"
  timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
  version="$(cat "$WANSIM_ETC_DIR/version" 2>/dev/null || printf unknown)"
  install -d -m 0700 "$WANSIM_BACKUP_DIR"
  archive="${destination:-$WANSIM_BACKUP_DIR/wansim-${version}-${timestamp}.tar.gz}"
  checksum_tmp="${archive}.sha256.tmp"
  install -d -m 0700 "$(dirname "$archive")"
  list="$(mktemp)"
  stage="$(mktemp -d)"
  local -a tar_extra=()
  # Retira los archivos temporales utilizados para construir el respaldo.
  backup_cleanup() { rm -rf "$stage" "$list" "${archive}.tmp" "$checksum_tmp"; }
  for path in etc/wansim var/lib/wansim; do [[ -e "/$path" ]] && printf '%s\n' "$path" >> "$list"; done
  if [[ ! -s "$list" ]]; then
    backup_cleanup
    die "No hay configuración ni datos de WAN_SIM para respaldar."
  fi
  if [[ -f "$db" ]]; then
    snapshot_state_database "$db" "$stage/state.db" || { backup_cleanup; die "No se pudo copiar la base SQLite de forma consistente."; }
    # Se sustituye la base viva (y sus archivos WAL/SHM) por la copia consistente.
    tar_extra=(--exclude='var/lib/wansim/state.db' --exclude='var/lib/wansim/state.db-wal' --exclude='var/lib/wansim/state.db-shm')
  fi
  local -a tar_command=(tar -C / "${tar_extra[@]}" -czpf "${archive}.tmp" -T "$list")
  if [[ -f "$stage/state.db" ]]; then
    tar_command+=(--transform 's,^state\.db$,var/lib/wansim/state.db,' -C "$stage" state.db)
  fi
  # tar sale con 1 si un archivo cambia mientras se lee (capturas, logs): el respaldo sigue siendo válido.
  local tar_status=0
  "${tar_command[@]}" || tar_status=$?
  if (( tar_status > 1 )) ||
     ! chmod 0600 "${archive}.tmp" ||
     ! checksum="$(sha256sum "${archive}.tmp" | awk '{print $1}')" ||
     ! printf '%s  %s\n' "$checksum" "$(basename "$archive")" > "$checksum_tmp" ||
     ! chmod 0600 "$checksum_tmp" ||
     ! mv -f "${archive}.tmp" "$archive" ||
     ! mv -f "$checksum_tmp" "${archive}.sha256"; then
    backup_cleanup
    die "No se pudo crear el respaldo."
  fi
  rm -rf "$stage" "$list"
  log_ok "Respaldo creado: $archive"
  printf '%s\n' "$archive"
}

# Comprueba la integridad y las rutas del archivo antes de extraerlo.
validate_backup_archive() {
  local archive="$1" entry
  [[ -r "$archive" ]] || die "No se puede leer el respaldo: $archive"
  [[ -r "${archive}.sha256" ]] || die "Falta el checksum del respaldo: ${archive}.sha256"
  (cd "$(dirname "$archive")" && sha256sum -c "$(basename "${archive}.sha256")") >/dev/null \
    || die "El checksum del respaldo no coincide."
  while IFS= read -r entry; do
    [[ "$entry" != /* && "$entry" != *"../"* && "$entry" != ".." ]] || die "El respaldo contiene una ruta insegura: $entry"
    case "$entry" in etc/wansim|etc/wansim/*|var/lib/wansim|var/lib/wansim/*) ;; *) die "Ruta no permitida en respaldo: $entry" ;; esac
  done < <(tar -tzf "$archive")
}

# Inicia la recuperación del host a partir del respaldo seleccionado.
restore_backup() {
  local archive="$1" safety control_active=0 agent_active=0
  validate_backup_archive "$archive"
  log_info "Creando respaldo de seguridad antes de restaurar..."
  safety="$(create_backup | tail -n 1)"
  systemctl is-active --quiet wansim-control-plane.service 2>/dev/null && control_active=1
  systemctl is-active --quiet wansim-agent.service 2>/dev/null && agent_active=1
  systemctl stop wansim-control-plane.service wansim-agent.service >/dev/null 2>&1 || true
  if ! tar -C / -xzpf "$archive"; then
    log_warn "La restauración falló; recuperando el respaldo de seguridad."
    tar -C / -xzpf "$safety" || die "Fallaron la restauración y su recuperación; respaldo de seguridad: $safety"
    [[ "$agent_active" == 0 ]] || systemctl start wansim-agent.service
    [[ "$control_active" == 0 ]] || systemctl start wansim-control-plane.service
    die "No se pudo restaurar $archive; se recuperó el estado previo."
  fi
  [[ "$agent_active" == 0 ]] || systemctl start wansim-agent.service
  [[ "$control_active" == 0 ]] || systemctl start wansim-control-plane.service
  log_ok "Respaldo restaurado: $archive"
}
