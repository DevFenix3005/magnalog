# AGENTS.md — Lector y Analizador de Logs (PyQt6 + MVVM + Conda/Poetry)

## Contexto del proyecto
- Aplicación de escritorio multiplataforma en Python con **PyQt6** bajo el patrón arquitectónico **MVVM (Model-View-ViewModel)** para cargar, parsear, filtrar y analizar archivos de logs.
- Los registros procesados se almacenan en una **base de datos en memoria** (ej. SQLite `:memory:` o DuckDB) para consultas rápidas, filtrado y búsqueda.
- Cada línea de log puede parsearse mediante distintas estrategias configurables:
  - Expresiones regulares (`regex`) con grupos nombrados o posicionales.
  - Delimitadores (`espacios`, `tabs`, `plecas |`, `comas ,` u otros caracteres especiales).
  - Estructuras `JSON` por línea (NDJSON / JSON Lines).

## Entorno y comandos (Conda + Poetry)
- El intérprete base proviene de un entorno **Conda** y las dependencias/empaquetado se gestionan con **Poetry** (`pyproject.toml` y `poetry.lock`).
- Ejecuta siempre los comandos mediante `poetry run` dentro del entorno Conda activo (nunca uses el Python global ni `pip install` directo).
- Gestiona dependencias únicamente con:
  - `poetry add <paquete>`
  - `poetry add --group dev <paquete>`
- No crees ni modifiques entornos virtuales propios de Poetry si Conda gestiona el entorno (`virtualenvs.create false`).
- Tras editar código, ejecuta las herramientas de estilo y análisis estático configuradas en `pyproject.toml`:
  - `poetry run ruff check .`
  - `poetry run ruff format --check .`
- Antes de dar una tarea por terminada, ejecuta la suite de pruebas:
  - `QT_QPA_PLATFORM=offscreen poetry run pytest`
- Informa explícitamente si alguna comprobación falló o no pudo ejecutarse.

## Arquitectura MVVM (Separación estricta de capas)
- **Model (`models/`, `domain/`, `services/`, `repositories/`):**
  - Contiene las entidades de dominio, las estrategias de parseo de logs y el acceso a la base de datos en memoria.
  - **Cero dependencias de `PyQt6`:** El Model debe ser Python puro para garantizar portabilidad y pruebas unitarias rápidas.
- **ViewModel (`viewmodels/`):**
  - Heredero de `QObject` (o `QAbstractTableModel` para tablas de logs) que actúa como puente entre el `Model` y la `View`.
  - Expone el estado de la interfaz, comandos/acciones y progreso mediante `pyqtSignal` y propiedades/métodos invocados por la vista.
  - Orquesta tareas en segundo plano (`QThread` / `QRunnable` + `QThreadPool`) llamando a los servicios del `Model`.
  - **Nunca referencia widgets ni clases de `QtWidgets`** (no importa `QWidget`, `QMainWindow`, `QMessageBox`, etc.).
- **View (`views/`, `ui/`):**
  - Contiene ventanas, diálogos y widgets de `PyQt6`.
  - Se limita exclusivamente a renderizar estado, capturar eventos del usuario y enlazar (binding) controles a señales y comandos del `ViewModel`.
  - **Cero lógica de negocio:** No contiene regex, parseo JSON, sentencias SQL ni transformaciones de datos.

## Reglas del dominio (Logs, Parsers y Base de Datos en Memoria)
- **Patrón Strategy para Parsers:** Implementa una clase base/protocolo común (`RegexParser`, `DelimiterParser`, `JsonLineParser`) en el `Model`.
- **Lectura en streaming / por lotes:** Lee los archivos línea por línea (generadores) e inserta en la base de datos en memoria por lotes (`executemany` / transacciones) sin cargar archivos completos en memoria de UI.
- **Tolerancia a fallos por línea:** Si una línea no coincide con el regex, tiene columnas incompletas o un JSON inválido, captura el fallo sin detener la carga (conservando la línea cruda o marcándola como no parseada).
- **Esquema dinámico y seguridad:** Sanitiza nombres de columnas dinámicas (provenientes de claves JSON o grupos de regex) y usa siempre consultas parametrizadas para filtros y búsquedas.
- **Tablas de alto volumen:** Usa modelos basados en `QAbstractTableModel` con paginación o carga bajo demanda hacia `QTableView`; evita `QTableWidget` para mostrar los logs.

## Reglas específicas de PyQt6
- **Enumeraciones estrictas:** En PyQt6 todos los enums tienen ámbito explícito (`Qt.AlignmentFlag.AlignCenter`, `Qt.ItemDataRole.DisplayRole`, `QMessageBox.StandardButton.Yes`, etc.). No uses sintaxis heredada de PyQt5.
- **Hilo principal (GUI thread):** Nunca bloquees el hilo de la interfaz al abrir archivos grandes, parsear o consultar. Reporta progreso y permite cancelación limpia mediante señales entre workers, `ViewModel` y `View`.
- **Ciclo de vida y memoria:** Asigna `parent` adecuado a widgets y objetos `QObject`, cierra conexiones de BD y detén workers/timers limpiamente al cerrar ventanas (`closeEvent`).

## Pruebas y verificación
- **Model:** Pruebas unitarias puras (sin Qt) para cada estrategia de parseo (`regex`, `espacios`, `tabs`, `|`, `,`, `JSON`), manejo de líneas malformadas, inserción por lotes y consultas en la BD en memoria.
- **ViewModel:** Pruebas instanciando el `ViewModel` sin necesidad de levantar ventanas, verificando que emita las señales esperadas y actualice su estado ante acciones y errores.
- **View:** Pruebas de integración ligera con `pytest-qt` (`qtbot`) en modo headless (`QT_QPA_PLATFORM=offscreen`) verificando el enlace entre controles y el `ViewModel`.
