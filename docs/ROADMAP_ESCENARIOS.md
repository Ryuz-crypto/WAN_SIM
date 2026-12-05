# Escenarios reproducibles de WAN_SIM

Cada entrega se valida en una PR antes de integrarla en `main`.

| Entrega | Alcance |
|---|---|
| [1](https://github.com/Ryuz-crypto/WAN_SIM/pull/11) | Perfiles por fases, ejecución en ReactUI, historial y recuperación de Netem. |
| [2](https://github.com/Ryuz-crypto/WAN_SIM/pull/12) | Cliente de medición, RTT ICMP, pérdida, disponibilidad HTTP y exportación JSON/CSV. |
| [3](https://github.com/Ryuz-crypto/WAN_SIM/pull/13) | CLI para ejecutar y evaluar escenarios en integraciones y CI. |
| 4 | Ancho de banda, pérdida en ráfagas y parámetros por sentido. |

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
