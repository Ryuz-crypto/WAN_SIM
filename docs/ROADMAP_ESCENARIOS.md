# Escenarios reproducibles de WAN_SIM

Cada entrega se valida en una PR antes de integrarla en `main`.

| Entrega | Alcance |
|---|---|
| [1](https://github.com/Ryuz-crypto/WAN_SIM/pull/11) | Perfiles por fases, ejecución en ReactUI, historial y recuperación de Netem. |
| [2](https://github.com/Ryuz-crypto/WAN_SIM/pull/12) | Cliente de medición, RTT ICMP, pérdida, disponibilidad HTTP y exportación JSON/CSV. |
| [3](https://github.com/Ryuz-crypto/WAN_SIM/pull/13) | CLI para ejecutar y evaluar escenarios en integraciones y CI. |
| [4](https://github.com/Ryuz-crypto/WAN_SIM/pull/14) | Ancho de banda, pérdida en ráfagas y parámetros por sentido. |

## Entrega 1. Escenarios por fases

Abre **Escenarios** en ReactUI, elige una interfaz y guarda el ejemplo precargado. Incluye 15 segundos normales, 30 segundos con 200 ms de latencia y 5 % de pérdida, y 15 segundos normales. Inicia el perfil guardado y consulta la fase actual en **Ejecuciones**. Puedes cancelar durante cualquier fase.

En modo `dry-run`, el historial y los temporizadores funcionan sin tocar la red. En modo `host`, el agente reserva la red para una sola ejecución. La interfaz de administración y las colas raíz que no puedan recuperarse íntegramente se rechazan antes de aplicar el escenario. El agente admite `noqueue` y configuraciones Netem simples con retardo, jitter y pérdida aleatoria en la cola raíz. El punto de recuperación reside en el directorio persistente del agente nativo, separado de los datos del plano de control.

Si se reinicia el agente durante la prueba, restaura la cola anterior y registra la ejecución como interrumpida. Si muestra **Recuperación pendiente**, revisa el error en la ejecución y, una vez corregida la causa, usa **Reintentar recuperación**. La reserva se conserva hasta verificar la restauración. El historial reciente muestra las últimas 50 ejecuciones y conserva el perfil exacto que usó cada una.

La API expone `GET/POST /api/v2/scenarios`, `PUT /api/v2/scenarios/{profile_id}`, `GET /api/v2/scenario-runs`, `POST /api/v2/scenario-runs/{profile_id}`, `GET /api/v2/scenario-runs/{run_id}` y `POST /api/v2/scenario-runs/{run_id}/cancel`. Los permisos de lectura corresponden a `viewer`. Guardar perfiles y controlar ejecuciones requiere `operator` o `admin`.

La matriz Linux verifica el caso de un agente interrumpido durante una degradación real en una interfaz virtual. Las pruebas del backend cubren los cambios de fase, cancelación, restauración fallida con reintento, exclusión mutua y preservación del perfil.

## Entrega 2. Mediciones e informes

Desde ReactUI, ejecuta un perfil en modo `host` y copia su identificador. En un cliente que atraviese la interfaz simulada, configura `WANSIM_API_KEY` y adjunta el colector con Python e `iputils-ping` disponibles.

```bash
PYTHONPATH=v2/backend python3 -m wansim_v2.scenario_probe \
  --url https://wansim.lab --run-id ID_EJECUCION \
  --icmp 198.19.20.1 --http https://app.lab/salud \
  --max-recovery-seconds 5
```

El destino ICMP y el endpoint HTTP(S) deben cruzar el enlace simulado. El plano de control debe estar accesible mediante otra ruta. El colector registra la respuesta inicial HTTP y considera exitosos los códigos `2xx`. Usa la última fase como fase de recuperación, o selecciona otro índice con `--recovery-phase`. Una sonda iniciada y terminada en fases distintas aumenta el contador de muestras sin atribuir. El informe informa cuándo faltan datos para aprobar un criterio.

Abre **Informe** desde la ejecución para revisar los resultados por fase y exportarlos en JSON o CSV. Los criterios son opcionales. La evaluación exige al menos una muestra atribuida por fase para declarar la prueba aprobada o medida. La matriz Linux comprueba que un cliente aislado vea disponibilidad inicial, pérdida total en ambas sondas y recuperación HTTP en las fases esperadas.

## Entrega 3. CLI para CI

Guarda el perfil como JSON con las claves `name`, `interface` y `phases`. Cada fase contiene `name`, `duration_seconds`, `delay_ms`, `jitter_ms` y `loss_percent`. La ejecución importa una copia sin añadir un perfil a la lista de ReactUI.

```bash
wansim scenario run perfil.json --url https://wansim.lab --apply \
  --icmp 198.19.20.1 --http https://app.lab/salud --max-recovery-seconds 5
wansim scenario status ID_EJECUCION --url https://wansim.lab
wansim scenario cancel ID_EJECUCION --url https://wansim.lab
```

Configura `WANSIM_API_KEY` como secreto del runner y `WANSIM_URL` si prefieres omitir `--url`. En un runner remoto sin instalador, usa `PYTHONPATH=v2/backend python3 -m wansim_v2.scenario_cli` con los mismos subcomandos. Ejecuta las sondas desde una ubicación que atraviese el enlace de laboratorio. Si omites `--apply`, el agente debe estar en `dry-run` y la ejecución devuelve su estado sin mediciones.

La CLI devuelve `0` si termina y cumple los criterios, `1` si algún umbral falla o faltan datos, y `2` ante errores de configuración, ejecución o restauración, incluidos los errores inesperados del cliente: en ese caso también solicita la cancelación si la ejecución ya había iniciado. Al recibir SIGINT o SIGTERM solicita cancelar la ejecución y espera la confirmación de restauración. La matriz Linux comprueba los códigos de salida de una prueba aprobada y otra fallida, y confirma que la cola anterior se restaura tras cancelar.

## Entrega 4. Emulación avanzada

Cada fase admite dos parámetros opcionales más: `rate_kbit` limita el caudal y `burst_length` fija la longitud media de las ráfagas de pérdida, en paquetes. Los parámetros de primer nivel de la fase degradan la **salida** de la interfaz, como en las entregas anteriores, por lo que los perfiles existentes conservan su comportamiento. El objeto opcional `ingress` acepta los mismos parámetros (`delay_ms`, `jitter_ms`, `loss_percent`, `burst_length` y `rate_kbit`) y degrada la **entrada**.

```json
{
  "name": "Enlace asimétrico", "interface": "wan1",
  "phases": [
    {"name": "Normal", "duration_seconds": 15},
    {"name": "Congestión", "duration_seconds": 30, "rate_kbit": 4000,
     "ingress": {"delay_ms": 80, "loss_percent": 10, "burst_length": 4, "rate_kbit": 2000}},
    {"name": "Recuperación", "duration_seconds": 15}
  ]
}
```

```bash
wansim scenario run asimetrico.json --url https://wansim.lab --apply \
  --icmp 198.19.20.1 --http https://app.lab/salud
```

Con `burst_length` mayor que 1, la pérdida sigue el modelo de Gilbert simple de netem (`loss gemodel p r`). El estado malo pierde todos los paquetes y el bueno ninguno. Se calculan `r = 1/B` y `p = L·r/(1−L)` para que la pérdida media sea `loss_percent` y la ráfaga media `burst_length`. Se rechazan las combinaciones que no puede representar, como una ráfaga sin pérdida o una pérdida demasiado alta para la ráfaga elegida. El límite de caudal usa `netem rate` en la misma cola. La cola de netem conserva su límite de 1000 paquetes, por lo que con caudales bajos aumenta la latencia por encolamiento.

Para la entrada, el agente comprueba antes de iniciar que el kernel ofrezca IFB y que la interfaz no tenga una cola `ingress` o `clsact` ajena, y por tanto ningún filtro de entrada. Después crea un IFB `wsifb<id>`, instala la cola `ingress` y un filtro `u32` con `mirred` que lo redirige, y aplica netem en el IFB. Cada recurso queda registrado en `ingress_resources` antes de crearse. Al terminar, cancelar, fallar o recuperar la ejecución tras reiniciar el agente, se retiran solo los recursos registrados. Los IFB `ifb0` e `ifb1` que el kernel crea al cargar el módulo no se modifican.

ReactUI consulta `GET /api/v2/scenario-capabilities/{interfaz}` (rol `viewer`) y muestra si la interfaz admite salida, entrada (IFB), caudal y ráfagas. **Iniciar** se desactiva cuando el perfil requiere un sentido no disponible, y el agente repite esa validación antes de crear recursos. Si no puede comprobar el soporte IFB sin modificar el host, por ejemplo cuando no hay `modprobe`, lo indica como «por confirmar» y lo verifica al crear el IFB. Un fallo en ese momento deja la ejecución como fallida y retira lo que se hubiera creado.

La matriz Linux mide el caudal TCP en ambos sentidos a través del veth emulado. El sentido limitado queda entre el 50 % y el 125 % del límite, y el opuesto supera cinco veces ese límite. También comprueba la pérdida en ráfagas con 400 ICMP a 100 pps: la pérdida debe quedar entre 5 % y 45 % y las ráfagas deben medir al menos 2 paquetes de media. Por último verifica que el IFB y la cola `ingress` desaparecen al completar, al cancelar y al reiniciar el agente durante la degradación.

**Limitaciones:** un host, una interfaz y un IFB por ejecución. La entrada se emula después de que el paquete llega a la interfaz, de modo que no reduce la carga del enlace físico. `rate_kbit` es un límite de netem y no un modelador jerárquico: no hay clases ni prioridades. Cuando una fase retira el caudal o la pérdida en ráfagas de la anterior, el agente recrea su cola porque `tc qdisc replace` conservaría esos atributos; durante ese instante el sentido afectado no tiene degradación.
