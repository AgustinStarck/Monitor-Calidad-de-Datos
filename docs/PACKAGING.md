# Distribución Windows

## Contenido de la entrega

| Archivo | Uso |
| --- | --- |
| `DataQualityLab-1.0.0-Windows-x64-Setup.exe` | Instala por usuario y registra la desinstalación en Windows |
| `DataQualityLab-1.0.0-Windows-x64-Portable.zip` | Distribución extraíble con GUI, CLI, dependencias y documentación |
| `DataQualityLab/DataQualityLab.exe` | Entrada gráfica de la distribución por carpeta |
| `DataQualityLab/DataQualityLabCLI.exe` | Procesos sin ventana, diagnóstico y versión |
| `SHA256SUMS.txt` | Sumas para verificar los dos archivos de entrega |

El instalador apunta a `%LOCALAPPDATA%\Programs\Data Quality Lab`, agrega el
programa al menú Inicio y ofrece un acceso directo de escritorio opcional.
La edición portable se ejecuta después de extraer la carpeta completa.
Los ejecutables, `_internal`, la documentación y los ejemplos forman la
distribución. El catálogo se guarda por separado en la carpeta de datos
del usuario. La desinstalación gestiona los archivos instalados.

La compilación se realiza en Windows x64. El instalador declara Windows 10
o posterior con capacidad de ejecutar binarios x64 y se verificó en Windows
10 x64. La entrega de este proyecto utiliza ejecutables sin firma Authenticode.
Las sumas identifican los archivos de esta compilación.

## Build reproducible

1. Usá un intérprete Windows x64 de la versión admitida y creá la venv.
2. Instalá las dependencias de desarrollo y release. El código de
   PyInstaller está fijado en `pyproject.toml`. El inventario incluido
   registra las versiones usadas en el build.
3. Prepará Inno Setup y obtené la ruta de `ISCC.exe`.
4. Regenerá los fixtures o usá los incluidos y compilá:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,release]"
.\.venv\Scripts\python.exe examples\generate_demo.py
.\.venv\Scripts\python.exe scripts\build_windows.py --iscc "C:\ruta\ISCC.exe"
```

Se usa la especificación `packaging/windows/DataQualityLab.spec` y
`packaging/windows/installer.iss`. PyInstaller congela los dos puntos de
entrada en una carpeta con extensiones nativas. El script de build incluye
el código fuente de `engine.py` dentro del paquete porque la exportación
de scripts para Excel reutiliza extractos del cargador. También convierte
los Markdown de ayuda a HTML local y reúne avisos de dependencias.
**Ayuda** enlaza al índice HTML y la carpeta de ejemplos de la instalación.
[PyInstaller · formatos de módulos](https://pyinstaller.org/en/latest/hooks.html)

El instalador se construyó con Inno Setup 6.7.4. El compilador se obtiene
del proveedor y se verifica con el SHA-256 de su release. Su uso y
redistribución se rigen por los términos publicados por el proyecto.
[Inno Setup · descargas](https://jrsoftware.org/inno-setup/downloads) ·
[Inno Setup · verificación](https://jrsoftware.org/inno-setup/downloads/verify)

## Validación del paquete

```powershell
.\dist\DataQualityLab\DataQualityLabCLI.exe --self-test
.\.venv\Scripts\python.exe scripts\verify_windows.py --installer ".\dist\DataQualityLab-1.0.0-Windows-x64-Setup.exe"
Get-FileHash .\dist\DataQualityLab-1.0.0-Windows-x64-Setup.exe -Algorithm SHA256
```

El validador ejecuta el diagnóstico y la GUI nativa desde una carpeta de
trabajo separada, con el PATH reducido al sistema. Para el instalador,
realiza una instalación silenciosa en una ubicación temporal, comprueba
su registro y ejecuta nuevamente los binarios instalados. Después lanza
la desinstalación y verifica que se retiren los binarios y se conserve
un archivo de prueba creado por el usuario. Usá un perfil de Windows
que no tenga previamente registrado este producto.

## Dependencias y licencias

El paquete incluye `licencias/inventario.json`, con nombres, versiones y
referencias a los avisos copiados. Python, PySide6, Shiboken6, Qt, DuckDB,
Polars, Arrow, openpyxl, xlrd, SQLite, Psycopg/libpq, NumPy, SciPy,
scikit-learn, Seaborn, Matplotlib, RapidFuzz, SQLGlot y el bootloader de
PyInstaller se distribuyen conforme a los avisos de sus proyectos.
Los archivos de Qt y módulos nativos permanecen separados en `_internal`.
Conservá los avisos y revisá las obligaciones de las dependencias que
correspondan antes de redistribuir una compilación con cambios.
[Qt for Python · licencias](https://doc.qt.io/qtforpython-6/licenses.html)
