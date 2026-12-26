# Métodos estadísticos

Desde 0.2, DuckDB calcula la mediana, la media y los cuartiles por interpolación
continua. La desviación estándar es muestral y muestra N/A con menos de dos
valores finitos. El histograma usa intervalos de igual ancho y, para una serie
constante, una sola barra.

En 0.5, Pearson mide asociación lineal y Spearman calcula Pearson sobre rangos
con promedio en empates. Cada par excluye filas no finitas. Las columnas
constantes y los pares insuficientes muestran un resultado indefinido.

IQR marca observaciones fuera de Q1 y Q3 ampliados por un múltiplo del rango
intercuartílico. Z-score usa la media y desviación poblacional. MAD usa la
mediana y la desviación absoluta mediana escalada por 1,4826. Isolation Forest
usa una semilla fija y contaminación configurable. Los métodos excluyen filas
con valores no finitos. El gráfico puede muestrear puntos y prioriza los casos
de mayor puntaje. La marca de anomalía indica revisión.

RapidFuzz compara el texto con ordenamiento de palabras, unificación de
mayúsculas, acentos y puntuación. Para evitar comparaciones cuadráticas muy
grandes, el análisis admite hasta 500.000 pares por ejecución. La columna de
bloqueo permite reducirlos exigiendo coincidencia exacta.

En 0.7, un monitor calcula filas y faltantes sobre toda la lectura. La
unicidad se informa cuando la muestra abarca toda la tabla. El muestreo
por reservorio usa una semilla fija y aprovecha el orden de clave primaria
cuando existe. La lectura tiene un presupuesto de 120 segundos.

Para cambios de distribución, la distancia numérica aproxima
Kolmogorov–Smirnov a partir de 101 cuantiles empíricos. La distancia
categórica aplica Jensen–Shannon a 256 grupos estables de valores. Ambas
escalas van de 0 a 1 y comparan con la última lectura exitosa de la misma
serie. Las colisiones en los grupos categóricos reducen la sensibilidad.
La detección excluye las claves primarias y requiere pares de muestras
comparables con al menos dos observaciones por columna. Las distancias
sirven como indicadores de cambio.
