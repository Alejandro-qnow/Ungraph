# Changelog

Todos los cambios relevantes de `ungraph` se anotan aquí. El formato sigue
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa
[Semantic Versioning](https://semver.org/lang/es/). En la serie `0.x`, una versión
menor (`0.2.0`) trae funcionalidad nueva y puede ajustar APIs marcadas como
experimentales; una versión de parche (`0.2.1`) solo corrige errores.

Las notas anteriores a 0.1.6 viven en `CHANGELOG_v0.1.5.md` y en la historia de git de `RELEASE_NOTES.md`.

## [0.2.1] - 2026-12-22

Primera versión de la serie 0.2 publicada en PyPI. Incluye todo lo de 0.2.0.

### Fixed
- Cargar archivos `.docx` fallaba en una instalación mínima: `python-docx` pasa a ser
  dependencia declarada.
- `ungraph.__version__` también se resuelve cuando el paquete se instala con su nombre de
  prueba (`ungraphx`, en TestPyPI).

## [0.2.0] - 2026-12-22

Publicada solo en TestPyPI (como `ungraphx`). La prueba de instalación desde ahí encontró
los dos fallos que corrige 0.2.1.


### Added
- **Ingesta por saber:** `DocumentSpec` / `DocumentIdentity` (nombre lógico, `saber_id`,
  propiedades extra en `File`/`Page`/`Chunk`), guard de duplicados por saber,
  `ungraph.delete_saber(saber_id, documents=None)` y `ungraph.list_saber_documents(saber_id)`.
  Solo con el patrón `FILE_PAGE_CHUNK`.
- **`IngestSession`:** ingesta por lotes con el modelo de embeddings cargado una sola vez
  y `embedding_offline` (`never` / `auto` / `always`, también `UNGRAPH_EMBEDDING_OFFLINE`).
- **`inference_mode="none"`** para escribir solo el grafo léxico, e **`inference_mode="gliner"`**
  (NER zero-shot local; extra `ungraph[infer-gliner]`).
- **Notebooks Jupyter (`.ipynb`)** como documento: una celda no vacía por página, con
  metadatos de celda y huellas de fuente y salidas.
- **`UnPipeline`** (experimental): orquestador reusable de ingesta `sources -> Neo4j` con
  política de reintento.
- Página de documentación "Alcance y límites".

### Changed
- `ungraph.__version__` se lee de los metadatos del paquete instalado (estaba fijo en `0.1.5`).
- `BulkIngestDocumentsUseCase.close()` también cierra los drivers del catálogo.
- Descubrimiento de conocimiento: detección de comunidades determinista, variante
  atribuida por similitud semántica y ranking de entidades por especificidad en
  `corpus_orientation`.
- `evaluate_gold_against_neo4j(..., fuzzy=True)`: matching difuso opcional; el default
  sigue siendo exacto.

### Fixed
- `UnPipeline(raw_folder=...)` fallaba sin el extra `cli` porque importaba la CLI
  (`typer`). La lista de formatos soportados vive ahora en `ungraph.utils.document_paths`.

### Known limitations
- `ingest_tabular` todavía no acepta `saber_id`: dos saberes con la misma tabla comparten
  nodos. No ingieras tablas en un saber que quieras poder borrar.

## [0.1.6] - 2026-11-30

### Added
- Catálogo de patrones de grafo GraphRAG; retrievers `Text2CypherRetriever` (solo lectura:
  bloquea escrituras), `hypothetical_question_retriever` y
  `global_community_summary_retriever` (resúmenes de comunidad generados con LLM).

### Fixed
- Índice vectorial con `CREATE VECTOR INDEX` nativo (Neo4j 5.13+; `createNodeIndex` ya no existe).
- `Settings` ignora variables de entorno extra en vez de rechazarlas.

### Changed
- El sdist tiene el mismo alcance que el wheel: solo el paquete instalable.

### Nota
- Los artefactos publicados de 0.1.6 se construyeron desde un árbol de trabajo con cambios
  sin commitear: incluyen `UnPipeline`, el servicio GLiNER y los overlays de patrón, que se
  documentan recién en 0.2.0. `ungraph.__version__` reporta `0.1.5` en esa versión.
