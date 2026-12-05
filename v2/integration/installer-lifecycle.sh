#!/usr/bin/env bash
set -Eeuo pipefail

ROOT=/vagrant
source /etc/os-release
SLUG="${ID:-linux}-${VERSION_ID:-unknown}"
REPORT_DIR="$ROOT/test-results/vagrant/$SLUG"
REPORT="$REPORT_DIR/installer-lifecycle.log"
BACKUP="$REPORT_DIR/wansim-lifecycle-backup.tar.gz"
SUPPORT="$REPORT_DIR/wansim-support.tar.gz"
TLS_DIR=/root/wansim-acceptance-tls
V1_REFERENCE=/root/WAN_SIM-v1.119-stable
WANSIM=/usr/local/bin/wansim

[[ "${EUID:-$(id -u)}" -eq 0 ]] || { printf 'Esta prueba requiere root.\n' >&2; exit 1; }
install -d -m 0755 "$REPORT_DIR"
exec > >(tee "$REPORT") 2>&1

# Identifica la fase del ciclo de instalación en la salida de la prueba.
phase() { printf '\n=== %s ===\n' "$1"; }

if [[ -f /.dockerenv ]]; then
  phase "Preparación de Docker anidado"
  install -d -m 0755 /etc/docker
  printf '{"storage-driver":"vfs"}\n' > /etc/docker/daemon.json
fi

phase "Instalación nueva"
"$ROOT/install-v2.sh" install --non-interactive --https self-signed
systemctl is-active --quiet wansim-backup.timer
systemctl is-enabled --quiet wansim-backup.timer
"$WANSIM" doctor --export "$REPORT_DIR/doctor-install.txt"

phase "Referencia de retorno a V1.119"
# Prefer the local /vagrant mount (offline; the runner checks out with fetch-depth: 0,
# so all tags are present). Fall back to network with retries.
# HOME may be unset under `vagrant docker-exec`; git needs it for the global config,
# and safe.directory must cover both the worktree and its .git (dubious ownership).
export GIT_TERMINAL_PROMPT=0
export HOME="${HOME:-/root}"
git config --global --add safe.directory "$ROOT" 2>/dev/null || true
git config --global --add safe.directory "$ROOT/.git" 2>/dev/null || true
printf 'Tags v1.119-stable en el mount local: '
git -c safe.directory='*' -C "$ROOT" tag -l 'v1.119-stable' || true
reference_ok=0
for attempt in 1 2 3; do
  rm -rf "$V1_REFERENCE"
  if git -c safe.directory='*' clone --quiet --branch v1.119-stable --depth 1 "file://$ROOT" "$V1_REFERENCE" >>"$REPORT" 2>&1; then
    reference_ok=1
    break
  fi
  if mkdir -p "$V1_REFERENCE" && git -c safe.directory='*' -C "$ROOT" archive --format=tar v1.119-stable 2>>"$REPORT" | tar -x -C "$V1_REFERENCE"; then
    reference_ok=1
    break
  fi
  if git -c safe.directory='*' clone --quiet --branch v1.119-stable --depth 1 https://github.com/Ryuz-crypto/WAN_SIM.git "$V1_REFERENCE" >>"$REPORT" 2>&1; then
    reference_ok=1
    break
  fi
  sleep 5
done
[[ "$reference_ok" -eq 1 ]] || { printf 'No se pudo obtener la referencia v1.119-stable (ver detalle en %s).\n' "$REPORT" >&2; exit 1; }
if [ -d "$V1_REFERENCE/.git" ]; then
  [[ "$(git -c safe.directory='*' -C "$V1_REFERENCE" describe --tags --exact-match)" == "v1.119-stable" ]]
else
  [[ -n "$(git -c safe.directory='*' -C "$ROOT" rev-parse 'v1.119-stable^{commit}')" ]]
fi
bash -n "$V1_REFERENCE/WANsim2.sh"

phase "Respaldo consistente"
"$WANSIM" backup "$BACKUP"
[[ -s "$BACKUP" && -s "${BACKUP}.sha256" ]]

phase "Fallo inducido y rollback del instalador"
set +e
WANSIM_TEST_FAIL_PHASE=after-backup-timer "$ROOT/install-v2.sh" repair --non-interactive
failure_status=$?
set -e
[[ "$failure_status" -ne 0 ]] || { printf 'El fallo inducido no interrumpió repair.\n' >&2; exit 1; }
latest_transaction="$(find /var/lib/wansim-installer/transactions -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -nr | head -n 1 | cut -d' ' -f2-)"
grep -q '^ROLLED_BACK' "$latest_transaction/status"
systemctl is-active --quiet wansim-backup.timer
systemctl is-enabled --quiet wansim-backup.timer
"$WANSIM" doctor --export "$REPORT_DIR/doctor-rollback.txt"

