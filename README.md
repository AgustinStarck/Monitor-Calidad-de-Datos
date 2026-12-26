# Data Quality Lab 1.0

Aplicación nativa de escritorio para organizar proyectos, importar datos locales
y explorar tablas con PySide6, Polars y DuckDB.

## Distribución Windows x64

- **Instalador:** `dist/DataQualityLab-1.0.0-Windows-x64-Setup.exe`.
- **Edición portable:** `dist/DataQualityLab-1.0.0-Windows-x64-Portable.zip`.
  Extraé la carpeta completa y abrí `DataQualityLab.exe`.

El instalador y el ZIP incluyen ambos ejecutables, sus dependencias,
manuales HTML y datasets ficticios. Desde **Ayuda** se abren la documentación
y los ejemplos. Consultá el [manual de usuario](docs/MANUAL_USUARIO.md), el
[manual técnico](docs/MANUAL_TECNICO.md) y los
[recorridos con datos de demostración](examples/README.md).

## Instalación desde el código fuente

Desde PowerShell, con Python 3.13 o 3.14 disponible:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m dataqualitylab
```

También se puede abrir con `.\.venv\Scripts\dataqualitylab.exe`.
La instalación descarga dependencias. La aplicación funciona localmente.

## Uso

La aplicación guarda la sesión por proyecto. Al volver a abrirlo, recupera
el dataset activo, la vista, el filtro, la página, la columna del perfil y
el borrador SQL. El borrador queda en el catálogo local. Las conexiones
PostgreSQL y los resultados SQL temporales se gestionan en cada sesión.

1. Crea o selecciona un proyecto en el panel izquierdo.
2. Importa archivos mediante el botón **Importar** o arrástralos sobre la ventana.
3. Ajusta el delimitador y la codificación del CSV o selecciona la hoja del XLSX.
   En CSV, conservar texto preserva ceros iniciales y evita inferencia numérica.
4. Abre **Dashboard** para ver faltantes, porcentajes de calidad y duplicados.
   En **Limpiar faltantes** puedes rellenar una columna o eliminar filas evaluando
   las columnas elegidas. La aplicación confirma la cantidad de filas afectadas y
   guarda el resultado como otro dataset.
5. En **Perfil por columna**, elige una columna para ver sus estadísticas y
   gráficos. Usa **Calcular** para ejecutar SUM, AVG, MIN, MAX, MEDIAN, COUNT o
   COUNT DISTINCT. Si el CSV se importó como texto, puedes activar la conversión
   explícita para SUM, AVG y MEDIAN.
6. En **Explorador → Filtros y columnas…**, elige qué columnas mostrar y combina
   condiciones con AND u OR. La tabla y la paginación reflejan el filtro.
   El dashboard y el perfil siguen analizando el dataset completo.
7. Usa **Ver código…** para copiar SQL para DuckDB o guardar un script independiente
   para pandas, DuckDB o PostgreSQL.

## Análisis avanzado

Elegí la pregunta que querés responder. En **¿Qué columnas cambian juntas?**,
por ejemplo, seleccioná cantidad e importe. El resultado explica el sentido
de la asociación y cuántas filas participaron.

- **Correlaciones** calcula Pearson o Spearman y muestra el mapa de calor y el
  número de pares válidos. Podés seleccionar hasta 16 columnas numéricas.
- **Anomalías** permite usar IQR, Z-score, MAD o Isolation Forest. El gráfico
  destaca las filas marcadas y el detalle permite revisar sus valores.
- **Duplicados aproximados** compara textos con un umbral de similitud y una
  columna opcional de coincidencia exacta. Los pares se presentan para revisión.
- **Comparar datasets** muestra cambios de filas, esquema, faltantes y calidad
  entre dos datasets del proyecto. Podés indicar una o más claves comunes, únicas
  y presentes. Sin claves, compara filas completas cuando los esquemas coinciden.

La pestaña **Análisis** alterna entre el gráfico y el detalle. Podés guardar el
gráfico como PNG. Los análisis usan el dataset completo y conservan sus archivos.

## Pipelines y automatización

1. En **Pipelines → Nuevo…**, elegí el archivo de entrada y sus opciones de
   lectura. Para monitorear un proceso de recepción de datos, elegí el archivo
   original que se actualiza.
2. Agregá pasos reutilizables de selección, filtrado, relleno, eliminación de
   faltantes, deduplicación o agrupación. Podés reordenarlos y guardar el
   pipeline como JSON.
3. Usá **Ejecutar ahora**, **Repetir cada** o **Ejecutar al cambiar el archivo**.
   Cada ejecución completada produce un Parquet y un informe HTML/JSON con
   métricas de calidad y el resultado de cada paso. Podés abrir el informe o
   importar la salida desde el historial.
4. En **Exportar Python / SQL…**, guardá el código de transformación. El script
   Python recibe el original compatible y puede guardar el resultado con
   `-o resultado.parquet`. El SQL funciona en DuckDB con un Parquet de entrada
   de esquema compatible.

El monitor funciona mientras la aplicación está abierta. Para programarlo con
la ventana cerrada, usá la [guía de automatización local](docs/AUTOMATION.md).

## Monitoreo de bases de datos

1. En **Monitoreo → Nuevo monitor…**, elegí SQLite o PostgreSQL y la tabla o vista.
2. Configurá el intervalo y los umbrales de distribución, volumen y faltantes.
   Usá **Ejecutar ahora** para registrar la primera observación.
3. En **Historial**, seleccioná una ejecución para revisar las filas, los
   faltantes, la completitud, la unicidad y los cambios por columna. **Ver
   evolución…** permite consultar estas métricas a lo largo del tiempo.
4. En **Alertas**, revisá las diferencias frente a la última lectura exitosa y
   los fallos de conexión o lectura. Podés marcar cada alerta como revisada.

La programación funciona con la ventana abierta o mediante la CLI de
monitoreo. Las credenciales de PostgreSQL introducidas en la aplicación
se usan durante la sesión. [Guía de conexiones y monitoreo](docs/CONNECTORS.md)

## Editar, validar y comparar

- En **Explorador**, haz doble clic para cambiar una celda o guardar un nulo.
  **Editar datos** permite agregar o eliminar filas, agregar, renombrar o eliminar
  columnas y convertir tipos. Restablece el filtro antes de editar una celda o
  fila concreta para trabajar con la posición del dataset completo.
- **Convertir tipo** muestra ejemplos compatibles, faltantes e incompatibles
  antes de guardar. Admite texto, entero de 64 bits, flotante, booleano, fecha
  ISO y fecha/hora ISO. Los valores incompatibles bloquean la conversión.
- **Duplicados** detecta grupos por las columnas que elijas. Puedes conservar
  la primera o la última fila, o eliminar todo el grupo.
- **Reglas** permite crear, editar y ejecutar validaciones de obligatoriedad,
  unicidad, expresión regular, correo, lista permitida, rango y tipo. Muestra
  porcentajes de cumplimiento y ejemplos con su número de fila.
- **Historial** permite deshacer con Ctrl+Z, rehacer con Ctrl+Y y comparar
  versiones. Cuando el esquema coincide, muestra las filas retiradas y
  agregadas por coincidencia de fila completa. También compara métricas y esquema.

## Excel y conversión de JSON

1. En **Importar archivos…**, abre un Excel `.xlsx` o `.xls` y selecciona su hoja.
   Para convertir JSON, importa un `.json`, `.jsonl` o `.ndjson` tabular.
2. Usa **Exportar…** y elige **Excel (`.xlsx`)**, **CSV** o **Parquet**.
   Si hay un filtro activo, puedes exportar la vista o el dataset completo.

Los objetos y listas de JSON se guardan como texto JSON dentro de las celdas de
Excel y CSV. Parquet conserva las estructuras anidadas. XLSX escribe como texto
los enteros de 16 o más dígitos y los decimales exactos para evitar redondeo.
El CSV antepone un apóstrofo a textos que podrían interpretarse como fórmulas
al abrir el archivo en una hoja de cálculo.

## Integración y transformación

Abre **Integrar** desde el dataset inicial:

- **Join entre datasets** admite INNER, LEFT, RIGHT, FULL OUTER, CROSS, SEMI y
  ANTI, con uno o más pares de claves. La vista previa calcula coincidencias,
  claves repetidas, cardinalidad y volumen de salida.
- **Concatenar datasets** permite anexar filas con el mismo esquema, unir
  esquemas por nombre o anexar columnas por posición.
- **Agrupar y agregar** permite combinar medidas como SUM, AVG, MIN, MAX,
  MEDIAN, COUNT y COUNT DISTINCT.
- **Pivot** convierte categorías en columnas y agrega los valores. **Unpivot**
  convierte columnas compatibles en filas y conserva las demás como identificadores.

La operación guarda un dataset nuevo en el proyecto y registra su origen en el
historial. Puedes verificar los tipos y una muestra antes de guardar.

## Consultas SQL

Abre la pestaña **SQL** y elige el motor:

- **Proyecto · DuckDB.** Consulta Parquet importados. `datos` referencia el
  dataset activo y el panel lista los alias estables de las demás versiones.
- **Archivo SQLite.** Selecciona un archivo `.db`, `.sqlite` o `.sqlite3`.
  La aplicación lo abre en solo lectura y lista sus tablas y vistas.
- **Servidor PostgreSQL.** Configura servidor, puerto, base, usuario y SSL.
  La conexión usa transacciones de solo lectura y conserva la contraseña en
  memoria durante la sesión. Puedes importar una consulta como dataset y
  combinarla con cualquier dataset del mismo proyecto.

Haz doble clic en una tabla para insertarla. **Ejecutar** muestra resultados
paginados. **Ver plan** muestra el plan del motor, y **Cancelar** interrumpe una
consulta en curso. Puedes abrir o guardar el SQL como `.sql`, exportar el
resultado a XLSX, CSV o Parquet, o registrar el resultado como un dataset.
SQLite y PostgreSQL admiten hasta 100.000 filas por consulta en esta versión.
Para traer más datos, acota cada consulta por rangos y concatena los resultados.

La base SQLite y los Parquet se guardan en el directorio de datos de aplicación de
Qt. El menú **Proyecto** permite abrir esa carpeta. Cierra la aplicación antes de
copiarla como respaldo.

## Reutilizar un filtro fuera de la aplicación

En **Ver código…**, guardá el script del motor elegido. El código es independiente
de Data Quality Lab. Los scripts Python buscan `datos.parquet` al lado del script
por defecto. Usá **Exportar… → Dataset completo → Parquet** para preparar ese
archivo cuando hay un filtro activo. También podés indicar una ruta diferente
o pasar el original compatible si el filtro se creó sobre una importación directa.

```powershell
python filtro_pandas.py ventas.csv -o resultado_pandas.parquet
python filtro_duckdb.py ventas.xlsx -o resultado_duckdb.parquet
python filtro_postgres.py ventas.csv -o resultado_pg.parquet
```

Los scripts indican sus dependencias. Para PostgreSQL, configurá la variable
`DQL_POSTGRES_DSN` con tu conexión. El filtro se ejecuta en una tabla temporal y
requiere permiso para crear tablas temporales. El script no guarda credenciales.
La opción **SQL · DuckDB** genera un archivo `.sql` que usa
`read_parquet('datos.parquet')`. DuckDB resuelve esa ruta desde la carpeta de
trabajo. Ejecutá la consulta desde la carpeta que contiene los datos o editá
la ruta para indicar una subcarpeta, por ejemplo `data/datos.parquet`.

Para leer un CSV, TSV o TXT delimitado, el script reutiliza las opciones de
importación, como separador y codificación. Para Excel utiliza la hoja elegida.
JSON y JSON Lines se leen como registros tabulares.

Consulta [el alcance](docs/PROJECT_CHARTER.md), [la arquitectura](docs/ARCHITECTURE.md)
y [el roadmap](docs/ROADMAP.md). Para tamaños grandes consultá los
[benchmarks](docs/PERFORMANCE.md). Las reglas de cálculo están en
[Métricas de calidad](docs/DATA_QUALITY_METRICS.md).
