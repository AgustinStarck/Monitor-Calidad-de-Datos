# Pruebas

Ejecutar `python -m pytest` y `python -m ruff check .`. Las pruebas usan copias
temporales, datos de referencia pequeños y la plataforma Qt offscreen en CI.
Para rendimiento, ejecutar `python scripts/benchmark.py --rows 1000000` desde
un entorno donde el paquete esté instalado. Registrar tiempo de importación,
tiempo de la primera página y tamaño de la copia columnar.

La suite 0.2 comprueba denominadores vacíos, nulos, NaN, espacios, duplicados,
infinitos, estadísticas de referencia y persistencia de copias de limpieza.
Los scripts exportados se ejecutan en procesos independientes. Las pruebas
comparan el resultado pandas, la consulta SQL y el filtro de la aplicación.

La suite 0.3 verifica la migración de SQLite, edición por tipo, ramas de
historial, deduplicación, conversiones bloqueadas, reglas, comparación,
lectura de XLS y XLSX y exportación de JSON a Excel y CSV. Una prueba de interfaz
ejercita la edición, deshacer, rehacer, comparar y exportar desde la ventana.

Las pruebas 0.4 cubren modalidades de join, claves con nulos, multiplicación de
filas, concatenación con esquemas distintos, agregaciones, pivot y unpivot.
La suite SQL verifica consulta, paginación, exportación y guardado de resultados.
La prueba de PostgreSQL arranca un servidor real ligado a localhost y lo
detiene al terminar. Para activarla, configura `DQL_TEST_PG_BIN` con la carpeta
de binarios de PostgreSQL que contiene `initdb` y `pg_ctl`.

Las pruebas 0.5 comparan Pearson y Spearman contra valores conocidos, verifican
anomalías y coincidencias aproximadas con casos sintéticos y comprueban los
conteos de comparación con y sin clave. Una prueba Qt genera y guarda el mapa
de calor. Las pruebas de portabilidad ejecutan archivos SQL y scripts Python
en procesos separados. Las pruebas sobre originales prueban que el filtro
sigue funcionando sin la copia importada. PostgreSQL se verifica con el mismo
servidor temporal, mediante la variable `DQL_TEST_PG_BIN`.

Las pruebas 0.6 verifican que un pipeline y su código exportado devuelvan
las mismas filas, que el monitor ejecute una sola vez por cambio estable y que
registre fallos sin publicar resultados incompletos. También prueban la CLI,
los informes y el flujo Qt de crear un pipeline e importar su salida.

La suite 0.7 verifica el calendario y el bloqueo entre procesos, las lecturas
de tablas vacías, el muestreo, los cambios de esquema y distribución, el
historial, las alertas revisables y la recuperación de orígenes. La prueba con
PostgreSQL real modifica una columna numérica para comprobar ambos tipos de
cambio. También verifica la lectura con `PGPASSFILE`.

La suite 0.8 verifica páginas que cruzan grupos de filas, tipos de Excel que
se vuelven mixtos en bloques posteriores y restauración de filtros, páginas
y borradores SQL desde un catálogo reabierto sin cerrar la primera ventana.
