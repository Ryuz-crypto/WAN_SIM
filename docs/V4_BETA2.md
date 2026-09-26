# WAN_SIM V4 Beta 2

`v4.0.0-beta.2` abre la rama V4 pública. La versión recomendada para producción permanece en `v3.0.0-stable`.

## Instalación

```bash
git clone --branch v4.0.0-beta.2 --depth 1 https://github.com/Ryuz-crypto/WAN_SIM.git WAN_SIM-v4
cd WAN_SIM-v4
chmod +x install-v2.sh
sudo ./install-v2.sh install
```

## Cambios principales

- Configuraciones guardadas visibles, ocultas o eliminables según su estado e historial.
- Certificados PEM separados, PEM bundle, PFX/PKCS12 y DER cargables desde ReactUI.
- Validación TLS, respaldo del certificado anterior y recarga controlada del proxy.
- Colores e icono personalizables con identidad y atribución permanentes.
- Marca `RYUZ WAN SIM - Panel de Control`, `Powered by 200BN · Emilio Abundis`.

Regreso a la versión estable:

```bash
sudo wansim rollback-version v3.0.0-stable
```
