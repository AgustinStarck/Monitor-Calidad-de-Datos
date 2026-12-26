# Manual técnico de Data Quality Lab 1.0

Este manual describe la implementación que se entrega en Windows. Para un
recorrido práctico, consultá el [manual de usuario](MANUAL_USUARIO.md) y
los [ejemplos reproducibles](../examples/README.md).

## 1. Identidad, ejecución y arquitectura

Data Quality Lab es una aplicación de escritorio para importar, perfilar,
validar, transformar e integrar datos tabulares, con automatización y
observabilidad locales. El ejecutable gráfico está empaquetado para Windows
x64 con Python 3.14.7 y las dependencias de ejecución. La CLI empaquetada
permite administrar y ejecutar tareas desde un proceso independiente.

| Capa | Componentes | Responsabilidad |
| --- | --- | --- |
| Entrada | `main.py`, `windows_entry.py`, `__main__.py` | Inicializan Qt o despachan comandos de consola |
| Interfaz Qt | `ui.py`, `theme.py`, módulos `*_ui.py` | Proyectos, explorador, diálogo de opciones, barras, tablas y figuras |
| Trabajo en segundo plano | `workers.Job` | Ejecuta operaciones en `QThreadPool` y devuelve resultados o errores por señales |
| Catálogo | `repository.Catalog`, `session.Session` | SQLite, metadatos, preferencias y restauración |
| Ingesta | `engine` | Normaliza archivos a Parquet y recupera páginas |
| Calidad | `quality`, `rules`, `cleaning` | Métricas, reglas y limpieza de faltantes |
| Transformación | `editing`, `wrangling`, `history` | Versiones, cambios, perfiles comparables, merges y agregaciones |
| Consultas y salida | `filters`, `filter_scripts`, `sql_queries`, `exporting` | Filtros, código portátil, SQL analítico, conexiones y exportadores |
| Análisis | `analytics`, `analytics_ui` | Correlación, anomalías, similitud, comparación y gráficos |
| Automatización | `pipelines`, `automation` | Pipeline declarativo, ejecución, calendario, informes y CLI |
| Observabilidad | `observability`, `monitoring` | Lectura de fuentes, métricas históricas, distancias y alertas |

El hilo principal mantiene el modelo visual y ejecuta las operaciones breves de
interfaz. Los trabajos de usuario se envían de a uno al pool de la ventana.
Los calendarios de automatización y monitoreo despachan sus propias tareas.
Cada trabajo publica un resultado completo o un error; la GUI actualiza el
estado y vuelve a habilitar los controles. Los motores Polars, DuckDB y Arrow
procesan datos en las capas de servicio. La UI conserva las filas de la página
actual, muestras y resúmenes, mediante `QAbstractTableModel`.

## 2. Proyectos, almacenamiento y ciclo de escritura

Qt obtiene la carpeta de datos mediante `QStandardPaths.AppLocalDataLocation`.
En Windows, normalmente es `%LOCALAPPDATA%\Data Quality Lab`. Se abre desde
**Proyecto → Abrir carpeta de datos**. La carpeta de instalación contiene
binarios, documentación y ejemplos de solo consulta. El catálogo operativo
se ubica en la carpeta de datos del usuario.

| Persistencia | Contenido |
| --- | --- |
| `catalog.sqlite3/projects` | ID, nombre, descripción y fechas UTC |
| `catalog.sqlite3/datasets` | ID, proyecto, nombre, archivo origen, tamaño, opciones JSON, filas, esquema y fecha |
| `catalog.sqlite3/preferences` | Proyecto activo, dataset por proyecto y sesión serializada |
| `catalog.sqlite3/quality_rules` | Reglas y severidad asociadas a la raíz de cada dataset |
| `catalog.sqlite3/pipelines`, `pipeline_runs` | Definiciones JSON, agenda, estado del archivo y ejecuciones |
| `catalog.sqlite3/monitors`, `monitoring_runs`, `monitoring_alerts` | Configuración, series de referencia, métricas, cambios y alertas |
| `datasets/<uuid>.parquet` | Contenido inmutable de una versión |
| `runs/<uuid>/` | Salida Parquet, definición del pipeline e informe HTML/JSON |
| Temporales del sistema | Resultados SQL de la ventana y espacio de trabajo DuckDB |

