# Automatización

Desde 0.6, la pestaña **Pipelines** permite ejecutar ahora, repetir por
intervalo o monitorear un archivo. El monitor revisa el tamaño y la fecha de
modificación cada cinco segundos y espera dos lecturas iguales. Un archivo
ausente al configurar el monitor dispara una ejecución cuando aparece y se
estabiliza. Si ya existía, un cambio posterior dispara la ejecución.

El resultado y los informes HTML y JSON quedan en `runs/<id>` dentro de la
carpeta de datos. El historial registra ejecuciones manuales, programadas y
disparadas por archivo, incluidas las que fallaron. Un mismo pipeline solo puede
tener una ejecución activa. Tras un cierre abrupto, confirmá que el proceso
terminó y usá **Marcar interrumpida…** o el comando `recover` con el ID de la ejecución.

Para automatizar con la ventana cerrada, usá **Proyecto → Abrir carpeta de
datos** para conocer la carpeta del catálogo y reemplazá la ruta de ejemplo:

```powershell
.\.venv\Scripts\python.exe -m dataqualitylab.automation --root "C:\ruta\catalogo" list
.\.venv\Scripts\python.exe -m dataqualitylab.automation --root "C:\ruta\catalogo" run ID_DEL_PIPELINE
.\.venv\Scripts\python.exe -m dataqualitylab.automation --root "C:\ruta\catalogo" watch
```

`watch` mantiene un proceso de monitoreo local. Para ejecutar una pasada
desde el Programador de tareas de Windows, registrá el ejecutable absoluto
de la venv con los argumentos `-m dataqualitylab.automation --root "C:\ruta\catalogo" tick`.
Con `tick`, el debounce del monitor de archivos requiere dos invocaciones
consecutivas. Los vencimientos atrasados se consolidan en una ejecución.

## Calendario de monitores SQL

Usá `dataqualitylab.monitoring` con los mismos comandos de automatización.
Hay un calendario separado para los monitores de SQLite y PostgreSQL. Estos
comandos listan monitores, ejecutan uno al instante y mantienen un proceso
local, respectivamente:

```powershell
.\.venv\Scripts\python.exe -m dataqualitylab.monitoring --root "C:\ruta\catalogo" list
.\.venv\Scripts\python.exe -m dataqualitylab.monitoring --root "C:\ruta\catalogo" run ID_DEL_MONITOR
.\.venv\Scripts\python.exe -m dataqualitylab.monitoring --root "C:\ruta\catalogo" watch
```

En el Programador de tareas de Windows usá `tick` para revisar los vencimientos
una vez por invocación. La aplicación y la CLI comparten el historial y evitan
solapar ejecuciones del mismo monitor. Tras un cierre abrupto, podés marcar
una ejecución como interrumpida desde el historial o con `recover ID_DE_EJECUCIÓN`.
