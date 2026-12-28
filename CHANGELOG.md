# Changelog

Todos los cambios relevantes de `ungraph` se anotan aquí. El formato sigue
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa
[Semantic Versioning](https://semver.org/lang/es/) con una regla propia en la serie `0.x`: cada
versión sube el tercer dígito (`0.2.1` → `0.2.2`), traiga correcciones o funciones nuevas. Los
cambios de comportamiento se avisan en `Changed`.

Las notas anteriores a 0.1.6 viven en `CHANGELOG_v0.1.5.md` y en la historia de git de `RELEASE_NOTES.md`.

## [Unreleased]

## [0.2.2] - 2026-12-28

Hay que reingerir los PDF, HTML y Markdown, y los TXT cuyas tildes se guardaron corruptas. Antes
hay que borrarlos del grafo: los pasos están en `docs/guides/sp-migration-0.2.2.md`.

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
- `RelationSchema.signatures`: tipos de entidad admitidos en la cabeza y en la cola de
  cada tipo de relación. `verify_relations` voltea una relación que solo encaja al revés
  (motivo `"dirección corregida"`, conserva su estado) y deja en `Extracted` la que no
  encaja de ningún modo. Las candidatas de apoyo y los extremos sin tipo no se juzgan.
- `ChunkRepository.retire_relations` (implementado en Neo4j): al reaplicar una respuesta
  corregida, `ApplyDeferredRelationsUseCase` borra las relaciones `hybrid` del chunk que
  la respuesta nueva ya no afirma, salvo las marcadas `Invalid`
  (`DeferredApplyResult.relations_retired`).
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
- `ungraph.utils.cypher_identifiers`: validación única de los identificadores que se
  interpolan en Cypher (etiquetas, propiedades, índices, analizadores fulltext, nombres de
  base de datos, profundidades). Se aplica en índices, GDS, patrones de búsqueda, el
  repositorio tabular, `UnPipeline` y el descubrimiento de conocimiento.
- `ungraph.delete_documents(filenames)`: borra documentos ingeridos sin `saber_id`, con todo lo
  que deriva de ellos.
- Guía de migración desde la 0.2.1, probada en CI sobre un grafo creado con esa versión.
- CI: los tests con Neo4j corren también con el driver `neo4j` 6.
- CI: job `Dependency audit` (pip-audit sobre `uv.lock`, fuente OSV) y Dependabot semanal
  para `uv` y GitHub Actions.
- Fábricas inyectables: `create_ingest_document_use_case` y
  `create_bulk_ingest_documents_use_case` aceptan (keyword-only, opcionales)
  `embedding_service`, `chunking_service`, `document_loader_service` y `chunk_repository`;
  la de lotes también `duplicate_guard`. Lo inyectado se usa tal cual: con
  `embedding_service` no se carga ningún modelo. Sin inyecciones, el comportamiento no cambia.
  `inference_mode="none"` sigue siendo la forma de ingerir sin inferencia.
- Escritura por lotes: `Neo4jChunkRepository(batch_size=N)` escribe los chunks con `UNWIND`
  en lotes de hasta `N` filas (por defecto, fila a fila como antes). La consulta por lotes se
  deriva de la de una fila (`DOCUMENT_STRUCTURE_QUERY`), así que ambas dejan el mismo grafo.
  Funciones públicas: `chunk_structure_row`, `chunk_lineage_params`,
  `document_structure_query`, `document_structure_batch_query`,
  `iter_document_structure_batches` y `extract_document_structure_batch`.
  `_chunk_lineage_params` queda como alias.

### Changed
- **Markdown, cambio de comportamiento:** un `.md` se guarda como Markdown, con sus encabezados,
  tablas, enlaces, listas anidadas y código. Antes se convertía a texto plano. La limpieza actúa
  solo sobre la prosa: conserva la sangría y no toca los bloques de código. Vale también para el
  Markdown que sale de HTML, PDF y celdas de notebook. Las imágenes incrustadas en base64 se
  omiten. Cambia el texto de los chunks: hay que reingerir los `.md`.
- La estrategia `markdown_header` separa por encabezados sin alterar el texto y no confunde con
  un encabezado un comentario `#` dentro de un bloque de código.
- **Limpieza de texto, cambio de comportamiento:** `SimpleTextCleaningService.clean` (y la
  limpieza por defecto de la ingesta) ya no quita tildes ni reemplaza por espacio lo que no
  sea ASCII básico: conserva todo el Unicode ("ñ", "ü", "¿", "€", griego, CJK, emoji) y solo
  normaliza a NFC, elimina caracteres de control (conserva `\n` y `\t`), colapsa espacios y
  conserva los párrafos (`\n\n`). Pasar a ASCII queda como opción explícita
  (`remove_accents=True`). Reingerir un documento cambia el texto guardado de sus chunks.
- **Seguridad, cambio visible:** los identificadores inválidos en Cypher ahora lanzan
  `ValueError` antes de tocar la base: `setup_*_index`, `drop_index`, `clean_graph`,
  `detect_communities` (`write_property`, tipos de relación), `generate_community_summaries`,
  `local_retriever` (`max_depth` entero entre 1 y 3), el repositorio tabular (nombres de
  propiedad o etiqueta declarados a mano deben ser ASCII `[A-Za-z_][A-Za-z0-9_]*`, igual que
  los que produce `sanitize_property`) y `UnPipeline` (nombre de base de datos). Los nombres
  de proyección GDS, `writeProperty` y los tipos de relación de la proyección van como
  parámetros. Las regex de validación existentes pasan de `match` a `fullmatch` (rechazan
  un salto de línea final).
- `gliner`: el texto se pasa al modelo en ventanas de oraciones completas de hasta 64
  palabras (`window_words`). Antes se pasaba el chunk entero, que GLiNER trunca a su
  `max_len` (384 tokens) y en el que rinde peor; `window_words=0` vuelve al
  comportamiento anterior.
- `gliner`: la confianza del modelo se guarda en `Entity.quality_score` (la máxima entre
  las menciones del chunk); antes se descartaba.
- Dependencias del `uv.lock` actualizadas para cerrar avisos de seguridad (de 691 a 3,
  ignorados con su razón en el CI). Saltos de versión destacados: transformers 5,
  sentence-transformers 6, huggingface-hub 1, langchain-neo4j 0.11, docling 2.159,
  unstructured 0.27 (ya no trae nltk), pillow 13, langchain 1.7, cryptography 51.
  `neo4j` sigue en 5.28 y `graphdatascience` en 1.22. El lock topa `torch<2.16`
  (`[tool.uv] constraint-dependencies`) porque la transformers que admite gliner aún
  usa `torch.jit.script`; no afecta a los metadatos publicados.

### Fixed
- `delete_saber(..., documents=[...])` libera el DOI de los documentos borrados. Antes, los
  ingeridos por lotes con DOI se omitían al volver a ingerirlos (`claim_not_acquired_same_doi`).
- `BulkIngestDocumentsUseCase` suelta la reserva del DOI al terminar cada documento. Antes no la
  soltaba nunca: un documento con DOI que cambiaba en su saber no se actualizaba, y un reintento
  tras un fallo se omitía. Las reservas abandonadas caducan a las 24 horas.
- Dos ingestas simultáneas del mismo DOI podían pasar las dos. Ahora solo una obtiene la reserva,
  con una restricción de unicidad en `IngestClaim.claim_key` que se crea sola.
- **TXT, tildes corrompidas:** si el primer carácter no ASCII aparecía después de los primeros
  10 000 bytes, un archivo UTF-8 se leía como windows-1252 ("canciÃ³n"), sin aviso. La
  codificación se comprueba ahora sobre el archivo entero. Esos archivos hay que reingerirlos.
- **HTML, contenido perdido:** solo se guardaba el texto de `<p>`, `<li>`, `<pre>` y
  encabezados. Ahora entran tablas (una línea por fila), citas, definiciones, pies de figura y
  el texto suelto en `<div>` o `<span>`. Además: ya no se pierde el texto que sigue a un
  `<script>` ni el de un segundo `<article>`; las listas anidadas no se duplican; `<br>` separa
  palabras; y se respeta la codificación que declara la página.
- **Encabezados:** la estrategia `markdown_header` (siempre activa en HTML) quitaba los
  encabezados del texto de los chunks y no se guardaban en el grafo. Ahora se conservan.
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

### Security
- `Text2CypherRetriever`: abre la sesión en modo lectura y rechaza también `LOAD CSV`, `SHOW`,
  `USE`, `FOREACH`, APOC, `dbms` y todo `CALL` que no sea una subconsulta o una búsqueda en
  índices. Las palabras dentro de literales ya no bloquean una consulta legítima.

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