SQLite define claves foráneas por conexión. `PRAGMA user_version` identifica el
esquema base; los calendarios crean sus tablas si faltan. Una importación o
transformación escribe un Parquet provisional, valida encabezados y metadatos,
publica el archivo con su UUID y registra la versión en SQLite. Si ocurre un
error manejado, se retiran los archivos creados por esa operación. Un corte
entre la publicación del Parquet y el registro SQLite puede dejar un Parquet
huérfano que no se muestra como dataset. Verificá su procedencia antes de
limpiarlo, con la aplicación y las tareas detenidas.

Al editar se conserva el ID del padre, la operación, sus parámetros y las filas
afectadas. Deshacer abre el padre y rehacer abre un hijo; si hay varias ramas
se puede elegir cuál. Las versiones conservan copias Parquet completas. El
espacio utilizado crece con el tamaño y la cantidad de versiones y ejecuciones.

La sesión autoguardada incluye vista, dataset, filtro, offset, columna del
perfil y borrador SQL. Los cambios se escriben con debounce de 400 ms y
también al cambiar de proyecto o al cerrar. Al reabrir se valida el estado,
se vuelve a aplicar el filtro y se ajusta la página. Los resultados SQL
temporales y las conexiones establecidas se reconstruyen bajo demanda.
Para respaldar o trasladar el catálogo, cerrá la aplicación, detené sus
procesos CLI y copiá la carpeta completa. Revisá las rutas de entrada de
pipelines y monitores tras cambiar de equipo. [Modelo de datos](DATA_MODEL.md)

## 3. Formatos de importación y explorador

| Entrada | Lectura y decisiones de tipos |
| --- | --- |
| CSV, TSV y TXT delimitado | Se detectan separador y codificación con una muestra; pueden corregirse las opciones. Conservar texto preserva ceros iniciales. La inferencia usa hasta 10.000 filas. Polars escribe Parquet por streaming |
| XLSX | openpyxl abre la hoja elegida en modo de lectura. Se leen valores calculados en caché y se desactivan enlaces externos. Las hojas grandes se leen en dos pasadas y bloques de 4.096 filas |
| XLS | xlrd interpreta la hoja elegida, celdas vacías, booleanos y fechas del libro |
| JSON, JSONL y NDJSON | Se esperan registros tabulares. JSON se materializa; NDJSON usa lectura lazy y escritura streaming |
| Parquet | Polars lee el esquema y conserva tipos compatibles durante la normalización |

Las columnas mixtas de Excel pasan a texto cuando es necesario preservar su
valor. Para conservar el contenido numérico, los valores heterogéneos deben
convertirse explícitamente después de importar. Se rechazan encabezados
vacíos o duplicados sin distinguir mayúsculas. El lector comprueba que fecha
de modificación y tamaño del origen permanezcan estables durante la ingesta.
CSV y Parquet resultan convenientes para las tablas más grandes.

El explorador muestra páginas de 250 filas. Para Parquet plano, PyArrow usa
metadatos de grupos de filas para saltar bloques y decodifica el tramo
necesario. Tipos complejos y filtros se consultan con DuckDB. Las filas que
muestra el explorador corresponden a la proyección y el orden de la fuente
inmutable. El número de fila de una edición se resuelve sobre la tabla
sin filtro.

## 4. Dashboard y perfil

**Faltante** significa nulo, NaN o texto vacío o compuesto por espacios Unicode
según el conjunto usado por DuckDB. El cero y las cadenas como NA son valores
presentes. El diagnóstico cuenta faltantes por columna y filas afectadas,
incluye duplicados exactos de la fila completa y muestra el esquema y tamaño
de las fuentes. Las métricas, su cálculo y sus límites son:

| Métrica | Cálculo |
| --- | --- |
| Celdas | Filas × columnas |
| Completitud | Celdas presentes / celdas totales × 100 |
| Exceso de duplicados | Suma de tamaño de grupo menos uno para cada grupo |
| Unicidad | (Filas − duplicados excedentes) / filas × 100 |
| Índice de calidad | Media de completitud y unicidad disponibles |
| Cumplimiento de reglas | Evaluaciones válidas / evaluaciones ejecutadas × 100 |

