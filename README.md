# Data Quality Lab

Aplicación de escritorio para importar, perfilar, validar, transformar y monitorear datos tabulares. Combina un explorador local, un editor SQL y un entorno de automatización. Cada transformación guarda una versión del dataset con su procedencia. La interfaz gráfica y la CLI comparten el catálogo del proyecto.

[Guía de uso](docs/MANUAL_USUARIO.md) · [Manual técnico](docs/MANUAL_TECNICO.md) · [Ejemplos reproducibles](examples/README.md) · [Roadmap](docs/ROADMAP.md)

## Empezar

En Windows x64 podés usar el [instalador por usuario](dist/DataQualityLab-1.0.0-Windows-x64-Setup.exe) o la [edición portable](dist/DataQualityLab-1.0.0-Windows-x64-Portable.zip). Para la edición portable, extraé toda la carpeta y abrí `DataQualityLab.exe` junto a `_internal`. Los paquetes incluyen la CLI, manuales, ejemplos y datasets ficticios. La pestaña **Documentación** los abre dentro de la aplicación sin conexión.

El repositorio almacena los binarios con Git LFS. Tras clonar, `git lfs install` y `git lfs pull` recuperan los artefactos si el directorio `dist/` contiene archivos de puntero. Las [sumas SHA-256](dist/SHA256SUMS.txt) sirven para verificar la descarga.

Para ejecutar desde el código fuente, usá Python 3.13 o 3.14. En PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m dataqualitylab
```

Para probar el flujo completo, creá un proyecto, importá [ventas.csv](examples/datasets/ventas.csv) y abrí **Dashboard**. Después elegí una columna en **Perfil por columna**, revisá las reglas sugeridas y consultá los datos en **SQL**. Los [ejercicios de demostración](examples/README.md) incluyen anomalías, comparación de datasets y monitoreo.

## Stack técnico

| Capa | Tecnología | Uso |
| --- | --- | --- |
| Ejecución y empaquetado Python | Python 3.13–3.14, setuptools | Entrada gráfica, CLI y configuración de dependencias en `pyproject.toml` |
| Interfaz | PySide6 Essentials y Qt 6 | Modelos de tabla, vistas, señales, trabajos en segundo plano y documentación integrada con `QTextBrowser` |
| Procesamiento y almacenamiento columnar | Polars, PyArrow y Parquet | Lectura lazy o streaming según el formato, escritura columnar y paginación por grupos de filas |
| Motor analítico | DuckDB y SQLGlot | SQL sobre Parquet, métricas, transformaciones, validación de sentencias y condiciones de negocio |
| Catálogo y conectores | SQLite con `sqlite3`, PostgreSQL con Psycopg 3 y libpq | Metadatos locales y acceso de solo lectura a fuentes configuradas |
| Excel | openpyxl, xlrd y defusedxml | Lectura de XLSX y XLS, escritura XLSX y protección al procesar XML |
| Estadística y gráficos | NumPy, scikit-learn, RapidFuzz, Matplotlib y Seaborn | Correlaciones, anomalías, similitud de texto, mapas de calor y gráficos exportables |
| Código reutilizable | pandas, DuckDB, PyArrow y Psycopg | Ejecución de filtros exportados fuera de la aplicación |
| Verificación y distribución | pytest, pytest-qt, Ruff, PyInstaller, Inno Setup, Markdown y Git LFS | Pruebas, lint, ejecutables x64, instalador, ayuda offline y almacenamiento de artefactos |

Los rangos exactos de versiones están en [pyproject.toml](pyproject.toml).

## Qué incluye

| Flujo | Funciones |
| --- | --- |
| Importar y exportar | CSV, TSV, TXT delimitado, XLSX, XLS, JSON, JSONL, NDJSON y Parquet como entrada. CSV, XLSX y Parquet como salida, con soporte para convertir JSON tabular a Excel o CSV |
| Explorar y perfilar | Paginación, selección de columnas, filtros AND/OR, faltantes, frecuencias, histogramas, estadísticas y agregaciones en columnas |
| Limpiar y editar | Relleno de faltantes, eliminación de filas, edición de celdas y estructura, conversión con vista previa, deduplicación y navegación entre versiones |
| Validar | Obligatoriedad, unicidad, expresión regular, correo, lista permitida, rango, tipo, comparación de columnas, integridad referencial, condición SQL y frescura |
| Integrar | INNER, LEFT, RIGHT, FULL OUTER, CROSS, SEMI y ANTI JOIN, concatenación vertical u horizontal, agrupación, pivot y unpivot |
| Consultar | Editor SQL con resaltado, autocompletado, ejecución, plan, cancelación y exportación. DuckDB para datasets del proyecto, SQLite para archivos y PostgreSQL para servidores |
| Analizar | Correlaciones, anomalías, duplicados aproximados, comparación, schema drift, data drift, DQ score histórico y grafo de origen |
| Automatizar | Pipelines reutilizables, exportación de código, agendas por intervalo y por cambio de archivo, informes HTML/JSON y monitoreo de bases de datos |

## Arquitectura y persistencia

```mermaid
flowchart LR
    A["Archivos locales"] --> B["Ingesta y normalización"]
    B --> C["Snapshots Parquet"]
    D["SQLite / PostgreSQL"] --> E["Conectores de solo lectura"]
    E --> F["SQL y monitoreo"]
    F -->|"Guardar resultado SQL"| C
    C --> G["Calidad, análisis y transformaciones"]
    G -->|"Publicar una versión"| C
    G --> H["Exportaciones y código reutilizable"]
    C --- I["Catálogo SQLite"]
    F --- I
    J["Interfaz Qt y CLI"] --- I
    J --> G
