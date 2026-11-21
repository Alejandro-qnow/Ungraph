"""
Patrones de grafo predefinidos.

Estos patrones reflejan estructuras comunes de grafos de conocimiento.
El patrón FILE_PAGE_CHUNK es el patrón de ingesta actual usado en el
sistema. GRAPHRAG_ENTITY_COMMUNITY documenta -- no reemplaza -- la forma
que Inference + GDSService ya producen de facto (Entity/Community) sobre
los Chunks ingeridos con FILE_PAGE_CHUNK; por eso está marcado
``ingestable=False``: no es una forma alternativa de persistir chunks.

Referencias:
- Código actual: src/utils/graph_operations.py::extract_document_structure
- Entity/MENTIONS: ungraph/infrastructure/repositories/neo4j_chunk_repository.py
- Community/IN_COMMUNITY: ungraph/infrastructure/services/gds_service.py::generate_community_summaries
- GraphRAG Pattern Catalog: https://graphrag.com/reference/
"""

from typing import Dict, Union

from ungraph.domain.value_objects.graph_pattern import (
    GraphPattern,
    NodeDefinition,
    RelationshipDefinition
)


# Patrón actual (FILE-PAGE-CHUNK)
# Refleja exactamente la estructura implementada en extract_document_structure
FILE_PAGE_CHUNK_PATTERN = GraphPattern(
    name="FILE_PAGE_CHUNK",
    description="Patrón básico: File contiene Pages, Pages contienen Chunks. Chunks tienen relaciones NEXT_CHUNK entre consecutivos.",
    node_definitions=[
        NodeDefinition(
            label="File",
            required_properties={"filename": str},
            optional_properties={"createdAt": int},
            indexes=["filename"]
        ),
        NodeDefinition(
            label="Page",
            required_properties={
                "filename": str,
                "page_number": int
            },
            optional_properties={},
            indexes=["filename", "page_number"]
        ),
        NodeDefinition(
            label="Chunk",
            required_properties={
                "chunk_id": str,
                "page_content": str,
                "embeddings": list,
                "embeddings_dimensions": int
            },
            optional_properties={
                "is_unitary": bool,
                "chunk_id_consecutive": int,
                "embedding_encoder_info": str,
                "filename": str,
                "page_number": int,
                "source_document_uid": str,
                "source_parent_uids": list,
                "doi_norm": str,
                "primary_parent_uid": str,
            },
            indexes=["chunk_id", "chunk_id_consecutive", "source_document_uid"]
        )
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="File",
            to_node="Page",
            relationship_type="CONTAINS",
            direction="OUTGOING"
        ),
        RelationshipDefinition(
            from_node="Page",
            to_node="Chunk",
            relationship_type="HAS_CHUNK",
            direction="OUTGOING"
        ),
        RelationshipDefinition(
            from_node="Chunk",
            to_node="Chunk",
            relationship_type="NEXT_CHUNK",
            direction="OUTGOING"
        )
    ],
    search_patterns=["basic", "hybrid"]
)


# Patrón GraphRAG (entidades -> comunidades -> resúmenes), ya producido de
# facto por Inference (MENTIONS) + GDSService.generate_community_summaries()
# (IN_COMMUNITY) sobre los Chunks de FILE_PAGE_CHUNK_PATTERN. Se declara
# aquí para que la forma de grafo sea explícita y consultable, NO para
# usarse como ``pattern=`` al ingerir -- ver ``ingestable=False``.
GRAPHRAG_ENTITY_COMMUNITY_PATTERN = GraphPattern(
    name="GRAPHRAG_ENTITY_COMMUNITY",
    description=(
        "Overlay estilo GraphRAG sobre Chunks ya ingeridos: Chunk menciona "
        "Entity (Inference) y Chunk pertenece a Community con resumen "
        "generado por LLM (GDSService). Descriptivo, no ingestable."
    ),
    node_definitions=[
        NodeDefinition(
            label="Chunk",
            required_properties={"chunk_id": str},
            indexes=["chunk_id"],
        ),
        NodeDefinition(
            label="Entity",
            required_properties={"name": str},
        ),
        NodeDefinition(
            label="Community",
            required_properties={"community_id": int},
            optional_properties={
                "summary": str,
                "size": int,
                "generated_at": str,
            },
        ),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="Chunk",
            to_node="Entity",
            relationship_type="MENTIONS",
            direction="OUTGOING",
        ),
        RelationshipDefinition(
            from_node="Chunk",
            to_node="Community",
            relationship_type="IN_COMMUNITY",
            direction="OUTGOING",
        ),
    ],
    search_patterns=["global", "local"],
    ingestable=False,
)


