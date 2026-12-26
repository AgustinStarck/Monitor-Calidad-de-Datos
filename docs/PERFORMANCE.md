# Rendimiento

La paginación sin filtros usa el metadato de Parquet para saltar grupos de filas
anteriores y materializa solo la página solicitada. Los filtros siguen
ejecutándose en DuckDB. La consulta también usa DuckDB cuando hay tipos que
requieren conservar su representación anterior. El catálogo toma el total de
filas del pie del archivo Parquet.

En XLSX, las hojas de al menos 150.000 celdas, o con dimensiones desconocidas,
se leen en dos pasadas. La primera infiere los tipos sobre toda la hoja. La
segunda escribe bloques de 4.096 filas. Esto preserva las columnas que se
vuelven mixtas al final de la hoja y reduce el pico de memoria a cambio de una
lectura más larga. CSV y JSON Lines conservan el procesamiento streaming.

DuckDB usa un presupuesto de 512 MB para los búferes de análisis, filtros y
consultas SQL. Podés ajustarlo con la variable `DQL_DUCKDB_MEMORY_MB`, con un
valor en megabytes, antes de abrir la aplicación. El consumo total del proceso
también incluye Qt, Python y memoria fuera de esos búferes.
Las operaciones que DuckDB puede descargar a disco usan un directorio
temporal privado por conexión, que se retira al cerrar esa conexión.

## Benchmark 0.8

Se compararon ambas rutas de implementación en procesos separados. Cada
valor es la mediana de dos ejecuciones con archivos sintéticos en Windows.
El tiempo mide la operación tras importar las bibliotecas. El pico de memoria
es el máximo de memoria residente del proceso.

| Caso | Tiempo anterior | Tiempo 0.8 | Pico anterior | Pico 0.8 |
| --- | ---: | ---: | ---: | ---: |
| Última página de 250 filas en un Parquet de 4.000.000 × 8 | 0,895 s | 0,031 s | 131,9 MiB | 84,2 MiB |
| Importar XLSX de 100.000 × 10 | 27,47 s | 43,62 s | 136,4 MiB | 98,3 MiB |

La lectura de la última página fue unas 29 veces más rápida y usó 36 % menos
memoria pico. El XLSX usó 28 % menos memoria pico y tardó más. La
distribución de grupos en Parquet, el contenido de las celdas y el hardware
influyen en los resultados.

En una comprobación adicional, DuckDB ordenó y guardó una tabla temporal de
4.000.000 de filas con un presupuesto de 64 MB. Usó cinco archivos temporales
durante la operación y retiró el directorio al cerrar la conexión.

```powershell
.\.venv\Scripts\python.exe scripts\benchmark_resources.py --rows 4000000 --excel-rows 100000 --repeat 2
```

## Recuperación de sesiones

SQLite guarda por proyecto la vista, el dataset activo, el filtro, la página,
la columna del perfil y el borrador SQL. El autoguardado agrupa cambios en una
ventana de 400 ms y también guarda al cambiar de proyecto o cerrar. Al abrir,
la aplicación valida el estado y recalcula la página sobre el dataset
disponible. Una edición posterior al último autoguardado puede perderse en un
cierre abrupto.
