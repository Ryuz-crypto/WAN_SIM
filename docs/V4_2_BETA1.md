# WAN_SIM v4.2.0 Beta 1

`v4.2.0-beta.1` es la entrega pública de evaluación posterior a `v4.1.0-stable`.

Incluye la vista alternable de topología técnica y humana, el foco seleccionable de telemetría y la guía de decisión de versiones. No cambia la aplicación L2/L3, Netem, DHCP, Telegram ni el mecanismo de rollback.

## Cuándo Usarla

Úsala para validar la lectura del diseño y la visualización de tráfico. Para producción, la versión recomendable continúa siendo `v4.1.0-stable`.

## Instalar

```bash
git clone --branch v4.2.0-beta.1 --depth 1 https://github.com/Ryuz-crypto/WAN_SIM.git WAN_SIM-v4-beta
cd WAN_SIM-v4-beta
chmod +x install-v2.sh
sudo ./install-v2.sh install
```

## Retorno

El instalador conserva respaldos transaccionales. Antes de volver, crea un respaldo:

```bash
sudo wansim backup
sudo wansim rollback-version v4.1.0-stable
sudo wansim doctor
```
