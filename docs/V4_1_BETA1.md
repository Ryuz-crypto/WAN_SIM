# WAN_SIM V4.1 Beta 1

`v4.1.0-beta.1` es una versión pública de evaluación. La versión recomendada para producción continúa siendo `v3.0.1-stable`.

## Actualizar desde V4 Beta 3

```bash
sudo wansim backup
sudo wansim upgrade v4.1.0-beta.1
sudo wansim doctor
```

## Funciones principales

- Purga administrativa de configuraciones inactivas y borrado individual de snapshots, siempre con confirmación exacta y auditoría.
- Autodetección de Bot y Chat ID de Telegram a partir del token después de recibir `/start`.
- Menú de Telegram para estado, interfaces y perfiles Netem, limitado por permisos.
- Telemetría visual de tráfico y degradación actualizada cada dos segundos.
- Captura PCAP mediante el agente host con filtros estructurados, límite de tamaño y duración, descarga y borrado.
- Retención PCAP automática de siete días en `/var/lib/wansim/captures`.
- Personalización de nombre, mensaje de login, tipografía, colores e imagen, conservando la atribución del autor.

Las capturas requieren `tcpdump`; el instalador lo agrega automáticamente. Para volver a producción estable:

```bash
sudo wansim rollback-version v3.0.1-stable
```
