# MagnaLog

Aplicación de escritorio en PyQt6 para importar, buscar y filtrar archivos de logs. La interfaz está en español.

## Iniciar

Con Python 3.12 o posterior en el entorno Conda `magnalog` y con Poetry disponible, ejecuta estos comandos desde la carpeta que contiene `pyproject.toml`.

```shell
conda activate magnalog
poetry config virtualenvs.create false --local
poetry install
poetry run poe run
```

## Importar y buscar

Selecciona el formato, configura sus opciones y pulsa **Abrir archivo…**. La aplicación lee archivos UTF-8 y acepta una marca BOM al inicio.

| Formato | Configuración |
| --- | --- |
| Delimitador | Espacios en blanco, tabulaciones, pleca, coma o un carácter personalizado. Para nombres de campos, escribe una lista separada por comas. |
| Expresión regular | El patrón debe coincidir con toda la línea. Puedes usar grupos nombrados o posicionales. Por ejemplo, `(?P<nivel>\w+) (?P<mensaje>.+)`. |
| JSON por línea | Cada línea contiene un objeto JSON. Sus claves de primer nivel aparecen como columnas. |

La búsqueda encuentra texto en la línea original. También puedes filtrar por valor de un campo y por estado de parseo. Las líneas inválidas aparecen con su texto original y el error. La tabla muestra hasta 200 registros por página.

La aplicación mantiene los registros en SQLite en memoria. Una importación exitosa reemplaza los registros anteriores. Si cancelas la carga o falla la lectura, puedes seguir consultando los datos que ya estaban cargados.

**Combinar…** abre varios logs con las opciones de lectura seleccionadas. La tabla muestra **Origen** y ordena los eventos por el campo de hora del perfil o por un campo de fecha u hora reconocido. Usa la barra horizontal o arrastra los separadores de las columnas para leer mensajes largos.

- **Recargar** vuelve a parsear el archivo abierto con el formato y las opciones de lectura que aparecen en la ventana. Conserva los filtros que todavía se pueden aplicar.
- **Seguir archivo** muestra las líneas más recientes durante la carga y añade las líneas que se completan mientras otro programa escribe el archivo. La tabla avanza al último resultado que coincide con los filtros activos.
- **Resaltado…** permite crear reglas con texto y un color de fondo. Cada regla busca en todo el evento sin distinguir mayúsculas. Si varias reglas coinciden, se aplica la primera. Guarda un perfil para reutilizar las reglas en otra sesión.

### Trazas multilínea

Activa **Agrupar líneas** y define una expresión regular que reconozca la cabecera de un evento. Por ejemplo, `^\d{2}:\d{2}:\d{2}\|` reconoce líneas que empiezan con una hora seguida por una pleca. La estrategia de lectura parsea solo la cabecera. La tabla muestra el rango de líneas del evento y la búsqueda incluye toda la traza. Con el seguimiento activado, las líneas nuevas se incorporan al evento mientras se escribe el archivo.

### Herramientas de análisis

- **Detalle…** o doble clic abre el texto completo, los campos parseados y hasta diez líneas originales antes y después del evento. Desde ahí puedes copiar el texto original.
- **Línea de tiempo…** permite elegir un campo de fecha u hora y, opcionalmente, uno de nivel. Selecciona un intervalo para filtrar la tabla. La gráfica usa UTC, intervalos de un minuto y secciones más amplias cuando el rango completo es grande.
- **Exportar…** guarda todas las coincidencias de los filtros activos en CSV o NDJSON, incluidas las de otras páginas.
- **Perfiles…** guarda el formato de lectura, la agrupación, las reglas de resaltado y los campos de la línea de tiempo. Al aplicar un perfil, usa **Recargar** para volver a parsear el archivo abierto con esa configuración.

### Investigación

- **Errores repetidos…** agrupa las excepciones por tipo y por los puntos del código que aparecen en la traza. Selecciona un grupo para filtrar la tabla a sus apariciones.
- **Correlacionar** en el menú de una fila busca el ID de solicitud, traza o pedido en todos los archivos abiertos.
- **Filtros avanzados…** combina grupos con AND. Dentro de cada grupo puedes exigir todas las condiciones o cualquiera de ellas. Guarda las combinaciones frecuentes para reutilizarlas entre sesiones.
- **Marcadores…** reúne eventos y notas durante la sesión. Puedes abrir cada evento y exportar los marcadores juntos con su origen y sus notas.

## Tareas de desarrollo

| Comando | Acción |
| --- | --- |
| `poetry run poe run` | Inicia MagnaLog. |
| `poetry run poe format` | Aplica el formato de Ruff. |
| `poetry run poe format-check` | Comprueba el formato con Ruff. |
| `poetry run poe lint` | Revisa el código con Ruff. |
| `poetry run poe test` | Ejecuta las pruebas de Pytest con Qt en modo `offscreen`. |
| `poetry run poe clean` | Elimina el bytecode de Python en `src` y `tests` con PyClean. |
