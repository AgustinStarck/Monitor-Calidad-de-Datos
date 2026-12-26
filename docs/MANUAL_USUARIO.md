# Manual de usuario

Data Quality Lab es una aplicación local para preparar, consultar y monitorear
datos tabulares. Los proyectos se guardan por usuario en Windows.

## Empezar

- Para instalar, ejecutá `DataQualityLab-1.0.0-Windows-x64-Setup.exe`.
  El instalador por usuario agrega el acceso directo al menú Inicio.
- Para usar la edición portable, extraé el ZIP completo y abrí
  `DataQualityLab.exe` junto a su carpeta `_internal`.
- En **Ayuda**, abrí la documentación local o la carpeta de datasets
  sintéticos. [Recorridos con datos de demostración](../examples/README.md).

Creá un proyecto, elegí **Importar archivos…** o arrastrá los archivos a la
ventana. Para CSV y TSV podés corregir el delimitador, la codificación y los
encabezados. Conservá texto cuando necesites mantener códigos como `001`;
para calcular sobre importes, usá la inferencia numérica. En Excel elegí la
hoja que contiene la tabla.

## Explorar, limpiar y validar

| Vista o acción | Uso |
| --- | --- |
| Dashboard | Ver faltantes, duplicados, completitud, unicidad y calidad |
| Perfil por columna | Ver distribuciones, estadísticas y agregados de una columna |
| Explorador | Navegar páginas, inspeccionar columnas y configurar filtros |
| Editar datos | Editar celdas, filas y columnas, convertir tipos y ver una vista previa |
| Duplicados exactos | Elegir claves y conservar la primera, la última o quitar todas las coincidencias |
| Reglas y validaciones | Definir obligatoriedad, unicidad, tipo, formato y otras restricciones |
| Historial | Volver a una versión, rehacer el cambio y comparar estado anterior y posterior |

La limpieza de faltantes puede rellenar o quitar filas. Confirmá la vista
previa para crear una versión nueva. Ctrl+Z y Ctrl+Y navegan entre versiones.
Para editar una celda concreta, quitá primero el filtro. Exportá el dataset
completo o una vista filtrada a Parquet, CSV o XLSX.

## Analizar e integrar

En **Análisis**, elegí la pregunta que querés resolver. Para columnas que cambian
juntas, seleccioná dos medidas numéricas. Para anomalías, empezá con IQR y
revisá las observaciones marcadas. El análisis aproximado muestra pares de
textos para revisión. La comparación entre datasets usa una clave única
opcional. Las vistas de detalle complementan los gráficos, que podés guardar
como PNG.

En **Explorador → Integrar**, elegí join, concatenación, agrupación, pivot o
unpivot. Revisá el esquema y la cantidad de filas antes de aplicar la
transformación. En un join, una clave repetida en ambos lados puede generar
varias filas de salida.

## Consultar y reutilizar

**SQL** ofrece DuckDB para datos del proyecto, SQLite para un archivo local y
PostgreSQL para un servidor. En DuckDB, `datos` hace referencia al dataset
activo. El panel de tablas permite insertar el nombre de una relación.
Podés ejecutar, cancelar, ver el plan, guardar el SQL o importar el resultado.

Desde **Ver código…**, guardá el filtro en SQL o en un script Python.
Python busca `datos.parquet` al lado del script, o recibe una ruta explícita.
DuckDB interpreta la ruta del SQL desde la carpeta de trabajo. Consultá las
dependencias al inicio del script y el [manual técnico](MANUAL_TECNICO.md)
para las variantes con datos originales y PostgreSQL.

## Automatizar y monitorear

**Pipelines** guarda secuencias de pasos, las ejecuta ahora, por intervalo o
por cambio de archivo y registra la salida e informes HTML y JSON.
**Monitoreo** guarda observaciones periódicas de tablas SQLite y PostgreSQL.
Verificá los indicadores, el esquema, las distancias de distribución y las
alertas revisables. Ejecutá una primera observación para formar la referencia.

La automatización también se puede ejecutar con la ventana cerrada mediante
`DataQualityLabCLI.exe` y el Programador de tareas. Consultá
[automatización](AUTOMATION.md) para los comandos y
[conectores](CONNECTORS.md) para la configuración de PostgreSQL.

## Recuperar trabajo y resolver problemas

Al reabrir un proyecto se restaura el estado autoguardado del explorador y el
borrador SQL. Para respaldar, usá **Proyecto → Abrir carpeta de datos**, cerrá
la aplicación y detené las tareas independientes antes de copiar el catálogo
y sus archivos. Las conexiones PostgreSQL pueden requerir volver a proporcionar
las credenciales o usar el archivo de contraseñas de libpq.

Para un error de importación, revisá encabezados vacíos, nombres duplicados y
la codificación. Para un join, compará los tipos de las claves. Si la consulta
del servidor supera el límite de vista SQL, acotala con condiciones o rangos.
Para una tarea interrumpida, verificá que el proceso haya terminado antes de
marcarla como interrumpida en el historial.
