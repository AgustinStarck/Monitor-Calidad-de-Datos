# Transformaciones

La versión 0.1 registra las opciones de importación en el catálogo. En CSV, forzar
texto mantiene los ceros iniciales. La inferencia opcional examina hasta 10.000
filas y propagará los errores de lectura. XLSX importa los valores que Excel dejó
en caché para las fórmulas. Una fórmula sin caché puede aparecer como nula.
En 0.2 se puede eliminar una fila si alguna de las columnas seleccionadas tiene
un faltante. El relleno actúa sobre una columna mediante valor constante, moda,
media o mediana. Media y mediana se ofrecen para tipos flotantes y excluyen
infinitos. La moda usa el menor valor en caso de empate. El relleno constante
valida el tipo de la columna.

Cada operación confirmada crea un Parquet y registra el dataset padre, sus
parámetros y filas afectadas. La versión 0.3 agrega edición de celdas y
operaciones de filas y columnas. La deduplicación usa igualdad exacta en las
claves y trata los nulos como equivalentes. Al conservar la primera o la última
ocurrencia, mantiene el orden relativo de las filas conservadas. Los cambios de
tipo con valores incompatibles o pérdida detectada no se guardan.

En 0.4, las claves de join deben tener el mismo tipo en ambos datasets.
Los nulos y NaN no coinciden como claves. Los conteos previos se calculan
agrupando claves, sin materializar el producto del join. La concatenación
no convierte automáticamente columnas de tipos distintos. La concatenación
horizontal rellena con nulos hasta la longitud de la tabla más larga.

Las agregaciones ignoran nulos. COUNT ROWS cuenta todas las filas, mientras
que COUNT DISTINCT excluye nulos. Pivot admite hasta 1.000 categorías por
operación y distingue nombres de salida que colisionan. Unpivot requiere un tipo
común para las columnas de valores y conserva los nulos.
