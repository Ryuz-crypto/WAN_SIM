#!/usr/bin/env bash

# Descarga la etiqueta oficial, crea un respaldo y ejecuta el instalador de esa versión.
update_to_release() (
  local release="$1" temp current
  [[ "$release" =~ ^v([2-9]|[1-9][0-9]+)\.[0-9]+\.[0-9]+(-(prestable|stable|beta\.[0-9]+|rc\.[0-9]+))?$ ]] || die "Versión no permitida. Usa una etiqueta oficial V2 o posterior publicada."
  current="v$(cat "$WANSIM_ETC_DIR/version" 2>/dev/null || printf unknown)"
  [[ "$current" != "$release" ]] || { log_ok "WAN_SIM ya está en $release."; return 0; }
  temp="$(mktemp -d /tmp/wansim-update.XXXXXX)"
  trap 'rm -rf -- "$temp"' EXIT
  python3 "$SOURCE_DIR/v2/backend/wansim_v2/github_updates.py" download "$release" "$temp/source"
  create_backup >/dev/null
  if ! "$temp/source/install-v2.sh" update --non-interactive; then
    die "La actualización a $release falló; el instalador ejecutó rollback."
  fi
  install -d -m 0700 "$WANSIM_INSTALLER_STATE_DIR"
  printf '%s\n' "$current" > "$WANSIM_INSTALLER_STATE_DIR/previous-version"
  chmod 0600 "$WANSIM_INSTALLER_STATE_DIR/previous-version"
  log_ok "Actualización completada: $current -> $release"
)

# Recupera una instalación anterior mediante su respaldo.
rollback_version() {
  local release="${1:-}"
  [[ -n "$release" ]] || release="$(cat "$WANSIM_INSTALLER_STATE_DIR/previous-version" 2>/dev/null || true)"
  [[ -n "$release" ]] || die "No existe una versión anterior registrada; indica una etiqueta explícita."
  log_warn "Se restaurará el software a $release conservando datos mediante migración y respaldo."
  update_to_release "$release"
}
