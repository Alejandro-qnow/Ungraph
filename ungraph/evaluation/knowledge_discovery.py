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

from ungraph.domain.value_objects.relation_types import STRUCTURAL_RELATION_TYPES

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


def _entity_bridge_scores(
    driver: Driver,
    *,
    database: str,
    exclude_entity_types: tuple = ("Person", "Location"),
    graph_name: str = "ungraph-entity-betweenness",
) -> Dict[str, float]:
    """Score por entidad = span multi-documento + betweenness normalizado (GDS).

    Proxy determinista de "candidata a puente inter-documento": una entidad
    mencionada en varios ``source_document_uid`` distintos, y/o que actúa
    estructuralmente como puente (betweenness alto), es más interesante para
    criticar primero que una mención trivial de un solo documento. Excluye tipos
    de entidad de bajo valor para este propósito (``Person``/``Location`` -- en
    corpus_a, 602 de ~2100 entidades son "Person", en su mayoría autores
    citados, no conceptos). Degrada con gracia (betweenness=0 para todas) si GDS
    no está disponible -- el span multi-documento solo no requiere GDS.
    """
    span: Dict[str, int] = {}
    with driver.session(database=database) as session:
        rows = session.run(
            """
            MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
            WHERE NOT e.type IN $excluded
            RETURN e.name AS name, count(DISTINCT c.source_document_uid) AS span
            """,
            excluded=list(exclude_entity_types),
        )
        for rec in rows:
            span[rec["name"]] = int(rec["span"])

    betweenness: Dict[str, float] = {}
    try:
        with driver.session(database=database) as session:
            session.run("RETURN gds.version() AS v").single()
            exists = session.run(
                "CALL gds.graph.exists($name) YIELD exists", name=graph_name
            ).single()["exists"]
            if exists:
                session.run("CALL gds.graph.drop($name)", name=graph_name)
            session.run(
                """
                CALL gds.graph.project(
                    $name, 'Entity', {ALL: {type: '*', orientation: 'UNDIRECTED'}}
                )
                """,
                name=graph_name,
            )
            try:
                rows = session.run(
                    """
                    CALL gds.betweenness.stream($name)
                    YIELD nodeId, score
                    RETURN gds.util.asNode(nodeId).name AS name, score
                    """,
                    name=graph_name,
                )
                raw = {rec["name"]: float(rec["score"]) for rec in rows}
                max_score = max(raw.values()) if raw else 0.0
                if max_score > 0:
                    betweenness = {k: v / max_score for k, v in raw.items()}
            finally:
                session.run("CALL gds.graph.drop($name)", name=graph_name)
    except Exception as exc:  # noqa: BLE001 -- GDS opcional
        logger.warning("GDS no disponible para betweenness, se usa solo span: %s", exc)

    names = set(span) | set(betweenness)
    return {n: span.get(n, 0) + betweenness.get(n, 0.0) for n in names}


def find_priority_relations_to_critique(
    driver: Driver,
    *,
    database: str = "neo4j",
    limit: int = 20,
    exclude_entity_types: tuple = ("Person", "Location"),
) -> List[Dict[str, Any]]:
    """Relaciones ``Extracted`` (sin criticar) ordenadas por prioridad de puente.

    En vez de criticar TODAS las relaciones a ciegas (costoso, mayormente ruido:
    coautores que co-ocurren, citas bibliográficas), prioriza las que conectan
    entidades con señal real de puente inter-documento (span multi-doc +
    betweenness). Devuelve también ``provenance_ref`` (chunk de origen) para que
    el llamador use evidencia precisa (el chunk exacto), no una agregación amplia.
    """
    scores = _entity_bridge_scores(driver, database=database, exclude_entity_types=exclude_entity_types)
    if not scores:
        return []

    out: List[Dict[str, Any]] = []
    with driver.session(database=database) as session:
        rows = session.run(
            """
            MATCH (a:Entity)-[r]->(b:Entity)
            WHERE r.curation_state = 'Extracted'
              AND NOT r.relation_type IN $structural_types
              AND r.relation_id IS NOT NULL
              AND r.provenance_ref IS NOT NULL
            RETURN r.relation_id AS relation_id, a.name AS source_name, b.name AS target_name,
                   r.relation_type AS relation_type, r.provenance_ref AS provenance_ref,
                   r.extraction_method AS extraction_method, r.confidence AS confidence
            """,
            structural_types=list(STRUCTURAL_RELATION_TYPES),
        )
        for rec in rows:
            src, tgt = rec["source_name"], rec["target_name"]
            if src not in scores or tgt not in scores:
                continue  # excluido por tipo de entidad (Person/Location) o sin span
            priority = scores[src] + scores[tgt]
            out.append(
                {
                    "relation_id": rec["relation_id"],
                    "source_name": src,
                    "target_name": tgt,
                    "relation_type": rec["relation_type"],
                    "provenance_ref": rec["provenance_ref"],
                    "extraction_method": rec["extraction_method"],
                    "confidence": rec["confidence"],
                    "priority_score": priority,
                }
            )
    out.sort(key=lambda r: r["priority_score"], reverse=True)
    return out[:limit]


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
