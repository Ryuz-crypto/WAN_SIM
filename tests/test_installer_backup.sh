#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

# shellcheck source=../installer/common.sh
source "$ROOT/installer/common.sh"
# shellcheck source=../installer/backup.sh
source "$ROOT/installer/backup.sh"

mkdir -p "$TEMP_DIR/root/etc/wansim"
printf 'schemaVersion: 1\n' > "$TEMP_DIR/root/etc/wansim/config.yaml"
tar -C "$TEMP_DIR/root" -czpf "$TEMP_DIR/valid.tar.gz" etc/wansim
(cd "$TEMP_DIR" && sha256sum valid.tar.gz > valid.tar.gz.sha256)
validate_backup_archive "$TEMP_DIR/valid.tar.gz"

cp "$TEMP_DIR/valid.tar.gz" "$TEMP_DIR/tampered.tar.gz"
sed 's/valid\.tar\.gz/tampered.tar.gz/' "$TEMP_DIR/valid.tar.gz.sha256" > "$TEMP_DIR/tampered.tar.gz.sha256"
printf 'alterado\n' >> "$TEMP_DIR/tampered.tar.gz"
if (validate_backup_archive "$TEMP_DIR/tampered.tar.gz" >/dev/null 2>&1); then
  printf 'Se aceptó un respaldo con checksum inválido.\n' >&2
  exit 1
fi

cp "$TEMP_DIR/valid.tar.gz" "$TEMP_DIR/no-checksum.tar.gz"
if (validate_backup_archive "$TEMP_DIR/no-checksum.tar.gz" >/dev/null 2>&1); then
  printf 'Se aceptó un respaldo sin checksum.\n' >&2
  exit 1
fi

# El respaldo de SQLite se toma en caliente: con la base abierta y filas aún en el WAL, la copia las incluye.
python3 - "$TEMP_DIR/live.db" "$TEMP_DIR/copy.db" "$ROOT" <<'PY'
import sqlite3, subprocess, sys
live, copy, root = sys.argv[1:4]
db = sqlite3.connect(live)
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA wal_autocheckpoint=0")
db.execute("CREATE TABLE configurations (id TEXT)")
for name in ("activa", "en-wal", "sin-checkpoint"):
    db.execute("INSERT INTO configurations VALUES (?)", (name,))
    db.commit()
subprocess.run(["bash", "-c", f'source "{root}/installer/common.sh"; source "{root}/installer/backup.sh"; snapshot_state_database "{live}" "{copy}"'], check=True)
rows = [row[0] for row in sqlite3.connect(copy).execute("SELECT id FROM configurations ORDER BY rowid")]
assert rows == ["activa", "en-wal", "sin-checkpoint"], rows
PY

# create_backup ya no detiene el plano de control (el timer Persistent lo tiraba tras cada arranque).
if sed -n '/^create_backup() {/,/^}/p' "$ROOT/installer/backup.sh" | grep -q 'systemctl'; then
  printf 'create_backup no debe detener ni iniciar servicios.\n' >&2
  exit 1
fi

printf 'Validación de respaldos aprobada.\n'