Los cocientes con denominador cero se muestran como N/A. El cumplimiento de
reglas es una medida separada del índice. El perfil describe por columna
faltantes, tipos, valores frecuentes y distribución. En numéricas se pueden
ver estadísticas y cuantiles sobre valores finitos; los infinitos se informan
por separado. Las funciones explícitas incluyen SUM, AVG, MIN, MAX, MEDIAN,
COUNT y COUNT DISTINCT. Para texto numérico se puede solicitar conversión
validada en las funciones que la admiten.
[Métricas y definiciones](DATA_QUALITY_METRICS.md)

## 5. Filtros y código reproducible

El filtro es una estructura con proyección de columnas, condiciones y
combinación AND u OR. Los operadores de comparación verifican el tipo de
la columna; el comparador de texto es literal y considera mayúsculas. Para
pruebas de presencia existen condiciones explícitas. El explorador aplica
la condición con DuckDB y calcula la cantidad total de coincidencias. El
filtro es una vista, disponible también para exportación.

| Código exportado | Entrada y ejecución |
| --- | --- |
| SQL de DuckDB | `datos.parquet` relativo a la carpeta de trabajo, editable con otra ruta |
| pandas | Python con pandas y PyArrow, seleccionado en el diálogo de código |
| DuckDB en Python | Python con DuckDB y PyArrow, mismo predicado sobre una tabla Arrow |
| PostgreSQL en Python | Python con Psycopg y PyArrow, conexión indicada mediante `DQL_POSTGRES_DSN` o `--dsn` |

Los scripts Python buscan `datos.parquet` al lado del script y aceptan una ruta
explícita. En una importación directa también pueden leer el CSV, Excel, JSON
o JSON Lines original compatible, reutilizando sus opciones. Los argumentos
`-o` o `--salida` generan un Parquet. Al exportar datos para ejecutar el filtro
en otra máquina, usá el dataset completo como entrada.

El script PostgreSQL sube identificadores de fila y las columnas de condición
a una tabla temporal. Filtra en el motor, recupera los índices y conserva el
esquema de las columnas de salida de Arrow. Requiere permiso para tablas
temporales y revierte su transacción. Sus credenciales se obtienen al ejecutar.

## 6. Limpieza, edición y reglas

**Limpieza de faltantes.** La vista previa cuenta las filas afectadas. El operador
puede quitar filas con faltantes en las columnas elegidas o rellenar una columna
con constante, moda, media o mediana. El motor valida valores y tipos; media
y mediana se aplican a columnas de punto flotante. Se registra el método
elegido con su columna y parámetros en la nueva versión.

**Edición.** Un doble clic abre el valor de una celda con opción de convertirlo a
nulo. Las acciones estructurales agregan y quitan filas o columnas y renombrar
columnas. La vista previa de conversión informa casos válidos, nulos e
incompatibles; las conversiones que pierden información se rechazan. Los
destinos disponibles incluyen texto, entero de 64 bits, flotante, booleano,
fecha ISO y fecha/hora ISO. El conjunto de tipos que se pueden leer en Parquet
es más amplio que el conjunto de destinos de conversión.

**Duplicados exactos.** Las claves pueden ser una o varias columnas. Se
presentan grupos, miembros y excedentes. Se puede conservar la primera o
última fila según el orden de entrada o retirar todas las filas del grupo.

**Reglas.** Obligatoriedad evalúa incluso los faltantes. Las demás excluyen
faltantes y verifican unicidad, expresión regular completa, correo, lista
permitida, rango inclusivo o tipo esperado. En unicidad se señalan los
miembros de los grupos repetidos. Se guardan nombre, columna, severidad
y parámetros. Si una versión pierde la columna de una regla, se muestra
su estado sin evaluaciones. La consulta devuelve conteos y ejemplos de
incumplimientos. [Transformaciones](TRANSFORMATIONS.md)

## 7. Integración y cambios de forma

- **Join.** INNER, LEFT, RIGHT, FULL OUTER, CROSS, SEMI y ANTI. Se pueden
  elegir claves compuestas. Deben tener el mismo tipo y el motor trata
  nulos y NaN como claves sin coincidencia. La vista previa muestra
  cardinalidad y resultado estimado. Se informa si el volumen supera
  500.000 filas.
- **Concatenación.** Vertical estricta, vertical con unión de columnas y
  horizontal por posición. En vertical se cotejan tipos comunes. En
  horizontal se aplican sufijos a nombres repetidos y se rellenan
  posiciones ausentes con nulos.
- **Agrupación.** Claves opcionales y múltiples medidas configurables.
  COUNT ROWS cuenta filas, COUNT valores presentes y COUNT DISTINCT
  valores distintos presentes. Se agregan resultados al nuevo dataset.
