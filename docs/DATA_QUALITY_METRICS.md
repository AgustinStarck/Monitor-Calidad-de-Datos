# Métricas de calidad

La versión 0.2 calcula el dashboard y el perfil sobre el Parquet completo. Los
filtros del explorador cambian la vista tabular. El gráfico del dashboard muestra
hasta 20 columnas, ordenadas por cantidad de faltantes. El perfil de cualquier
columna está disponible en su selector.

- Completitud = celdas no faltantes / celdas totales × 100.
- Unicidad = (filas totales − filas duplicadas excedentes) / filas totales × 100.
- Validez = evaluaciones válidas / evaluaciones realizadas × 100.
- Consistencia = evaluaciones coherentes / evaluaciones de coherencia × 100.
- Integridad referencial = referencias válidas / referencias evaluadas × 100.

Cada denominador vacío se muestra como N/A. El índice inicial promedia
completitud y unicidad con pesos iguales. Las dimensiones que requieren reglas,
referencias o políticas de actualización se muestran como N/A. La configuración
de pesos queda para una versión posterior.

Se consideran faltantes los nulos, NaN y cadenas vacías o compuestas por espacios
Unicode. Los ceros y textos como NA siguen siendo valores presentes. Los
duplicados del dashboard se comparan por fila completa según los valores de
DuckDB. En el perfil, las frecuencias y conteos de cardinalidad excluyen faltantes.
El histograma usa hasta 10 intervalos y las estadísticas numéricas del perfil
excluyen infinitos, que se informan por separado.