phase "Reparación y reinicio"
install -d -m 0700 "$TLS_DIR"
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 3 -subj '/CN=WAN_SIM Acceptance CA' \
  -keyout "$TLS_DIR/ca.key" -out "$TLS_DIR/ca.crt" >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes -subj '/CN=localhost' \
  -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr" >/dev/null 2>&1
printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > "$TLS_DIR/server.ext"
openssl x509 -req -sha256 -days 2 -in "$TLS_DIR/server.csr" \
  -CA "$TLS_DIR/ca.crt" -CAkey "$TLS_DIR/ca.key" -CAcreateserial \
  -extfile "$TLS_DIR/server.ext" -out "$TLS_DIR/server.crt" >/dev/null 2>&1
"$ROOT/install-v2.sh" repair --non-interactive --https pem \
  --tls-cert "$TLS_DIR/server.crt" --tls-key "$TLS_DIR/server.key"
"$WANSIM" restart
"$WANSIM" doctor --export "$REPORT_DIR/doctor-repair.txt"
curl --fail --silent --show-error --cacert "$TLS_DIR/ca.crt" https://localhost/health >/dev/null

phase "Reinicio del agente y recuperación del panel"
agent_directory_inode="$(stat -c %i /run/wansim)"
systemctl restart wansim-agent.service
[[ "$(stat -c %i /run/wansim)" == "$agent_directory_inode" ]]
for _ in {1..60}; do
  if systemctl is-active --quiet wansim-control-plane.service && \
     curl --fail --silent --max-time 3 --cacert "$TLS_DIR/ca.crt" https://localhost/health >/dev/null; then
    break
  fi
  sleep 2
done
systemctl is-active --quiet wansim-control-plane.service
curl --fail --silent --show-error --cacert "$TLS_DIR/ca.crt" https://localhost/health >/dev/null

phase "Seguridad del plano de control"
operator_key="$(sed -n 's/^WANSIM_V2_API_KEY="\(.*\)"$/\1/p' /etc/wansim/wansim.env)"
[[ ${#operator_key} -ge 24 ]]
/opt/wansim/agent/venv/bin/python "$ROOT/v2/integration/control_plane_acceptance.py" \
  https://127.0.0.1 "$operator_key" /var/lib/wansim/state.db
"$WANSIM" support-bundle "$SUPPORT"
[[ -s "$SUPPORT" && -s "${SUPPORT}.sha256" ]]
if tar -xOzf "$SUPPORT" | grep -Fq '123456:acceptance-telegram-token'; then
  printf 'El bundle de soporte expuso el token Telegram de aceptación.\n' >&2
  exit 1
fi

phase "Transacción real del agente en interfaces desechables"
PYTHONPATH="$ROOT/v2/backend" /opt/wansim/agent/venv/bin/python "$ROOT/v2/integration/host_apply.py"
curl --fail --silent --show-error --cacert "$TLS_DIR/ca.crt" https://localhost/health >/dev/null

phase "Restauración validada"
"$WANSIM" restore "$BACKUP"
"$WANSIM" doctor --export "$REPORT_DIR/doctor-restore.txt"

phase "Desinstalación conservadora"
"$WANSIM" uninstall
[[ -d /etc/wansim && -d /var/lib/wansim ]]
[[ ! -e /usr/local/bin/wansim && ! -d /opt/wansim ]]
if systemctl is-active --quiet wansim-backup.timer; then
  printf 'El timer de respaldo siguió activo después de desinstalar.\n' >&2
  exit 1
fi
[[ ! -e /etc/systemd/system/wansim-backup.timer && ! -e /etc/systemd/system/wansim-backup.service ]]

phase "Reinstalación desde datos conservados"
"$ROOT/install-v2.sh" repair --non-interactive
"$WANSIM" doctor --export "$REPORT_DIR/doctor-reinstall.txt"

phase "Desinstalación total"
"$WANSIM" uninstall --purge
[[ ! -e /etc/wansim && ! -e /var/lib/wansim && ! -e /opt/wansim && ! -e /usr/local/bin/wansim ]]
find /var/backups/wansim -maxdepth 1 -type f -name '*.tar.gz' -print -quit | grep -q .
if [ -d "$V1_REFERENCE/.git" ]; then
  [[ "$(git -c safe.directory='*' -C "$V1_REFERENCE" describe --tags --exact-match)" == "v1.119-stable" ]]
fi
bash -n "$V1_REFERENCE/WANsim2.sh"

printf '\nPASS: ciclo integral completado en %s %s.\n' "${PRETTY_NAME:-$ID}" "$(uname -m)"