- **Pivot y unpivot.** Pivot convierte categorías en columnas y agrega
  medidas, con hasta 1.000 categorías. Unpivot apila columnas con un
  tipo de valor compatible y conserva las demás como identificadores.

Las operaciones crean una versión con el dataset activo como padre. Las
operaciones entre dos datasets también registran la segunda entrada.

## 8. Editor SQL y conexiones

| Motor | Uso y límites |
| --- | --- |
| DuckDB | Usa alias del proyecto y `datos` para el activo. Acepta una sentencia de lectura y limita la lectura externa a los Parquet registrados |
| SQLite | Abre un archivo local en modo de solo lectura, con autorización para operaciones de consulta |
| PostgreSQL | Usa Psycopg con transacción de solo lectura y valida que la sentencia sea un SELECT o WITH compatible |

El editor ofrece listado de tablas, resaltado, sugerencias, ejecución, plan
y cancelación. Los resultados viajan a un Parquet temporal para paginar y
exportar. La vista SQL de fuentes externas tiene un límite de 100.000 filas
por consulta. Si el resultado supera ese límite, acotá la consulta en el
servidor. Los CSV se incorporan mediante importación; DuckDB consulta los
datasets Parquet del proyecto.
La cancelación usa la llamada del motor y comprobaciones en el bucle cuando
corresponde. [Conexiones](CONNECTORS.md)

## 9. Análisis avanzado y comparación

- **Correlación.** Pearson calcula asociación lineal; Spearman calcula
  correlación de rangos y usa rangos promedio para empates. Cada par
  usa filas finitas comunes. Se muestran coeficientes, cantidad de pares
  y un mapa de calor para hasta 16 columnas. Las asociaciones se interpretan
  junto al contexto del dataset y al tamaño de muestra.
- **Anomalías.** IQR, Z-score y MAD usan univariantes con umbral configurable.
  Isolation Forest acepta varias columnas, semilla fija y contaminación
  configurable. Se excluyen filas con valores no finitos. El gráfico usa
  una muestra de puntos cuando corresponde y destaca las observaciones
  marcadas. Las observaciones quedan para revisión.
- **Duplicados aproximados.** Se unifican mayúsculas, acentos y puntuación,
  y RapidFuzz compara textos por tokens. Se puede bloquear por valor exacto
  de otra columna para limitar comparaciones. La ejecución admite hasta
  500.000 pares; muestra puntajes y ejemplos.
- **Comparación.** Se eligen dos datasets o dos versiones del proyecto.
  Con claves comunes, únicas y no nulas se distinguen agregados,
  eliminados y modificados en los campos comparables. Sin claves,
  se comparan multiconjuntos de filas si el esquema es compatible y
  se muestran esquema y métricas en los demás casos.

Matplotlib y Seaborn renderizan figuras locales en Qt. El botón de guardado
exporta PNG. [Métodos estadísticos](STATISTICAL_METHODS.md)

## 10. Exportaciones y manejo de archivos

El dataset completo o una vista filtrada se puede exportar a CSV, XLSX o
Parquet. CSV usa UTF-8 con BOM y columnas anidadas como texto JSON. XLSX usa
escritura por filas, conserva cadenas como texto y respeta los límites de
filas, columnas y longitud de celda de Excel. Los enteros largos y decimales
exactos se representan como texto en XLSX para evitar su redondeo.
Parquet conserva estructuras anidadas. El exportador escribe en un
directorio temporal junto al destino antes de publicar el archivo, y
protege las rutas registradas y el catálogo.

SQL y scripts de filtros se guardan como texto. Los pipelines usan JSON
versionado. La automatización genera Parquet, informes y la definición
utilizada por ejecución. Los gráficos pueden guardarse como PNG.

## 11. Pipelines, calendario e informes

Un pipeline declara un archivo, opciones de importación, pasos ordenados y
agenda opcional. Los pasos actuales son proyección y filtro, quitar
faltantes, relleno constante, deduplicación y agrupación. El compilador
construye vistas temporales encadenadas en DuckDB, verifica tipos y produce
un plan equivalente en SQL. La ejecución valida el archivo y publica una
salida Parquet. El informe incluye filas, faltantes, índice de calidad,
resultados por paso y definición de la ejecución.