# --- Lexical Graph + Extracted Entities (SIN community) ---
# Estado real actual de las 4 bases (corpusb/corpusa/all-corpora/
# corpusc): Inference ya produce Chunk-MENTIONS->Entity, pero ninguna
# base tiene todavía :Community (verificado con Cypher directo). Overlay
# descriptivo, no ingestable -- subconjunto de GRAPHRAG_ENTITY_COMMUNITY_PATTERN
# sin el nodo Community.
LEXICAL_GRAPH_EXTRACTED_ENTITIES_PATTERN = GraphPattern(
    name="LEXICAL_GRAPH_EXTRACTED_ENTITIES",
    description=(
        "Lexical graph + entidades extraídas, SIN detección de comunidades. "
        "Estado real actual de todas las bases existentes (Inference corrida, "
        "GDS community detection nunca corrido)."
    ),
    node_definitions=[
        NodeDefinition(label="Chunk", required_properties={"chunk_id": str}, indexes=["chunk_id"]),
        NodeDefinition(label="Entity", required_properties={"name": str}),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="Chunk", to_node="Entity",
            relationship_type="MENTIONS", direction="OUTGOING",
        ),
    ],
    search_patterns=["local"],
    ingestable=False,
)


# --- Text Sequence ---
# Proyección del subgrafo (Chunk)-[:NEXT_CHUNK]->(Chunk) ya existente,
# ignorando File/Page. No es una forma alternativa de ingesta -- es una
# *vista* sobre datos que ya están ahí (basta una consulta Cypher distinta,
# no una re-ingesta).
TEXT_SEQUENCE_PATTERN = GraphPattern(
    name="TEXT_SEQUENCE",
    description=(
        "Secuencia plana de texto: solo Chunk + NEXT_CHUNK, sin jerarquía "
        "File/Page. Es una proyección/vista del grafo FILE_PAGE_CHUNK ya "
        "ingerido, no una ingesta alternativa."
    ),
    node_definitions=[
        NodeDefinition(
            label="Chunk",
            required_properties={"chunk_id": str, "page_content": str},
            indexes=["chunk_id"],
        ),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="Chunk", to_node="Chunk",
            relationship_type="NEXT_CHUNK", direction="OUTGOING",
        ),
    ],
    search_patterns=["basic"],
    ingestable=False,
)


# --- Domain Graph ---
# Grafo de dominio real: el taxónomo `subtopic` curado a mano en
# benchmarks/domains/<domain>/manifest.yaml (p. ej. 6 subtemas de
# corpus_c) nunca se persistió en Neo4j -- solo vive en el YAML.
# Se materializa vía scripts/enrich_domain_temporal_metadata.py sobre File
# ya ingeridos (sin reingesta, sin LLM).
DOMAIN_GRAPH_PATTERN = GraphPattern(
    name="DOMAIN_GRAPH",
    description=(
        "Taxonomía de dominio (subtemas curados en manifest.yaml) conectada "
        "a los File ya ingeridos vía BELONGS_TO_SUBTOPIC. Enrichment sobre "
        "datos existentes, sin LLM."
    ),
    node_definitions=[
        NodeDefinition(label="File", required_properties={"filename": str}, indexes=["filename"]),
        NodeDefinition(label="Subtopic", required_properties={"name": str}, indexes=["name"]),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="File", to_node="Subtopic",
            relationship_type="BELONGS_TO_SUBTOPIC", direction="OUTGOING",
        ),
    ],
    search_patterns=["metadata_filtering"],
    ingestable=False,
)


