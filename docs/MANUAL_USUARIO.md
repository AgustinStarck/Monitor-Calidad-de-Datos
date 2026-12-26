# Manual de usuario

Data Quality Lab es una aplicación local para preparar, consultar y monitorear
datos tabulares. Los proyectos se guardan por usuario en Windows.

## Empezar

La pestaña **Documentación** incluye esta guía, ejemplos, métricas,
conectores, automatización y el manual técnico. Elegí un tema en el
selector superior. Los manuales y ejemplos se pueden consultar sin Internet.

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

### Investigar cambios y calidad

- En **Dashboard → Historial del DQ score**, cada punto representa una versión de la rama activa. El puntaje va de 0 a 100 y promedia completitud y unicidad. El cumplimiento de reglas aparece por separado. Para una fuente monitoreada, elegí **DQ score (%)** en el gráfico histórico. Si el monitor no pudo calcular unicidad en toda la tabla, esa ejecución queda sin puntaje.
- En **Análisis → ¿Qué cambió entre dos datasets?**, elegí una referencia y ejecutá la comparación. **Schema drift** lista columnas agregadas, eliminadas, reordenadas y con cambios de tipo. **Data drift** muestra cambios de distribución y de porcentaje de faltantes por columna. Podés ajustar los umbrales de distribución, volumen y faltantes antes de ejecutar. En el monitor de SQLite o PostgreSQL también se comparan la nulabilidad y las claves que registra el origen.
- En **Reglas y validaciones**, podés comparar dos columnas, validar una clave contra una columna del mismo tipo en otro dataset del proyecto, escribir una condición SQL de DuckDB por fila o limitar la antigüedad de una fecha en días. La comparación y el SQL consideran incumplidas las filas sin resultado válido. La referencia omite claves locales vacías y podés combinarlas con una regla de campo obligatorio. Frescura considera inválidas las fechas vacías, ilegibles, futuras o anteriores al límite.
- Después de calcular el **Perfil por columna**, usá **Sugerir reglas desde el perfil** para revisar propuestas de obligatoriedad, unicidad o categorías observadas. Podés editar cada propuesta antes de guardarla.
- En **Anomalías → Exportar anomalías CSV**, descargá todas las filas marcadas con su número original y las columnas evaluadas. Isolation Forest también incluye el puntaje del modelo. La tabla de detalle presenta hasta 200 ejemplos.
- En **Dashboard → Grafo de origen**, seguí las flechas de los insumos registrados a los resultados. Los nodos muestran puntaje y faltantes para ubicar el paso donde conviene investigar. El grafo usa las dependencias registradas en el catálogo del proyecto.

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

**SQL** permite consultar y combinar datos sin modificar los orígenes. En
**Proyecto · DuckDB**, cada tabla recibe un nombre a partir del nombre del
dataset. Por ejemplo, `Ventas 2026.csv` aparece como `ventas_2026`. El editor
empieza con una consulta de muestra sobre el dataset activo. Seleccioná una
tabla y usá **Cambiar nombre SQL…** para guardar un nombre propio en el
proyecto. Usá letras sin acentos, números y guiones bajos, empezando por
una letra o un guion bajo. Con doble clic podés insertar la referencia
exacta. El alias `datos` sigue disponible para consultas antiguas sobre el dataset
activo. Los borradores escritos a mano se conservan tal como los escribiste.

Para una base SQLite o un servidor PostgreSQL, elegí el motor, configurá
el origen y usá **Listar tablas**. Podés ejecutar, cancelar, ver el plan,
guardar la consulta, exportar la salida o crear un dataset con el resultado.

Por ejemplo, si tenés una tabla llamada `ventas` con las columnas `region` e
`importe`, podés resumir los importes por región con esta consulta.

```sql
SELECT region, SUM(importe) AS total
FROM ventas
GROUP BY region
ORDER BY total DESC;
```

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