El calendario admite ejecución manual, intervalos y cambios de archivo.
Compara fecha de modificación y tamaño cada cinco segundos y espera que
el mismo cambio se observe dos veces. SQLite garantiza una ejecución
activa por pipeline entre la aplicación y sus procesos CLI. Un error se
registra y retira resultados parciales de la ejecución. Los
vencimientos acumulados se consolidan. [Pipelines](PIPELINES.md)

## 12. Monitoreo, histórico y alertas

Un monitor apunta a una tabla o vista SQLite o PostgreSQL. Calcula volumen
y faltantes exactos sobre la lectura, obtiene una muestra reproducible
por reservorio y calcula unicidad cuando la muestra abarca toda la tabla.
Se conserva el último estado válido de referencia por serie. Si cambia
el origen o el tamaño de muestra, comienza una serie nueva. PostgreSQL
usa una transacción de lectura repetible y un cursor que recupera lotes.

Los cambios de esquema describen columnas agregadas, eliminadas,
tipo, nulabilidad, clave primaria y orden. La distribución numérica
aproxima Kolmogorov–Smirnov con 101 cuantiles empíricos. La distribución
categórica usa Jensen–Shannon sobre 256 cubetas estables. Las claves
primarias quedan excluidas de la distancia. El calendario detecta cambios
según umbrales de distancia, volumen y faltantes. La lectura tiene un
presupuesto de 120 segundos.

Las alertas son locales y pueden marcarse como revisadas. Se registran
el primer error de un conjunto consecutivo de fallos y la recuperación
posterior. El historial ofrece tablas con resultados, detalle de cambios
y gráficos de evolución. Los conteos y las distribuciones agregadas se
guardan en el catálogo. [Automatización](AUTOMATION.md)

## 13. Operación de la CLI

La UI y la consola comparten catálogo y bloqueos de ejecución. Para ejecutar
tareas sin ventana, indicá la carpeta real de datos como `--root`.

```powershell
.\DataQualityLabCLI.exe --version
.\DataQualityLabCLI.exe automation --root "C:\ruta\catalogo" list
.\DataQualityLabCLI.exe automation --root "C:\ruta\catalogo" tick
.\DataQualityLabCLI.exe monitoring --root "C:\ruta\catalogo" list
.\DataQualityLabCLI.exe monitoring --root "C:\ruta\catalogo" tick
```

`watch` mantiene el calendario en marcha; `run ID` ejecuta inmediatamente.
El Programador de tareas de Windows puede ejecutar `tick` periódicamente
bajo la misma cuenta. Después de un cierre abrupto está disponible
`recover ID_DE_EJECUCIÓN` para ejecutar tras verificar que terminó el proceso.
La configuración de PostgreSQL en procesos independientes puede usar
`PGPASSFILE`. Los datos de autenticación introducidos mediante el
formulario se mantienen en la sesión de la ventana.

## 14. Rendimiento, privacidad y diagnóstico

- **Memoria.** El modelo de tabla mantiene una página. Se usan Parquet,
  paralelismo acotado y procesamiento por lotes. DuckDB dispone por defecto
  de 512 MB para sus búferes, modificables con `DQL_DUCKDB_MEMORY_MB` y
  usa un directorio temporal por conexión. El presupuesto de búfer no
  incluye el consumo de Python, Qt y otros motores.
- **Privacidad.** El almacenamiento y el cálculo son locales. Las
  conexiones a servidores ocurren cuando se configura PostgreSQL.
  El borrador SQL permanece en el catálogo local. Las exportaciones
  a hojas de cálculo tratan cadenas con posibles fórmulas como texto.
- **Trazabilidad.** Cada versión referencia su padre y los parámetros
  de la transformación. Las ejecuciones de pipelines y monitores
  conservan estados, marcas de tiempo, resultados y errores.
- **Diagnóstico.** Si falta un Parquet registrado, revisá la copia del
  catálogo y sus datasets. Para errores de PostgreSQL verificá host,
  puerto, SSL, permisos de lectura y configuración de libpq. Tras editar
  el esquema de una fuente, revisá claves, reglas y pasos dependientes.

[Seguridad](SECURITY.md) · [Método de benchmark](PERFORMANCE.md)

## 15. Build, verificación y alcance de la entrega

