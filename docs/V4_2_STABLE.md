# WAN_SIM v4.2.0 Stable

`v4.2.0-stable` es la versión recomendada para producción. Incluye las mejoras validadas de la línea V4: diagrama técnico y vista humana responsiva, foco seleccionable de telemetría, guía de actualización, interfaz multilenguaje y acceso directo al patrocinio oficial.

## Instalar

```bash
git clone --branch v4.2.0-stable --depth 1 https://github.com/Ryuz-crypto/WAN_SIM.git WAN_SIM-v4
cd WAN_SIM-v4
chmod +x install-v2.sh
sudo ./install-v2.sh install
```

## Actualizar o volver

```bash
sudo wansim backup
sudo wansim upgrade v4.2.0-stable
sudo wansim doctor
```

Para volver al estable V4 anterior, conserva el respaldo y ejecuta:

```bash
sudo wansim rollback-version v4.1.0-stable
```
