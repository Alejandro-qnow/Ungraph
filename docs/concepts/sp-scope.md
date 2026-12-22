# Alcance y límites

**Idioma:** español (canónico `sp-*`).

Audiencia: quien evalúa si Ungraph le sirve. Qué hace hoy, qué está marcado como experimental y dónde no conviene usarlo. Para la motivación teórica ver [Introducción](sp-introduction.md); para empezar, [Inicio rápido](../guides/sp-quickstart.md).

## Qué es

Ungraph es una librería Python que convierte documentos no estructurados en un grafo de conocimiento en Neo4j, siguiendo tres fases: **Extract → Transform → Inference (ETI)**. Cada entidad o hecho inferido queda anclado al fragmento de texto del que salió, de modo que se puede rastrear su origen.

No es un servicio alojado ni una "memoria de agente" cerrada: es una pieza que se integra en tu aplicación, con tu instancia de Neo4j y tus políticas.

## Qué hace hoy (estable)

| Capacidad | Qué cubre | Entrada en la API |
|---|---|---|
| **Extract** | Carga de PDF, DOCX, Markdown, TXT y HTML; chunking con estrategias explícitas y recomendación de estrategia | `ingest_document`, `suggest_chunking_strategy` |
| **Transform** | Grafo léxico `File → Page → Chunk` con `NEXT_CHUNK` y embeddings por chunk; patrones de grafo declarativos | `GraphPattern`, `search_with_pattern` |
| **Ingesta por lotes** | Varios documentos en una sesión, guard de duplicados por contenido | `bulk_ingest_documents`, `IngestSession` |
| **Tablas** | Filas de CSV/Excel como nodos por claves naturales | `ingest_tabular` |
| **Búsqueda** | Texto completo, vectorial e híbrida; retrievers GraphRAG (básico, parent-child, local, graph-enhanced con GDS) | `search`, `vector_search`, `hybrid_search` |
| **Operación** | Estadísticas del grafo, validación de topología, CLI | `graph_stats`, `validate_topology`, `ungraph --help` |

## Qué está en la API pero es experimental

Estas funciones existen y tienen tests, pero su comportamiento y su firma pueden cambiar entre versiones menores.

- **Slot Infer enchufable** (`inference_mode`): `ner` (spaCy, tipos fijos), `gliner` (tipos arbitrarios con un modelo local), `llm` (entidades y relaciones tipadas, con coste de API), `pattern` (reglas léxicas) o `none` (solo grafo léxico).
- **Curación propose → critique → verify**: un LLM propone y critica; la decisión final la toman la evidencia textual y las reglas del grafo, no otro LLM. Los estados quedan registrados (`Extracted → Curated / Invalid`). Ver `critique_candidate_links`, `critique_prioritized_relations`, `curation_drift`.
- **Descubrimiento de conocimiento** (`discover_knowledge`, `reason_over_graph`): propone **hipótesis** a partir de la estructura del grafo, marcadas como inferidas (`extraction_method="discovery_structural"`) y nunca como hechos extraídos. Un candidato solo cuenta como nuevo si no existe ya como relación, si las dos entidades no aparecen juntas en ningún fragmento (eso sería un hueco de extracción) y si pasa la misma verificación que un hecho extraído.
- **Orientación de corpus** (`corpus_orientation`): un mapa barato del corpus (comunidades y extractos) para que un agente se ubique antes de leer.
- **Ámbito por "saber"** (`DocumentSpec`, `saber_id`, `delete_saber`): agrupa documentos para ingerirlos, reingerirlos y borrarlos juntos. Por ahora solo con el patrón `FILE_PAGE_CHUNK` y no con `ingest_tabular`.

## Límites conocidos

- **Requiere Neo4j 5.13 o superior** (índices vectoriales nativos). Las funciones de comunidades y centralidad necesitan además el plugin GDS (`ungraph[gds]`).
- **La calidad de las entidades depende del texto de origen.** Tablas, referencias bibliográficas y fragmentos numéricos de PDFs producen nombres de entidad ruidosos (códigos, años, celdas sueltas). Conviene filtrar o excluir esas secciones antes de inferir.
- **Los resúmenes de comunidad responden preguntas temáticas, no hechos puntuales.** Para preguntar "¿cuál es el valor / el nombre / la cifra?", usa la búsqueda sobre chunks (vectorial o híbrida); un resumen agregado pierde ese detalle.
- **Un mapa barato no reemplaza la lectura.** `corpus_orientation` reduce el contexto, pero tiende a quedarse en términos generales; para relaciones específicas entre documentos, hay que leer los chunks relevantes.
- **El descubrimiento propone, no afirma.** Sus salidas son hipótesis con traza de la regla que las generó; en dominios sensibles, confírmalas con una persona antes de promoverlas.
- **`inference_mode="llm"`** necesita una clave de API compatible con OpenAI y no es determinista.
- **Estado alpha:** la API puede cambiar entre versiones `0.x`. Los cambios se anotan en las notas de versión.

## Qué no hace

- No aloja datos ni corre como servicio: el grafo vive en tu Neo4j.
- No define una ontología por ti: puedes declarar tipos permitidos, pero el esquema de dominio es tuyo.
- No garantiza que lo inferido sea verdadero: garantiza que se puede rastrear de dónde salió y en qué estado de curación está.
