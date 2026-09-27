# WAN_SIM v4.1.0 Beta 2

Esta revisión corrige la recepción de botones de Telegram en instalaciones Ubuntu sin URL pública.

- Los bots sin webhook usan polling automático desde el control plane.
- Sólo se requiere el token; el Chat ID continúa detectándose después de enviar `/start`.
- Los clics se confirman inmediatamente y cada actualización se procesa una sola vez.
- Los webhooks HTTPS siguen disponibles como transporte avanzado opcional.
- Los bots existentes adoptan polling automáticamente al reiniciar el servicio.
- Un bot con webhook puede volver al modo local mediante **Usar polling**.

## Actualizar En Ubuntu

```bash
sudo wansim backup
sudo wansim upgrade v4.1.0-beta.2
sudo wansim doctor
```

Después abre **Telegram**, pulsa **Probar menú** y utiliza los botones. La columna **Recepción** debe indicar `Polling automático` si no configuraste un webhook.
