# Conectores

La versión 0.4 agrega conexiones desde la pestaña SQL. SQLite usa un archivo
local en modo solo lectura. PostgreSQL usa Psycopg con transacciones de solo
lectura. La contraseña se mantiene durante la sesión y no forma parte del
catálogo, el SQL guardado ni los metadatos del dataset.

El límite de SQLite y PostgreSQL es de 100.000 filas por consulta. Las columnas
con tipos heterogéneos que no se pueden representar sin pérdida se convierten a
texto. Las columnas tipadas como numéricas o fechas conservan sus tipos cuando
Parquet los representa. Para integrar motores distintos, guarda cada resultado
como dataset y usa las herramientas de integración en el proyecto.

PostgreSQL utiliza la configuración SSL elegida en el diálogo. Para un servidor
con verificación de identidad, puedes elegir `verify-full` y configurar el
certificado raíz según la configuración de libpq.
[Psycopg · transacciones](https://www.psycopg.org/psycopg3/docs/basic/transactions.html).

Desde 0.7, **Monitoreo** ejecuta lecturas periódicas de tablas o vistas SQLite
y PostgreSQL. Parámetros de origen, métricas y alertas se guardan en el
catálogo local. La contraseña escrita en el formulario se conserva en memoria
durante la sesión. Para automatizar tras reiniciar o desde la CLI, dejá ese
campo vacío y configurá el archivo de contraseñas de libpq en la cuenta que
ejecuta la tarea. En Windows, la ruta predeterminada es
`%APPDATA%\postgresql\pgpass.conf`. También podés indicar `PGPASSFILE`.
[PostgreSQL · archivo de contraseñas](https://www.postgresql.org/docs/17/libpq-pgpass.html)

El formulario usa `verify-full` como punto de partida. Seleccioná el modo SSL
que corresponda a tu servidor. El monitor consulta el esquema y los datos en
una sola transacción de lectura. En PostgreSQL usa aislamiento de lectura
repetible y un cursor del servidor para leer por lotes.
[PostgreSQL · SSL](https://www.postgresql.org/docs/17/libpq-ssl.html)
