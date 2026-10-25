"""
Generación determinista de candidatos de descubrimiento (conocimiento NO visto).

Ver ``docs/concepts/knowledge-discovery.md`` para la definición estricta. Resumen:
un candidato cuenta como "nuevo" si (a) no existe ya como arista, (b) no co-ocurre
en ningún chunk ya ingerido (si co-ocurriera sería un gap de extracción, no un
descubrimiento), y (c) se genera por una regla estructural auditable sobre el grafo
ya construido -- aquí, **vecinos comunes sin arista directa**: dos entidades que
co-ocurren, cada una por separado, con un mismo conjunto de terceras entidades en
chunks distintos.

No hay LLM en este módulo: solo Cypher determinista. El harness de crítica
(``ungraph.reasoning.agentic``) decide después si el candidato se eleva a Curated.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from neo4j import Driver

logger = logging.getLogger(__name__)


def find_common_neighbor_candidates(
    driver: Driver,
    *,
    database: str = "neo4j",
    min_common_neighbors: int = 2,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Pares de :Entity sin arista directa que comparten >= N vecinos comunes.

    Un "vecino común" es una tercera entidad con la que ambas co-ocurren
    (cualquier tipo de relación), en chunks potencialmente distintos -- por eso
    el par candidato, en sí, puede no co-ocurrir nunca directamente.
    """
    query = """
    MATCH (a:Entity)-[]-(n:Entity)-[]-(b:Entity)
    WHERE a.name < b.name AND NOT (a)-[]-(b)
    WITH a, b, count(DISTINCT n) AS common_neighbors
    WHERE common_neighbors >= $min_common_neighbors
    RETURN a.name AS source_name, b.name AS target_name, common_neighbors
    ORDER BY common_neighbors DESC
    LIMIT $limit
    """
    out: List[Dict[str, Any]] = []
    with driver.session(database=database) as session:
        for rec in session.run(
            query, min_common_neighbors=min_common_neighbors, limit=limit
        ):
            out.append(
                {
                    "source_name": rec["source_name"],
                    "target_name": rec["target_name"],
                    "common_neighbors": int(rec["common_neighbors"]),
                }
            )
    return out


def find_topological_candidates(
    driver: Driver,
    *,
    database: str = "neo4j",
    similarity_cutoff: float = 0.1,
    limit: int = 50,
    graph_name: str = "ungraph-entity-similarity",
) -> List[Dict[str, Any]]:
    """Pares de :Entity sin arista directa, por similitud topológica real (GDS).

    Generaliza ``find_common_neighbor_candidates`` (conteo artesanal) con
    ``gds.nodeSimilarity`` (Jaccard sobre vecinos compartidos, server-side en
    Neo4j) -- ver docs/concepts/knowledge-discovery.md "Tercera fuente de
    candidatos: topológica". Requiere el plugin GDS en el servidor Neo4j (no
    agrega dependencia Python); si no está disponible, degrada con gracia
    devolviendo una lista vacía (mismo patrón que
    ``GDSService._check_gds_available``) -- Ungraph nunca exige GDS.
    """
    try:
        with driver.session(database=database) as session:
            session.run("RETURN gds.version() AS v").single()
    except Exception as exc:  # noqa: BLE001 -- GDS no instalado/disponible
        logger.warning("GDS no disponible, se omite la fuente topológica: %s", exc)
        return []

    out: List[Dict[str, Any]] = []
    with driver.session(database=database) as session:
        exists = session.run(
            "CALL gds.graph.exists($name) YIELD exists", name=graph_name
        ).single()["exists"]
        if exists:
            session.run("CALL gds.graph.drop($name)", name=graph_name)
        session.run(
            """
            CALL gds.graph.project(
                $name,
                'Entity',
                {ALL: {type: '*', orientation: 'UNDIRECTED'}}
            )
            """,
            name=graph_name,
        )
        try:
            rows = session.run(
                """
                CALL gds.nodeSimilarity.stream($name, {similarityCutoff: $cutoff})
                YIELD node1, node2, similarity
                WITH gds.util.asNode(node1) AS a, gds.util.asNode(node2) AS b, similarity
                WHERE a.name < b.name AND NOT (a)-[]-(b)
                RETURN a.name AS source_name, b.name AS target_name, similarity
                ORDER BY similarity DESC
                LIMIT $limit
                """,
                name=graph_name,
                cutoff=similarity_cutoff,
                limit=limit,
            )
            for rec in rows:
                out.append(
                    {
                        "source_name": rec["source_name"],
                        "target_name": rec["target_name"],
                        "similarity": float(rec["similarity"]),
                    }
                )
        finally:
            session.run("CALL gds.graph.drop($name)", name=graph_name)
    return out


def mentions_text_for_entity(
    driver: Driver, *, database: str, entity_name: str, max_chunks: int = 5
) -> str:
    """Texto de los chunks que mencionan ``entity_name`` (evidencia individual)."""
    query = """
    MATCH (c:Chunk)-[:MENTIONS]->(e:Entity {name: $name})
    RETURN c.page_content AS text
    LIMIT $max_chunks
    """
    texts: List[str] = []
    with driver.session(database=database) as session:
        for rec in session.run(query, name=entity_name, max_chunks=max_chunks):
            t = rec["text"]
            if t:
                texts.append(str(t))
    return "\n".join(texts)