# --- Memory Graph (episodic / semantic / procedural / temporal) ---
# graphrag.com los agrupa bajo "Memory Graph". En Ungraph no existe un
# subsistema de memoria conversacional -- cada variante se mapea a datos
# YA reales del sistema de documentos, sin inventar un caso de uso nuevo:

# Episodic: cada BibliographicArticle ya tiene `ingested_at` poblado por
# Neo4j (coalesce(.., timestamp()) en neo4j_catalog_repository.py:84) --
# una "ingesta" es el episodio.
EPISODIC_MEMORY_GRAPH_PATTERN = GraphPattern(
    name="EPISODIC_MEMORY_GRAPH",
    description=(
        "Episodio = evento de ingesta de un documento. Eje temporal real "
        "ya existente: BibliographicArticle.ingested_at (timestamp Neo4j, "
        "no inventado)."
    ),
    node_definitions=[
        NodeDefinition(
            label="BibliographicArticle",
            required_properties={"document_uid": str, "ingested_at": int},
        ),
    ],
    relationship_definitions=[],
    search_patterns=["metadata_filtering"],
    ingestable=False,
)

# Semantic: alias declarativo del grafo Entity/Fact que Inference ya
# produce (15k-19k entidades reales en las bases existentes) -- la memoria
# semántica cognitiva (hechos/conceptos) es, literalmente, este grafo.
SEMANTIC_MEMORY_GRAPH_PATTERN = GraphPattern(
    name="SEMANTIC_MEMORY_GRAPH",
    description=(
        "Alias declarativo: la 'memoria semántica' (hechos/conceptos) ya "
        "ES el grafo Entity/Fact que Inference produce. No agrega datos "
        "nuevos, documenta la lectura de los existentes bajo este nombre."
    ),
    node_definitions=[
        NodeDefinition(label="Entity", required_properties={"name": str}),
        NodeDefinition(label="Fact", required_properties={"predicate": str}),
    ],
    relationship_definitions=[],
    search_patterns=["local"],
    ingestable=False,
)

# Procedural: secciones estilo IEEE (I. INTRODUCTION, III. METHODS, ...)
# detectadas en el markdown post-Docling vía section_detection_service.py.
# Cobertura PARCIAL y documentada (~60-70% de corpus_c en el spot
# check de esta sesión; algunos papers no usan numeración romana) -- no se
# infla el resultado.
PROCEDURAL_MEMORY_GRAPH_PATTERN = GraphPattern(
    name="PROCEDURAL_MEMORY_GRAPH",
    description=(
        "Secuencia de secciones tipo paper (Introduction/Methods/Results/...) "
        "detectadas por regex sobre el markdown ya extraído. Cobertura "
        "PARCIAL -- solo papers con numeración romana de sección (~60-70% "
        "en el spot check de corpus_c); no todos los formatos la tienen."
    ),
    node_definitions=[
        NodeDefinition(label="Chunk", required_properties={"chunk_id": str}, indexes=["chunk_id"]),
        NodeDefinition(
            label="Section",
            required_properties={"title": str, "order": int},
            optional_properties={"filename": str},
        ),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="Chunk", to_node="Section",
            relationship_type="PART_OF_SECTION", direction="OUTGOING",
        ),
    ],
    search_patterns=["pattern_matching"],
    ingestable=False,
)

