# Pipelines

Desde 0.6, un pipeline tiene una entrada, opciones de importación, pasos
ordenados y una programación opcional. Los pasos soportados son selección y
filtro de columnas, eliminación de faltantes, relleno constante, deduplicación
y agrupación con agregación. Un pipeline puede ejecutarse sobre otro archivo
compatible con las columnas y tipos que esperan sus pasos.

La definición JSON versionada se puede importar o exportar. Al abrir una
ejecución completada, el historial conserva la definición utilizada, el Parquet
de salida y los informes HTML/JSON. El código Python independiente acepta una
ruta de archivo y una salida Parquet. El código SQL para DuckDB comienza con
una vista temporal sobre `entrada.parquet`. Cambiá esa ruta para usar un
archivo compatible. Los scripts exportados reproducen las transformaciones;
la programación, el historial y los informes se gestionan en la aplicación o
su CLI de automatización.
