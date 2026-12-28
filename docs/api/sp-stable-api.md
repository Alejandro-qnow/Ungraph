# API estable de Ungraph

Ungraph tiene un consumidor de referencia que la usa en producción. La API **estable** es
exactamente lo que ese consumidor importa y usa; todo lo demás es experimental.

## Qué es estable

Agrupado por capa (de dentro hacia fuera):

- **Dominio (entidades y value objects):** `Chunk`, `Document`, `Embedding`,
  `DocumentContext`, `DuplicateCheckResult`.
- **Dominio (servicios y repositorios, contratos):** `ChunkingService.chunk`,
  `DocumentLoaderService.load`, `EmbeddingService` (`generate_embedding`,
  `generate_embeddings_batch`), `DuplicateGuardService.evaluate`.
- **Aplicación (casos de uso):** `IngestDocumentUseCase` (constructor y `execute` con
  `chunk_size`, `chunk_overlap`, `clean_text`), `BulkIngestDocumentsUseCase` (constructor,
  `execute` y `close`), `create_ingest_document_use_case` y
  `create_bulk_ingest_documents_use_case` (parámetros keyword-only), `INFERENCE_DISABLED_MODES`
  (incluye `"none"`).
- **Infraestructura (servicios y repositorios):** `HuggingFaceEmbeddingService`,
  `LangChainChunkingService`, `LangChainDocumentLoaderService`,
  `HeuristicContextOptimizationService`, `TemplateDomainQuestionGenerator`,
  `Neo4jIndexService`, `Neo4jCatalogRepository`, `Neo4jChunkRepository` (incluidos
  `save_batch`, `database` y `batch_size`), `chunk_structure_row` y `chunk_lineage_params`.
- **Transitorio (se retira cuando el consumidor migre a la escritura por lotes de ungraph):**
  `Neo4jChunkRepository._get_driver` y `_chunk_lineage_params`. Son privados; se mantienen
  solo para no romper la subclase de un consumidor que hereda del repositorio.
- **Utilidades:** `ungraph.utils.graph_operations.merge_retrieval_context_view`.
- **Configuración:** `ungraph.core.configuration.get_settings` y los campos `neo4j_database`
  y `embedding_model` de `Settings`.
- **API pública:** `ungraph.bulk_ingest_documents(paths, chunk_size=, chunk_overlap=, clean_text=)`.

## Qué es experimental

No tiene garantías de estabilidad entre versiones menores:

- `hybrid` y cualquier `inference_mode` distinto de `"none"`.
- Descubrimiento de conocimiento: `discover_knowledge`, `corpus_orientation`, `mine_knowledge`.
- `ungraph.reasoning` y la validación de relaciones (`critique_*`, `reason_over_graph`).
- Patrones de búsqueda avanzados y la CLI.

## Regla de cambios

- Romper algo estable (quitar un símbolo, renombrar un parámetro, cambiar un campo o
  volver posicional un parámetro keyword-only) exige una
  **nota destacada** en la sección `Changed` de `CHANGELOG.md`. Cada versión sube el tercer
  dígito (`0.2.1` → `0.2.2`), así que el número por sí solo no avisa de la ruptura.
- El test de contrato debe actualizarse **en el mismo cambio**.
- Los cambios en lo experimental también se documentan en el CHANGELOG.

## Test de contrato

`tests/unit/test_consumer_contract_unit.py`. Corre sin Neo4j, sin red y sin modelos:
verifica importaciones, firmas, campos de dataclasses y las claves de la fila de fragmentos
que el consumidor usa. Si falla, un cambio rompe al consumidor.
