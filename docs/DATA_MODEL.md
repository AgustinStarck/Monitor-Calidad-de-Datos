# Modelo de datos

`projects` registra UUID, nombre, descripción y marcas UTC de creación y cambio.
`datasets` registra UUID, proyecto, nombre, fuente, bytes de origen, opciones de
importación, filas, esquema y fecha. Un UUID identifica cada Parquet.
Las copias de limpieza usan el campo JSON de opciones para guardar el ID del
dataset padre, la operación y la cantidad de filas afectadas. Los registros de
0.1 siguen siendo válidos con las mismas tablas.

La migración de 0.3 agrega `quality_rules`. Sus reglas pertenecen al dataset
original y se pueden ejecutar sobre cualquiera de sus versiones. Un cambio de
esquema puede dejar una regla sin columna evaluable. `preferences` recuerda la
versión activa por proyecto.

Deshacer abre el padre y rehacer abre un hijo. Si hay varias ramas, se puede
elegir cuál reabrir. Cada versión guarda un Parquet, por lo que el uso de disco
crece con las modificaciones.
`preferences` conserva el proyecto activo. SQLite activa claves foráneas y guarda
la versión del esquema con `PRAGMA user_version`.
