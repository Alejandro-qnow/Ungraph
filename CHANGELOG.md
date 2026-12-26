# Changelog

Todos los cambios relevantes de `ungraph` se anotan aquí. El formato sigue
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa
[Semantic Versioning](https://semver.org/lang/es/). En la serie `0.x`, una versión
menor (`0.2.0`) trae funcionalidad nueva y puede ajustar APIs marcadas como
experimentales; una versión de parche (`0.2.1`) solo corrige errores.

Las notas anteriores a 0.1.6 viven en `CHANGELOG_v0.1.5.md` y en la historia de git de `RELEASE_NOTES.md`.

## [Unreleased]

### Added
- `ungraph.evaluation.extraction_metrics`: precisión, cobertura y F1 de entidades
  (con y sin tipo), de relaciones tipadas y de pares sin tipo, y anclaje de la evidencia
  (evidencia literal en el texto y coincidencia con las oraciones de evidencia del
  gold). `run_extraction_eval` corre cualquier `InferenceService` sobre documentos gold
  sin Neo4j, y `restrict_gold` arma vistas del gold.
- `ungraph.evaluation.docred`: cargador del formato DocRED (y de Re-DocRED), con la
  traducción de tipos de entidad de spaCy, GLiNER y LLM a las clases de DocRED. Ungraph
  no distribuye los datos.
- `Settings.inference_gliner_threshold` y `Settings.inference_gliner_window_words`.
- `HybridInferenceService` (experimental): une las entidades de varios extractores locales,
  un router determinista decide qué chunks necesitan relaciones tipadas, un
  `RelationExtractor` intercambiable las propone (síncrono o diferido a un agente externo)
  y `verify_relations` las marca `Curated`, `Extracted` o `Invalid` según su evidencia
  literal, el esquema y los extremos.
- `JsonlRelationTaskQueue`: cola de tareas de relaciones en archivos JSONL, para que un
  agente fuera del proceso las resuelva sin bloquear la ingesta.
- `Relation.evidence`: frase del chunk que sustenta la relación.
- `RelationSchema.inverses`, `RelationSchema.chains` y `RelationSchema.implies`: tipos
  inversos o simétricos, reglas de cadena `(r1, r2, r3)` e implicaciones
  (`rdfs:subPropertyOf`). El modo `hybrid` las aplica de forma determinista sobre las
  relaciones aceptadas; cada hecho derivado lleva la evidencia de sus premisas.
- `inference_mode="hybrid"` se arma desde `create_inference_service` (antes lanzaba
  `NotImplementedError`): GLiNER + spaCy para entidades y, con
  `inference_hybrid_queue_dir`, una tarea de relaciones por chunk. Campos nuevos:
  `inference_hybrid_queue_dir`, `inference_hybrid_relation_types`,
  `inference_hybrid_schema_id`, `inference_hybrid_use_gliner` e `inference_gliner_model`.
- `ApplyDeferredRelationsUseCase` y `create_apply_deferred_relations_use_case`: aplican al
  grafo las respuestas que llegan después de la ingesta, con la misma verificación que la
  ruta síncrona. La cola registra qué respuesta se aplicó; una respuesta nueva se vuelve
  a aplicar.
- Neo4j guarda `evidence` en las relaciones inferidas.
- Zona gris del modo `hybrid`: `RelationReview` y `JsonlRelationTaskQueue.submit_review` /
  `list_reviews` registran veredictos de un crítico; `TypeReliability` aprende de ellos
  la fiabilidad de cada tipo de relación. Con revisiones, `Curated` exige un tipo revisado
  y que `confianza × fiabilidad del tipo` llegue a un umbral
  (`inference_hybrid_min_curated_score`, `inference_hybrid_min_type_reviews`),
  y `HybridInferenceService.review_order` prioriza qué revisar. Las relaciones derivadas
  por reglas se guardan con `extraction_method="hybrid:rule"`.
- `RelationTask.compact_candidates()` y `CandidateEntity.support`: las candidatas en una
  lista corta para un prompt (`"nombre (TIPO)"`, o solo `"nombre"` para las de apoyo),
  alrededor de la mitad de largo que serializarlas como objetos.
- `NounPhraseCandidateService` (experimental) e `inference_hybrid_noun_phrases`: frases
  nominales de spaCy, y su extensión con `de` / `of`, como entidades candidatas del modo
  `hybrid`, para que conceptos comunes y nombres compuestos puedan entrar en relaciones.
- Al comparar menciones (`normalize_mention`) también se ignoran los artículos iniciales
  en español (`el`, `la`, `los`, `las`, `lo`, `un`, `una`, `unos`, `unas`).
- `ungraph.evaluation.crossre`: cargador de CrossRE / Multi-CrossRE (relaciones anotadas de
  forma exhaustiva por oración, seis dominios, traducciones a 26 idiomas entre ellos español).
- `ungraph.evaluation.brat`: cargador del formato standoff de BRAT (`.txt` + `.ann`), con
  fragmentos discontinuos y equivalencias `same-as`; sirve para corpus como eHealth-KD.
- `ungraph.evaluation.redfm`: cargador del formato RED^FM (Babelscape), con pasajes en
  varios idiomas, entre ellos español. Ungraph no distribuye los datos.

### Changed
- `gliner`: el texto se pasa al modelo en ventanas de oraciones completas de hasta 64
  palabras (`window_words`). Antes se pasaba el chunk entero, que GLiNER trunca a su
  `max_len` (384 tokens) y en el que rinde peor; `window_words=0` vuelve al
  comportamiento anterior.
- `gliner`: la confianza del modelo se guarda en `Entity.quality_score` (la máxima entre
  las menciones del chunk); antes se descartaba.

### Fixed
- `import ungraph` ya no carga el `.env` en `os.environ`. Antes buscaba hacia arriba desde
  el paquete y, dentro del entorno de un proyecto anfitrión, exportaba todas las
  variables de su `.env` (no solo las de Ungraph). `Settings` sigue leyendo el `.env` del
  directorio de trabajo sin tocar el entorno; cargarlo en el entorno es decisión de la
  aplicación (`load_dotenv_files()`, que usa la CLI). `PYTHON_DOTENV_DISABLED` desactiva
  la lectura.
- Tests: se retiran 18 suites que pytest no ejecutaba (importaban `src/`); el contrato de
  `GraphPattern`, las guardas de Cypher y las de las entidades de dominio quedan en
  `tests/unit`.
- `hybrid`: el router ya no cuenta las candidatas de apoyo (frases nominales) para decidir
  si un chunk se escala; con ellas casi todo chunk llegaba al extractor de relaciones.
- `hybrid`: con revisiones en la cola, una relación podía quedar `Curated` sin que sus
  extremos aparecieran en la evidencia; la fiabilidad por tipo ahora solo restringe, y
  `Curated` sigue exigiendo la verificación textual.
- `hybrid`: las revisiones hechas por el mismo agente que extrajo la tarea ya no cuentan
  para la fiabilidad por tipo.
- `hybrid`: las frases nominales ya no se guardan como entidades salvo que sean extremo
  de una relación, y la aplicación diferida guarda primero los extremos
  (`mention_facts_for`) para que `save_relations` no descarte relaciones cuyas entidades
  no estaban en el grafo.
- `hybrid`: los ids de relación son deterministas por chunk y triple; reaplicar una
  respuesta de la cola actualiza la misma arista en vez de duplicarla.
- El extra `infer-gliner` declara `protobuf`: sin él, cargar el modelo por defecto
  fallaba en un entorno limpio y la fábrica devolvía `None` sin inferencia.
- **PDF, contenido perdido:** la ingesta de un PDF guardaba solo su primer fragmento, sin
  avisar (511 de unos 42 000 caracteres en un artículo de 17 páginas). Ahora entran todas las
  páginas. Un PDF ingerido con una versión anterior hay que volver a ingerirlo.
- **PDF, páginas en blanco:** si Docling deja una página sin texto (p. ej. porque falla su
  OCR), se usa el texto que trae el PDF y queda un aviso en el log.
- **PDF, página:** cada chunk de un PDF lleva en `page_number` la página del archivo, y
  ningún chunk cruza de página. El cargador devuelve un `Document` por página.
- **PDF, instalación:** con `langchain-docling` 3, `pip install ungraph` no trae el lector de
  PDF y la carga fallaba. Se añade el extra `ungraph[pdf]`; sin él, `supports()` responde
  `False` para `.pdf` y el error dice qué instalar.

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