```

- **Capas separadas.** [engine.py](dataqualitylab/engine.py) normaliza entradas y pagina registros. Los servicios de calidad, consultas, transformación y análisis operan sobre snapshots. [ui.py](dataqualitylab/ui.py) y los módulos de vista coordinan el trabajo y dibujan los resultados. [workers.py](dataqualitylab/workers.py) ejecuta operaciones en `QThreadPool` y notifica resultados o errores por señales.
- **Catálogo local.** [repository.py](dataqualitylab/repository.py) guarda proyectos, esquemas, opciones de importación, sesiones, nombres SQL, reglas y puntajes. Los módulos de automatización y monitoreo agregan sus configuraciones, ejecuciones y alertas al catálogo. La carpeta de datos se abre desde **Proyecto → Abrir carpeta de datos**.
- **Versiones inmutables.** La edición publica un nuevo `datasets/<uuid>.parquet` y registra el padre, la operación y sus parámetros. Deshacer y rehacer navegan por las ramas. La persistencia usa un archivo provisional y limpieza ante errores manejados. Cada versión completa ocupa espacio en disco.
- **Recuperación.** Se guarda por proyecto el dataset, la vista, los filtros, la página, la columna perfilada y el borrador SQL. Al reabrir se valida el estado y se reconstruye la página visible. Incluí el catálogo y su carpeta de datasets al hacer un respaldo, con la aplicación y los procesos CLI detenidos.

[Arquitectura](docs/ARCHITECTURE.md) · [Modelo de datos](docs/DATA_MODEL.md)

## Metodologías de implementación

### Ingesta, procesamiento y exportación

La ingesta de CSV y NDJSON aprovecha lectura lazy y escritura streaming. CSV permite conservar todas las columnas como texto para preservar ceros iniciales. JSON tabular se materializa. XLSX usa openpyxl en modo de lectura, con valores calculados disponibles en caché. Las hojas de al menos 150.000 celdas o dimensiones desconocidas se procesan en dos pasadas y bloques de 4.096 filas para separar inferencia y escritura.

Para Parquet compatible, PyArrow salta grupos de filas según sus metadatos y carga solamente la página solicitada, de hasta 250 filas. DuckDB aplica proyecciones, filtros, agregaciones y operaciones relacionales. Su presupuesto predeterminado de búfer es 512 MB, ajustable con `DQL_DUCKDB_MEMORY_MB`. Las operaciones compatibles pueden usar temporales en disco.

Las exportaciones se publican desde un temporal ubicado junto al destino. CSV y Excel serializan estructuras anidadas como texto JSON y protegen celdas que podrían interpretarse como fórmulas. Parquet conserva estructuras anidadas. XLSX representa enteros largos y decimales exactos como texto para evitar pérdidas de precisión.

### Métricas, perfil y reglas

| Métrica | Cálculo |
| --- | --- |
| Faltantes | Nulos, NaN o texto vacío o compuesto solo por espacios según la normalización del motor |
| Completitud | Celdas presentes ÷ celdas totales × 100 |
| Duplicados excedentes | Para cada grupo idéntico, cantidad de filas menos una |
| Unicidad | (Filas totales − duplicados excedentes) ÷ filas totales × 100 |
| DQ score global | Promedio de completitud y unicidad |
| Cumplimiento de reglas | Evaluaciones válidas ÷ evaluaciones ejecutadas × 100 |

Los cocientes sin denominador se muestran como N/A. El historial del DQ score sigue la rama activa del dataset. El cumplimiento de reglas se muestra por separado. En el perfil numérico, las estadísticas operan sobre valores finitos y se informan los infinitos.

Las reglas se guardan como definiciones JSON por familia de versiones. Cada evaluación devuelve conteos y ejemplos. Integridad referencial compara claves presentes contra una versión concreta de otro dataset y exige tipos compatibles. Una condición SQL de negocio es una expresión escalar por fila en DuckDB con acceso acotado. Frescura compara fechas respecto al día de la ejecución y marca faltantes, fechas inválidas, futuras o demasiado antiguas. El perfil puede sugerir obligatoriedad, unicidad y categorías observadas, sujetas a confirmación del usuario.

[Métricas](docs/DATA_QUALITY_METRICS.md) · [Transformaciones](docs/TRANSFORMATIONS.md)

### Estadística, comparación y drift

- **Correlación.** Pearson mide asociación lineal. Spearman trabaja con el orden de los valores y usa rangos promedio para empates. Cada par usa las observaciones finitas comunes y se informa cuántas participaron. El mapa de calor admite hasta 16 columnas.
- **Anomalías.** IQR, Z-score y MAD usan un umbral configurable por columna. Isolation Forest admite varias columnas y usa una semilla fija. El gráfico puede usar una muestra y el CSV exporta todas las filas marcadas con su posición original.
- **Similitud de texto.** Se normalizan mayúsculas, acentos y puntuación. RapidFuzz compara tokens y admite una columna de bloqueo exacto para reducir candidatos. El cálculo limita la ejecución a 500.000 pares.
- **Comparación.** Con claves únicas, presentes y de tipos compatibles, la comparación distingue filas agregadas, retiradas y modificadas. Sin claves y con esquemas compatibles, compara multiconjuntos de filas completas.
- **Schema drift.** Reporta altas, bajas, tipos y reordenamientos de columnas. Los monitores de base de datos incorporan nulabilidad y claves primarias cuando el origen las informa.
- **Data drift.** Para números estima la distancia de Kolmogórov–Smirnov con 101 cuantiles. Para categorías usa Jensen–Shannon sobre 256 grupos hash. La comparación de snapshots toma hasta 5.000 filas con semilla fija. Los conteos de volumen y faltantes se calculan sobre la lectura completa. Se pueden parametrizar los umbrales de distribución, volumen y faltantes.
- **Grafo de origen.** Recorre dependencias registradas entre revisiones, joins, concatenaciones y resultados de SQL local. Muestra DQ score y faltantes por nodo para ubicar qué paso requiere revisión. Su alcance termina en los insumos registrados.

[Métodos estadísticos](docs/STATISTICAL_METHODS.md) · [Observabilidad y diagnóstico](docs/MANUAL_TECNICO.md#16-diagnóstico-de-cambios-y-reglas-de-negocio)

### SQL y reproducibilidad

DuckDB asigna nombres SQL derivados del dataset, por ejemplo `ventas_2026` para `Ventas 2026.csv`. Los nombres se pueden cambiar por proyecto y el editor propone una consulta sobre el dataset activo. El alias `datos` y los alias históricos por identificador siguen disponibles.

DuckDB ejecuta consultas de lectura sobre los Parquet registrados. SQLite abre el archivo en modo de solo lectura y aplica un autorizador. PostgreSQL usa transacciones de solo lectura mediante Psycopg. Las consultas de vista de SQLite y PostgreSQL tienen un límite de 100.000 filas. Los resultados se escriben en Parquet temporal para paginar o exportar.

**Ver código…** genera SQL para DuckDB y scripts Python para pandas, DuckDB o PostgreSQL. Los scripts Python buscan `datos.parquet` junto al script o aceptan una ruta explícita. Para importaciones directas compatibles, también pueden leer el original con sus opciones de importación. Un filtro exportado a PostgreSQL usa una tabla temporal y puede recibir la conexión en `DQL_POSTGRES_DSN`. Los filtros SQL para DuckDB resuelven su ruta de entrada desde la carpeta de trabajo.

```powershell
python filtro_pandas.py ventas.csv -o resultado_pandas.parquet
python filtro_duckdb.py ventas.xlsx -o resultado_duckdb.parquet
python filtro_postgres.py ventas.csv -o resultado_pg.parquet
```

[Conectores](docs/CONNECTORS.md) · [Filtros y código reproducible](docs/MANUAL_TECNICO.md#5-filtros-y-código-reproducible)

### Automatización y monitoreo

Los pipelines se definen en JSON versionado con opciones de lectura y pasos ordenados. El compilador de [pipelines.py](dataqualitylab/pipelines.py) encadena vistas temporales de DuckDB para proyectar, filtrar, limpiar, deduplicar o agrupar. Se pueden ejecutar manualmente, por intervalo o por cambios de fecha y tamaño del archivo. Cada ejecución guarda un Parquet de salida, la definición utilizada y un informe HTML/JSON. La exportación genera Python o SQL para DuckDB con una entrada compatible.

Los monitores de SQLite y PostgreSQL comparan cada observación con la referencia válida de su serie. Calculan conteos exactos durante la lectura y usan muestreo por reservorio para distribuciones. La unicidad y el DQ score de la fuente están disponibles cuando la muestra cubre la tabla. Los cambios de esquema, distribución, volumen o faltantes generan alertas locales según la configuración. Las credenciales ingresadas en el formulario permanecen en memoria durante la sesión.

La interfaz y la CLI coordinan las ejecuciones mediante el catálogo SQLite. Desde la consola se puede ejecutar una tarea puntual o mantener el calendario con `watch`. La CLI también permite correr `tick` desde el Programador de tareas de Windows.

```powershell
.\DataQualityLabCLI.exe --version
.\DataQualityLabCLI.exe automation --root "C:\ruta\catalogo" tick
.\DataQualityLabCLI.exe monitoring --root "C:\ruta\catalogo" tick
```

[Pipelines](docs/PIPELINES.md) · [Automatización](docs/AUTOMATION.md) · [Privacidad y seguridad](docs/SECURITY.md)

## Verificación y distribución

La suite usa datasets ficticios, pruebas unitarias de cálculos, integración de motores y pruebas de interfaz con pytest-qt. Incluye ejecución de filtros exportados como procesos independientes, recuperación de sesión y una integración opcional con PostgreSQL real. La última verificación de esta compilación ejecutó 100 pruebas con PostgreSQL habilitado. Para habilitar esa integración en otro equipo, apuntá `DQL_TEST_PG_BIN` a la carpeta de binarios de PostgreSQL.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check dataqualitylab tests
```