# Temporal: fecha de publicación curada en manifest.yaml (`date` por
# paper) nunca persistida en Neo4j -- se materializa junto con Domain Graph
# en el mismo script de enrichment, sin LLM.
TEMPORAL_MEMORY_GRAPH_PATTERN = GraphPattern(
    name="TEMPORAL_MEMORY_GRAPH",
    description=(
        "Fecha de publicación curada (manifest.yaml) persistida como "
        "File.published_date + cadena PUBLISHED_BEFORE dentro del mismo "
        "subtema. Enrichment sobre datos existentes, sin LLM."
    ),
    node_definitions=[
        NodeDefinition(
            label="File",
            required_properties={"filename": str},
            optional_properties={"published_date": str},
            indexes=["filename"],
        ),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="File", to_node="File",
            relationship_type="PUBLISHED_BEFORE", direction="OUTGOING",
        ),
    ],
    search_patterns=["metadata_filtering"],
    ingestable=False,
)


# --- Lexical Graph + Hypothetical Questions ---
# TemplateDomainQuestionGenerator / LlmDomainQuestionGenerator ya generan
# preguntas (se inyectan como hints de prompt en Inference) pero nunca se
# persisten. Dirección de la relación según graphrag.com: la pregunta
# apunta al chunk que la respondería.
HYPOTHETICAL_QUESTIONS_PATTERN = GraphPattern(
    name="HYPOTHETICAL_QUESTIONS",
    description=(
        "Preguntas hipotéticas generadas (TemplateDomainQuestionGenerator / "
        "LlmDomainQuestionGenerator ya existentes) persistidas como nodos "
        "Question con HAS_QUESTION hacia el Chunk que las respondería."
    ),
    node_definitions=[
        NodeDefinition(label="Chunk", required_properties={"chunk_id": str}, indexes=["chunk_id"]),
        NodeDefinition(label="Question", required_properties={"text": str}),
    ],
    relationship_definitions=[
        RelationshipDefinition(
            from_node="Question", to_node="Chunk",
            relationship_type="HAS_QUESTION", direction="OUTGOING",
        ),
    ],
    search_patterns=["hypothetical_question"],
    ingestable=False,
)


PATTERN_REGISTRY: Dict[str, GraphPattern] = {
    FILE_PAGE_CHUNK_PATTERN.name: FILE_PAGE_CHUNK_PATTERN,
    GRAPHRAG_ENTITY_COMMUNITY_PATTERN.name: GRAPHRAG_ENTITY_COMMUNITY_PATTERN,
    LEXICAL_GRAPH_EXTRACTED_ENTITIES_PATTERN.name: LEXICAL_GRAPH_EXTRACTED_ENTITIES_PATTERN,
    TEXT_SEQUENCE_PATTERN.name: TEXT_SEQUENCE_PATTERN,
    DOMAIN_GRAPH_PATTERN.name: DOMAIN_GRAPH_PATTERN,
    EPISODIC_MEMORY_GRAPH_PATTERN.name: EPISODIC_MEMORY_GRAPH_PATTERN,
    SEMANTIC_MEMORY_GRAPH_PATTERN.name: SEMANTIC_MEMORY_GRAPH_PATTERN,
    PROCEDURAL_MEMORY_GRAPH_PATTERN.name: PROCEDURAL_MEMORY_GRAPH_PATTERN,
    TEMPORAL_MEMORY_GRAPH_PATTERN.name: TEMPORAL_MEMORY_GRAPH_PATTERN,
    HYPOTHETICAL_QUESTIONS_PATTERN.name: HYPOTHETICAL_QUESTIONS_PATTERN,
}


def resolve_graph_pattern(value: Union[str, GraphPattern]) -> GraphPattern:
    """Resuelve un nombre registrado (o un ``GraphPattern`` ya construido) a
    la instancia concreta. Lanza ``KeyError`` con los nombres válidos si
    ``value`` es un string que no está en ``PATTERN_REGISTRY``.
    """
    if isinstance(value, GraphPattern):
        return value
    try:
        return PATTERN_REGISTRY[value]
    except KeyError:
        raise KeyError(
            f"Patrón de grafo desconocido: '{value}'. "
            f"Disponibles: {sorted(PATTERN_REGISTRY)}"
        ) from None



