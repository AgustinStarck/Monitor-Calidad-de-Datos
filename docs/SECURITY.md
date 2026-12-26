# Seguridad

Las importaciones y consultas se ejecutan localmente. El constructor de filtros
restringe los operadores y escapa identificadores y valores antes de construir
la consulta paginada. El código pandas se genera como texto para ejecutarlo fuera
de la aplicación. El lector XLSX utiliza defusedxml y desactiva
la carga de enlaces externos. Los datos y metadatos del catálogo se guardan en la
carpeta de datos de la aplicación. Una importación fallida intenta limpiar sus
archivos temporales. Si el proceso termina entre la publicación de Parquet y el
commit de SQLite, puede quedar un archivo huérfano que no aparece en el catálogo.

Las exportaciones se escriben en un archivo temporal antes de reemplazar el
destino. El exportador protege las rutas de los originales registrados y las
rutas internas del catálogo. XLSX escribe cadenas como celdas de texto y CSV
antepone un apóstrofo a cadenas con prefijos de fórmula.
