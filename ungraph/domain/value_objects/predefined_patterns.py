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


PATTERN_REGISTRY: Dict[str, GraphPattern] = {
    FILE_PAGE_CHUNK_PATTERN.name: FILE_PAGE_CHUNK_PATTERN,
    GRAPHRAG_ENTITY_COMMUNITY_PATTERN.name: GRAPHRAG_ENTITY_COMMUNITY_PATTERN,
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



