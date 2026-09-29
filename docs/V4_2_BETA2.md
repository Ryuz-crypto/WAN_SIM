# WAN_SIM v4.2.0 Beta 2

`v4.2.0-beta.2` corrige la respuesta de la vista humana introducida en Beta 1.

El diagrama conserva los nodos EdgeConnect, interfaces `ensX`, Engine, VLAN e ISP, pero usa el ancho del panel como referencia. Cuando no hay espacio horizontal suficiente, los nodos se ordenan verticalmente dentro del panel y no desplazan la página completa.

La versión estable recomendada para producción continúa siendo `v4.1.0-stable`.

```bash
git clone --branch v4.2.0-beta.2 --depth 1 https://github.com/Ryuz-crypto/WAN_SIM.git WAN_SIM-v4-beta
cd WAN_SIM-v4-beta
chmod +x install-v2.sh
sudo ./install-v2.sh install
```