El [benchmark de la versión 0.8](docs/PERFORMANCE.md) registra resultados sobre datos sintéticos en Windows. La paginación de la última página de un Parquet de cuatro millones de filas pasó de 0,895 s a 0,031 s. En la importación XLSX probada, el pico de memoria bajó de 136,4 MiB a 98,3 MiB y el tiempo aumentó de 27,47 s a 43,62 s. La guía detalla el método y el comando para repetirlo.

[build_windows.py](scripts/build_windows.py) usa PyInstaller en modo por carpeta e Inno Setup para construir la distribución x64. Incluye dos ejecutables, dependencias nativas, manuales offline, ejemplos, avisos de licencias y sumas SHA-256. [verify_windows.py](scripts/verify_windows.py) comprueba la CLI, abre la interfaz desde el ZIP extraído, prueba la instalación por usuario y verifica la desinstalación.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,release]"
.\.venv\Scripts\python.exe scripts\build_windows.py --iscc "C:\ruta\ISCC.exe"
.\.venv\Scripts\python.exe scripts\verify_windows.py --archive dist\DataQualityLab-1.0.0-Windows-x64-Portable.zip --installer dist\DataQualityLab-1.0.0-Windows-x64-Setup.exe
```

[Pruebas](docs/TESTING.md) · [Empaquetado de Windows](docs/PACKAGING.md) · [Cambios](CHANGELOG.md)
