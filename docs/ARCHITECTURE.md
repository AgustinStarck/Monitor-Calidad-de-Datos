# Arquitectura

La interfaz Qt envía importaciones y consultas de página a un QThreadPool serial.
El servicio convierte fuentes en Parquet con Polars. DuckDB consulta esos archivos
con proyección de páginas y SQLite guarda metadatos y el último proyecto activo.
El pool serial evita competir entre importaciones. Polars y DuckDB gestionan su
propio paralelismo. La tabla usa QAbstractTableModel y conserva una sola página
en memoria. El flujo de CSV usa un scan lazy y escritura streaming.

En 0.2, DuckDB calcula los contadores del dashboard y los perfiles bajo demanda.
La interfaz conserva el informe y los perfiles del dataset activo. El explorador
traduce reglas estructuradas a SQL y calcula el total filtrado al aplicar cambios.
La misma especificación genera SQL y pandas. La limpieza crea un Parquet nuevo
y publica sus metadatos tras completar la escritura.

Se seleccionó Python 3.14.7 para la ejecución local porque se encontró instalado.
La resolución de dependencias con pip confirmó ruedas compatibles con CPython 3.13
en Windows x64. Las pruebas de ejecución se realizaron en 3.14.7.
Qt usa PySide6-Essentials para incluir los módulos nativos necesarios con una
descarga menor.