El build usa PyInstaller en distribución por carpeta y un instalador Inno
Setup por usuario. Se entregan `DataQualityLab.exe`, `DataQualityLabCLI.exe`
y dependencias en `_internal`, un ZIP portable, un instalador y sumas SHA-256.
El selector de **Ayuda** abre la documentación y los ejemplos incluidos.
El build empaqueta licencias de dependencias y sus versiones instaladas.
La instalación y la desinstalación se verifican en una ubicación de prueba;
el catálogo de trabajo se aloja en otra carpeta.

La suite de pruebas cubre las operaciones descritas, la interfaz, la
generación de código, la recuperación, los conectores y los casos
sintéticos. El diagnóstico del binario prueba motor analítico, Excel,
exportación de código, SQLite, libpq y análisis de anomalías. La prueba de
arranque abre la interfaz nativa y carga el dataset de muestra.
[Distribución](PACKAGING.md) · [Pruebas](TESTING.md)

El alcance funcional de esta versión está descrito en las secciones
anteriores. En el plan original quedan como extensiones el catálogo de
conectores REST/MySQL/SQL Server/Google Sheets, la distribución de alertas
externas, los informes PDF, los pasos arbitrarios de pipelines y la
programación o instalación de servicios de forma automática.

## 16. Diagnóstico de cambios y reglas de negocio

- **Comparación de snapshots.** `drift.py` toma muestras de hasta 5.000 filas con semilla fija
  y reutiliza las distancias de `observability.py`. Para números calcula una aproximación de
  Kolmogórov–Smirnov sobre cuantiles. Para categorías usa la distancia de Jensen–Shannon
  sobre 256 grupos hash. Un grupo puede contener varias categorías. La distancia queda
  sin valor cuando los tipos observados difieren o alguna muestra tiene menos de dos
  observaciones válidas. Volumen y porcentajes de faltantes se calculan sobre todas
  las filas. La comparación de snapshots detecta tipos, adiciones, eliminaciones y orden.
  Los monitores de base de datos incorporan nulabilidad y claves de los metadatos de origen.
- **Puntaje.** El catálogo guarda una medición por versión inmutable en `dataset_scores` al
  calcular su dashboard o abrir su historial. El historial consulta las versiones desde
  la raíz hasta la versión activa. El monitor calcula el mismo promedio sobre sus observaciones
  históricas cuando dispone de unicidad y completitud.
- **Reglas.** Las definiciones nuevas usan el esquema JSON existente. La integridad
  referencial apunta a una versión concreta del dataset de destino, del mismo proyecto en
  la interfaz. Las claves locales presentes deben aparecer en la referencia con el mismo
  tipo. La regla SQL acepta una expresión escalar por fila en DuckDB. La consulta se
  analiza antes de ejecutarla, bloquea subconsultas y limita el acceso a los Parquet
  autorizados. Si una regla queda incompatible con una revisión, el informe la marca
  como no evaluada y continúa con las demás. La frescura compara fechas de calendario
  contra la fecha de la sesión DuckDB y admite el día del límite.
- **Sugerencias y anomalías.** Las propuestas se derivan de conteos del perfil y quedan
  pendientes de confirmación. Su validez de negocio requiere revisión. El CSV de anomalías
  se escribe de forma atómica con UTF-8 y contiene todas las marcas, identificador de
  versión, método y número de fila desde uno. El número de fila corresponde al snapshot
  analizado. El puntaje de Isolation Forest se conserva en el CSV.
- **Grafo de origen.** `History.provenance` recorre los insumos registrados en revisiones,
  joins, concatenaciones y resultados de SQL local. La interfaz muestra el DQ score
  y los faltantes de cada snapshot disponible para comparar pasos. La cobertura depende
  del registro de dependencias y termina en los orígenes externos.

## 17. Nombres SQL y documentación integrada

`sql_queries.default_table_names` normaliza los nombres de datasets a
identificadores SQL y resuelve duplicados con sufijos en orden de importación.
Los nombres elegidos por el usuario se guardan en `sql_table_names` con
unicidad por proyecto sin distinguir mayúsculas. La interfaz muestra el
nombre preferido y genera la consulta inicial del dataset activo con el
identificador entre comillas. Las vistas conservan los alias por ID y
`datos` para ejecutar consultas guardadas anteriormente.

`help_ui.HelpPage` renderiza Markdown local en un `QTextBrowser`. El build
distribuye los mismos archivos en `docs/` y `examples/` junto al ejecutable.
El selector permite navegar entre guías y abrir ejemplos sin una conexión.
