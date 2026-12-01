# WAN_SIM 2 Control Plane

La instalación soportada del plano de control se realiza desde la raíz del repositorio:

```bash
sudo ./install-v2.sh install
```

El instalador prepara Docker Engine, Compose, FastAPI, ReactUI, Nginx, SQLite, TLS, el agente nativo y los servicios `systemd`. FastAPI y ReactUI no reciben privilegios de red. Las operaciones se envían al agente del host mediante `/run/wansim/agent.sock`, con permisos de grupo y firma HMAC por solicitud.

## Componentes

- `docker-compose.yml`: FastAPI, ReactUI, proxy y almacenamiento persistente en `/var/lib/wansim`.
- `docker-compose.https.yml`: listener TLS y redirección HTTP a HTTPS.
- `/etc/wansim/wansim.env`: secretos y parámetros de ejecución, modo `0640`.
- `/etc/wansim/certs`: `fullchain.pem` y `privkey.pem` normalizados.
- `/opt/wansim/control-plane`: copia administrada por el instalador.

El modo inicial es `dry-run`. El modo host sólo se habilita explícitamente con `--host-apply` en un servidor de laboratorio dedicado.

## Persistencia del estado

Toda la configuración vive en SQLite bajo `WANSIM_V2_DATA_DIR` (`/var/lib/wansim` en la instalación systemd) montado en `/data` del contenedor. Para no perder nada al reiniciar:

- No ejecutes `docker compose down -v` ni elimines el volumen/bind de `/data`: ahí están `state.db`, `secret.key` y `api.key`.
- Asegura que `WANSIM_DATA_DIR` apunte a almacenamiento persistente (no tmpfs); el panel **Doctor** avisa con `persistence: error` si detecta un sistema de archivos efímero.
- El instalador habilita `wansim-backup.timer` (respaldo diario consistente en `/var/backups/wansim`); también puedes ejecutar `sudo wansim backup` manualmente antes de actualizar.

En instalaciones con systemd, el panel espera al agente durante el arranque. Para una topología aplicada en modo host, WAN_SIM comprueba periódicamente su estado en el kernel. Si detecta la misma configuración incompleta en dos revisiones consecutivas, intenta recuperar el Bridge o L3/NAT guardado en SQLite. El resultado queda en los logs del plano de control y la recuperación exitosa aparece en Auditoría.

## Operación Manual De Emergencia

Los servicios normales se administran con `systemd`:

```bash
sudo systemctl status wansim-agent wansim-control-plane
sudo systemctl restart wansim-agent wansim-control-plane
sudo ./install-v2.sh doctor
```

No ejecutes Compose directamente desde el repositorio: el servicio usa la copia versionada en `/opt/wansim/control-plane` y las credenciales protegidas de `/etc/wansim/wansim.env`.
