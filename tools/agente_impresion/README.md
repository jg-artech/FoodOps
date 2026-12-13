# Agente de impresión de tienda

Programa que corre en la PC de cada tienda. Cada pocos segundos le pregunta
al backend de FoodOps si hay trabajos de impresión para su tienda, los manda
a la impresora térmica por la red local (ESC/POS, puerto 9100) y reporta el
resultado. Diseño completo: `docs/DISENO_IMPRESION.md`.

Hace falta porque el backend (en la nube) no puede alcanzar la IP privada
de la impresora, y el navegador no puede abrir un socket TCP crudo.

- Solo biblioteca estándar de Python 3.10+ (sin `pip install`).
- Tres tipos de trabajo: `ticket` (JSON de la orden → ESC/POS),
  `ticket_vuelto` (vuelto de una orden, al confirmar la entrega del
  vendedor; migración 019) y `abrir_cajon` (pulso `1B 70 00 19 FA`,
  probado en la AON PR-350WF).
- Un agente anterior a `ticket_vuelto` reporta esos trabajos como error
  ("Tipo de trabajo desconocido") y el vuelto queda pendiente de preparar
  en Caja. Actualizar `agente.py` y `escpos.py` en la PC de la tienda y
  probar el ticket de vuelto en papel antes de desplegar el backend 019.
- Un solo papel por orden (2026-12-13): desde este cambio, el backend manda
  el `ticket_vuelto` con la orden completa (`"orden"` y `"vuelto"`), y cada
  producto trae `producto_base` y `componentes`, el detalle que muestra
  Cocina. Este agente lo imprime como ticket detallado, con los componentes
  bajo cada producto y "VUELTO: Q__" al final. Un agente anterior solo lee
  `"vuelto"` y saca el ticket de vuelto chico, sin detalle: hay que
  actualizar `escpos.py` en la tienda y probar con `--unico`.
- El backend nunca manda HTML: el agente arma los bytes a partir del JSON.

## Configuración (solo variables de entorno)

| Variable | Obligatoria | Default | Qué es |
|---|---|---|---|
| `FOODOPS_API_URL` | sí | | URL base del backend, p. ej. `https://foodops.ejemplo.com` |
| `FOODOPS_AGENTE_TOKEN` | sí | | Token de la tienda (ver abajo). Secreto: no lo pegue en chats ni en el repo. |
| `FOODOPS_IMPRESORA_IP` | sí | | IP de la impresora en la red local de la tienda |
| `FOODOPS_IMPRESORA_PUERTO` | no | `9100` | Puerto ESC/POS |
| `FOODOPS_POLL_SEGUNDOS` | no | `5` | Cada cuánto pregunta al backend (recomendado 5–10) |
| `FOODOPS_TIMEOUT_SOCKET` | no | `5` | Timeout de conexión a la impresora (s) |
| `FOODOPS_TIMEOUT_HTTP` | no | `10` | Timeout de cada request al backend (s) |
| `FOODOPS_ANCHO_COLUMNAS` | no | `42` | Caracteres por línea (42 para papel de 80 mm, 32 para 58 mm) |
| `FOODOPS_NOMBRE_NEGOCIO` | no | `Asados a la Leña` | Encabezado del ticket |
| `FOODOPS_ARCHIVO_LOG` | no | sin consola (`pythonw.exe`): `%LOCALAPPDATA%\FoodOpsAgente\agente.log`; con consola: la consola | Archivo de log (rotativo, 5 archivos de 5 MB). |
| `FOODOPS_ARCHIVO_IMPRESOS` | no | Windows: `%LOCALAPPDATA%\FoodOpsAgente\impresos.json`; otros: `~/.local/state/foodops-agente/impresos.json` | Registro local de trabajos ya impresos (ver "No reimprimir tras un reinicio"). Debe quedar fuera del repo y de la carpeta del ejecutable. |

## Token de la tienda

Lo genera un `admin` o `gerente_general`:

```
POST /api/puntos-venta/{punto_id}/regenerar-token-agente
```

La respuesta trae el token **una sola vez**: el backend solo guarda su
sha256. Si se pierde o se filtra, se regenera: el anterior queda revocado
al instante y el agente que lo use empieza a recibir 401 (lo registra en el
log y reintenta cada 60 s hasta que se actualice la variable).

## Ejecutar

Desde la carpeta `tools/`:

```
cd tools
python -m agente_impresion
```

Con `python.exe` el log sale en la consola. Con `pythonw.exe` (sin
consola) va al archivo de `FOODOPS_ARCHIVO_LOG` o, por defecto, a
`%LOCALAPPDATA%\FoodOpsAgente\agente.log`.

## Activar una tienda

En `puntos_venta` (hoy por SQL; no hay pantalla todavía):

- `impresora_activa = true`: el backend acepta trabajos `ticket` de esa
  tienda. Con `false`, `POST /api/impresion/ticket` responde 409 y el
  frontend sigue usando `window.print()`.
- `cajon_activo = true`: `confirmar-cobro` encola la apertura automática del
  cajón y se habilita el botón manual. Con `false` nunca se genera
  `abrir_cajon` para esa tienda.

## Comportamiento ante fallos

