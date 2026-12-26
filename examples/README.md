# Ejemplos con datos sintéticos

Las personas, importes, IDs y direcciones de correo se generaron para demostración.
Los archivos incluidos quedan disponibles desde **Ayuda → Abrir datasets de demostración**.

| Archivo | Contenido | Qué verificar |
| --- | --- | --- |
| `datasets/ventas.csv` | 65 filas, una duplicada, un importe vacío y un cliente sin correspondencia | Dashboard, filtros, reglas, limpieza y análisis |
| `datasets/clientes.json` | 12 clientes, con nombres escritos de distintas maneras | Join y duplicados aproximados |
| `datasets/incidencias.jsonl` | Tres registros con un objeto anidado | Importación JSON Lines y exportación a Excel |
| `datasets/operaciones.xlsx` | Hojas Ventas y Presupuesto | Lectura Excel, agregación y unpivot |
| `datasets/ventas_referencia.parquet` y `datasets/ventas_actual.parquet` | Dos tablas con claves únicas y diferencias controladas | Comparación con clave y perfil |
| `datasets/monitoreo_base.sqlite` y `datasets/monitoreo_cambio.sqlite` | Dos estados de la tabla `ventas_monitor` | Esquema, distribución, volumen y faltantes |

## 1. Calidad, edición y filtros

1. Creá un proyecto e importá `ventas.csv`. Dejá habilitada la inferencia de
   tipos si querés probar el análisis numérico.
2. En **Dashboard** verificá 65 filas, 7 columnas, un faltante y un duplicado
   excedente. La unicidad de la fila completa es aproximadamente 98,5 %.
3. Seleccioná `importe` en **Perfil por columna**. Revisá su histograma y
   calculá SUM. En **Análisis**, probá IQR sobre esa columna y revisá la venta 12.
4. Creá reglas **Obligatorio** para `importe`, **Único** para `venta_id`
   y **Correo electrónico** para `correo`. El duplicado produce dos filas
   que incumplen unicidad y un valor de correo incumple el formato.
5. En **Explorador** filtrá `region = Sur` y seleccioná `venta_id` e
   `importe`. Exportá Python o SQL desde **Ver código…**. Para SQL, guardá una
   copia Parquet del dataset completo como `datos.parquet` y ejecutá desde
   esa carpeta. Los scripts Python también aceptan `ventas.csv` como argumento.
6. Rellená el importe faltante, quitá el duplicado y compará versiones desde
   **Historial**. El archivo de origen sigue disponible como referencia.

## 2. Integrar y remodelar

Importá `clientes.json` y usá un LEFT JOIN con `ventas.csv` por
`cliente_id`. La vista previa muestra el cliente 999 sin correspondencia.
Agrupá las ventas por `region` y sumá `importe`, o creá un pivot por región.
Para practicar unpivot, abrí **Presupuesto** desde `operaciones.xlsx` y
pasá `abril`, `mayo` y `junio` a filas, conservando `region`.

## 3. Comparar dos datasets

Importá ambos archivos `ventas_*.parquet`. Con `ventas_actual` activo,
elegí **¿Qué cambió entre dos datasets?**, seleccioná la referencia y marcá
`venta_id` como clave. El resultado muestra **una fila agregada**, **una
eliminada** y **una modificada**.

## 4. Ejecutar un pipeline

En **Pipelines**, creá una secuencia sobre `ventas.csv` con inferencia de
tipos. Agregá tres pasos: rellenar `importe` con 0, deduplicar por
`venta_id` y agrupar por `region` con SUM de `importe`. Verificá tres
filas en la salida y abrí el informe desde el historial. Como variante,
exportá Python y ejecutá el código con `ventas.csv -o resultado.parquet`.

## 5. Monitorear una base local

Copiá `monitoreo_base.sqlite` a una carpeta de trabajo con el nombre
`monitor.sqlite`. Creá un monitor SQLite para `ventas_monitor` sobre
esa copia. Ejecutá la primera lectura, reemplazá **la copia de trabajo**
por el contenido de `monitoreo_cambio.sqlite` y ejecutá de nuevo.
El monitor muestra la nueva columna `canal`, un cambio de volumen de 10
a 16 filas y cambios en importe y región. Marcá una alerta como revisada.

## Regenerar los fixtures

```powershell
.\.venv\Scripts\python.exe examples\generate_demo.py --output examples\datasets
```

El generador mantiene los mismos registros y valores. XLSX y SQLite pueden cambiar
sus metadatos internos entre regeneraciones.