- **Agente apagado**: los trabajos quedan `pendiente` y se imprimen cuando
  vuelva. La venta nunca se bloquea.
- **Impresora falla** (sin papel, apagada): el trabajo queda en `error` con
  el detalle, y se puede reintentar desde el sistema.
- **El agente se cae a media impresión**: a los 30 s el backend vuelve a
  entregar el trabajo.
- **Imprimió pero no pudo reportar** (red caída o reinicio del agente): ver
  la sección siguiente.
- **Apertura de cajón vieja**: un `abrir_cajon` creado hace más de 120 s ya
  no se entrega; el backend lo marca `error = "caducado"` y el agente nunca
  recibe el pulso.
- Los textos de la orden se limpian de caracteres de control antes de
  imprimir: un nombre o nota no puede inyectar comandos a la impresora.

## No reimprimir tras un reinicio

El backend reentrega a los 30 s un trabajo que no recibió resultado (para
no perderlo si el agente se cae antes de imprimir). Para que eso no duplique
un ticket ni vuelva a abrir el cajón, el agente guarda en
`FOODOPS_ARCHIVO_IMPRESOS` el id de cada trabajo impreso con éxito,
**después de imprimir y antes de reportar** (escritura atómica). Si recibe
un id que ya está ahí, solo reporta `ok`, sin imprimir.

Los trabajos que fallaron no se registran: si alguien los reintenta desde
el sistema, se vuelven a imprimir. El archivo guarda los últimos 5000 ids.
Queda una ventana mínima sin cubrir: si el proceso muere justo entre el
envío a la impresora y la escritura del archivo, ese trabajo se imprime
otra vez.

## Pruebas

`tests/unit/test_agente_impresion.py`, con impresora mock (en memoria y un
servidor TCP en 127.0.0.1). Ninguna prueba toca una impresora real.

Prueba física del corte de papel (sin backend ni token), desde `tools\`:

```
python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --mostrar
python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA>
python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --sin-corte
python -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> --unico
```

El segundo imprime un ticket con los mismos bytes que el agente (termina en
`1B 64 04 1D 56 00`); el tercero es el control, sin avance ni corte. El
cuarto imprime el ticket único de una orden con vuelto: Combo Familiar con
sus componentes y "VUELTO: Q5.00", en un solo papel.

## Arranque automático en Windows (tarea programada)

`instalar_tarea.ps1` crea (o reemplaza) la tarea programada
`FoodOpsAgenteImpresion`, que arranca el agente al iniciar sesión el usuario
que la instala:

```
cd <carpeta>\tools\agente_impresion
powershell -ExecutionPolicy Bypass -File .\instalar_tarea.ps1
powershell -ExecutionPolicy Bypass -File .\instalar_tarea.ps1 -PythonExe "C:\ruta\python.exe"
powershell -ExecutionPolicy Bypass -File .\instalar_tarea.ps1 -Desinstalar
```

- Antes de instalarla, defina las variables obligatorias como variables de
  entorno **de su cuenta de usuario** (la tarea no ve las de una ventana
  de PowerShell abierta). El script solo comprueba que existan y muestra
  su nombre, nunca el valor; si falta alguna, se detiene sin crear nada.
- **Corre sin ventana**: usa `pythonw.exe` (junto al `python.exe` elegido)
  con `tools\` como directorio de trabajo. Si no hay `pythonw.exe`, lanza
  `python.exe` oculto desde `powershell.exe -WindowStyle Hidden` (puede
  verse un parpadeo al iniciar sesión).
- **El log lo escribe el propio agente** en
  `%LOCALAPPDATA%\FoodOpsAgente\agente.log` (o en `FOODOPS_ARCHIVO_LOG`),
  rotativo: 5 archivos de hasta 5 MB. Ahí van también los errores no
  controlados. Como no hay consola, **para ver qué hace el agente se revisa
  el log**: `Get-Content -Wait -Tail 20 "$env:LOCALAPPDATA\FoodOpsAgente\agente.log"`.
- Reintenta cada minuto (hasta 999 veces) si falla, sigue con batería y no
  tiene límite de tiempo.
- Arranca al **iniciar sesión**: la PC tiene que entrar sola a la cuenta de
  Windows (inicio de sesión automático) o alguien tiene que iniciar sesión
  después de cada reinicio.
- Detener: `Stop-ScheduledTask -TaskName FoodOpsAgenteImpresion`.
  Arrancar sin reiniciar: `Start-ScheduledTask -TaskName FoodOpsAgenteImpresion`.
  Estado: `Get-ScheduledTask -TaskName FoodOpsAgenteImpresion | Get-ScheduledTaskInfo`.

**Qué está probado y qué no**: en Windows 10/11 se probó el agente con
`pythonw.exe` fuera de la tarea (escribe el log en UTF-8, registra el error
de configuración y los reintentos, no escribe el token). La tarea
programada en sí **no se probó**: del script solo se revisó la sintaxis y
que existan los parámetros de los cmdlets. Ver
`docs/RUNBOOK_ACTIVAR_CENTRO.md`.

## Pendiente (fase de empaquetado)

Ejecutable Windows (`pyinstaller`) y, si hace falta que corra sin sesión
iniciada, instalación como servicio.
