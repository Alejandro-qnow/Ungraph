"""
Generación determinista de candidatos de descubrimiento (conocimiento NO visto).

Ver ``docs/concepts/sp-scope.md`` para la definición estricta. Resumen:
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

import re

from ungraph.domain.value_objects.entity_quality import is_low_value_entity_name
from ungraph.domain.value_objects.relation_types import STRUCTURAL_RELATION_TYPES
from ungraph.utils.cypher_identifiers import cypher_relationship_type

logger = logging.getLogger(__name__)

_TRAILING_TABLE_NUMBER = re.compile(r"\d+\.\d*\.?$")


def _looks_like_table_fragment(name: str) -> bool:
    """``True`` si ``name`` termina en un numero decimal suelto (``"...40.9"``,
    ``"...0.1."``) -- patron de ruido frecuente al extraer entidades de PDFs:
    celdas de tabla (metricas, resultados) mal fusionadas al nombre de la
    entidad durante la extraccion. No
    cubierto por ``is_low_value_entity_name`` porque el nombre SI tiene letras
    y tokens no numericos (p. ej. "Digital Card Game 40.9") -- la heuristica
    aqui es mas especifica: mira solo el ULTIMO token.
    """
    tokens = name.strip().split()
    return bool(tokens) and bool(_TRAILING_TABLE_NUMBER.search(tokens[-1]))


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
    Neo4j), como tercera fuente de candidatos (topológica). Requiere el plugin GDS en el servidor Neo4j (no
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


def detect_entity_communities(
    driver: Driver,
    *,
    database: str = "neo4j",
    exclude_entity_types: tuple = ("Person", "Location"),
    graph_name: str = "ungraph-entity-communities",
    deterministic: bool = True,
) -> Dict[str, int]:
    """``{entity_name: community_id}`` vía Louvain (GDS) sobre el co-grafo de :Entity.

    Helper compartido por ``find_embedding_bridge_candidates`` (familia
    ``discovery_semantic``) y ``corpus_orientation`` (resumen barato de un corpus
    para que un agente lo escanee sin leer todo). Degrada a ``{}`` si GDS no está
    disponible -- igual que el resto de este módulo, Ungraph nunca exige GDS.

    ``deterministic=True`` (default) fuerza ``concurrency: 1``: sin esto, Louvain reparte comunidades de forma distinta
    entre corridas sobre el mismo grafo (el orden de "local moving" depende
    de la paralelización), lo que hacía indistinguible la varianza del
    algoritmo de una señal real. Nota: GDS Louvain **no** soporta
    ``randomSeed`` como config key (falla con
    ``Unexpected configuration key: randomSeed`` en esta versión) -- la única
    palanca de reproducibilidad real disponible es forzar un solo hilo.
    """
    try:
        with driver.session(database=database) as session:
            session.run("RETURN gds.version() AS v").single()
    except Exception as exc:  # noqa: BLE001
        logger.warning("GDS no disponible, sin deteccion de comunidades: %s", exc)
        return {}

    communities: Dict[str, int] = {}
    with driver.session(database=database) as session:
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
            louvain_config = "{concurrency: 1}" if deterministic else "{}"
            rows = session.run(
                f"""
                CALL gds.louvain.stream($name, {louvain_config})
                YIELD nodeId, communityId
                WITH gds.util.asNode(nodeId) AS n, communityId
                WHERE NOT n.type IN $excluded
                RETURN n.name AS name, communityId
                """,
                name=graph_name,
                excluded=list(exclude_entity_types),
            )
            for rec in rows:
                communities[rec["name"]] = rec["communityId"]
        finally:
            session.run("CALL gds.graph.drop($name)", name=graph_name)
    return communities


def detect_entity_communities_attributed(
    driver: Driver,
    *,
    database: str = "neo4j",
    exclude_entity_types: tuple = ("Person", "Location"),
    semantic_similarity_threshold: float = 0.8,
    max_entities_for_embedding: int = 300,
    graph_name: str = "ungraph-entity-communities-attributed",
    scratch_relationship_type: str = "SEMANTICALLY_SIMILAR_SCRATCH",
    deterministic: bool = True,
) -> Dict[str, int]:
    """``{entity_name: community_id}`` vía Louvain ponderado, estructura + semántica.

    Contraste con ``detect_entity_communities`` (puramente estructural: Louvain
    sobre coocurrencia, sin mirar significado), en la línea de ArchRAG: la detección solo-estructural favorece ubicuidad, no
    especificidad, porque trata todas las aristas igual sin importar qué
    tan relacionadas semánticamente estén las entidades.

    Mecanismo: añade aristas temporales ``SEMANTICALLY_SIMILAR_SCRATCH {weight}``
    entre pares de entidades cuyo embedding (centroide de ``Chunk.embeddings``
    de los chunks que las mencionan, mismo cálculo que
    ``find_embedding_bridge_candidates``) supera ``semantic_similarity_threshold``,
    proyecta un grafo GDS con TODAS las relaciones (estructurales con peso
    default 1.0 + las nuevas con su similitud real) y corre Louvain con
    ``relationshipWeightProperty``. Las aristas temporales se eliminan al
    final (``finally``) -- no contaminan el grafo entre llamadas.

    Acotado por costo: solo calcula embeddings para las
    ``max_entities_for_embedding`` entidades de mayor frecuencia global
    (evita O(n^2) sobre miles de entidades). Degrada a ``{}`` si GDS no está
    disponible, igual que ``detect_entity_communities``.
    """
    # Se interpola en MERGE/DELETE de aristas temporales: validar antes de tocar el driver.
    scratch_relationship_type = cypher_relationship_type(
        scratch_relationship_type, "scratch_relationship_type"
    )
    try:
        with driver.session(database=database) as session:
            session.run("RETURN gds.version() AS v").single()
    except Exception as exc:  # noqa: BLE001
        logger.warning("GDS no disponible, sin deteccion de comunidades atribuida: %s", exc)
        return {}

    with driver.session(database=database) as session:
        rows = session.run(
            """
            MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
            WHERE NOT e.type IN $excluded
            RETURN e.name AS name, count(DISTINCT c.source_document_uid) AS freq
            ORDER BY freq DESC
            LIMIT $max_n
            """,
            excluded=list(exclude_entity_types),
            max_n=max_entities_for_embedding,
        )
        candidate_names = [
            rec["name"] for rec in rows
            if not is_low_value_entity_name(rec["name"]) and not _looks_like_table_fragment(rec["name"])
        ]

    embeddings: Dict[str, List[float]] = {}
    with driver.session(database=database) as session:
        for name in candidate_names:
            emb_rows = session.run(
                """
                MATCH (c:Chunk)-[:MENTIONS]->(e:Entity {name: $name})
                WHERE c.embeddings IS NOT NULL
                RETURN c.embeddings AS emb LIMIT 5
                """,
                name=name,
            )
            vecs = [rec["emb"] for rec in emb_rows if rec["emb"]]
            if vecs:
                dim = len(vecs[0])
                embeddings[name] = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]

    names_list = list(embeddings.keys())
    semantic_pairs: List[tuple] = []
    for i in range(len(names_list)):
        for j in range(i + 1, len(names_list)):
            a, b = names_list[i], names_list[j]
            sim = _cosine_similarity(embeddings[a], embeddings[b])
            if sim >= semantic_similarity_threshold:
                semantic_pairs.append((a, b, sim))

    communities: Dict[str, int] = {}
    with driver.session(database=database) as session:
        try:
            for a, b, sim in semantic_pairs:
                session.run(
                    f"""
                    MATCH (x:Entity {{name: $a}}), (y:Entity {{name: $b}})
                    MERGE (x)-[r:{scratch_relationship_type}]-(y)
                    SET r.weight = $sim
                    """,
                    a=a, b=b, sim=sim,
                )

            exists = session.run(
                "CALL gds.graph.exists($name) YIELD exists", name=graph_name
            ).single()["exists"]
            if exists:
                session.run("CALL gds.graph.drop($name)", name=graph_name)
            session.run(
                """
                CALL gds.graph.project(
                    $name, 'Entity',
                    {ALL: {type: '*', orientation: 'UNDIRECTED', properties: {weight: {defaultValue: 1.0}}}}
                )
                """,
                name=graph_name,
            )
            try:
                louvain_config = (
                    "{relationshipWeightProperty: 'weight', concurrency: 1}"
                    if deterministic
                    else "{relationshipWeightProperty: 'weight'}"
                )
                rows = session.run(
                    f"""
                    CALL gds.louvain.stream($name, {louvain_config})
                    YIELD nodeId, communityId
                    WITH gds.util.asNode(nodeId) AS n, communityId
                    WHERE NOT n.type IN $excluded
                    RETURN n.name AS name, communityId
                    """,
                    name=graph_name,
                    excluded=list(exclude_entity_types),
                )
                for rec in rows:
                    communities[rec["name"]] = rec["communityId"]
            finally:
                session.run("CALL gds.graph.drop($name)", name=graph_name)
        finally:
            session.run(f"MATCH ()-[r:{scratch_relationship_type}]-() DELETE r")

    logger.info(
        "detect_entity_communities_attributed: %d aristas semánticas añadidas (umbral=%.2f), %d entidades asignadas",
        len(semantic_pairs), semantic_similarity_threshold, len(communities),
    )
    return communities


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def find_embedding_bridge_candidates(
    driver: Driver,
    *,
    database: str = "neo4j",
    similarity_threshold: float = 0.75,
    top_per_community: int = 5,
    exclude_entity_types: tuple = ("Person", "Location"),
    limit: int = 20,
    graph_name: str = "ungraph-entity-communities",
) -> List[Dict[str, Any]]:
    """Candidatos cross-comunidad por similitud de EMBEDDING, no de topología.

    Complementa a ``find_common_neighbor_candidates``/``find_topological_candidates``
    (ambas basadas en proximidad estructural -- vecinos compartidos) con el caso
    opuesto: dos entidades en comunidades Louvain DISTINTAS (sin camino existente
    entre ellas), cuyo embedding de texto (``Chunk.embeddings``, ya persistido por
    la ingesta) es semánticamente cercano. Es el caso "se parecen por significado
    pero el grafo no los conecta" -- ningún mecanismo de descubrimiento anterior
    mira la geometría del embedding, solo la estructura del grafo. Familia
    ``discovery_semantic`` (ver docs/concepts/sp-scope.md).

    Acotado por costo: solo compara las ``top_per_community`` entidades (por span
    multi-documento) de cada comunidad, no todas -- evita O(n^2) sobre miles de
    entidades.
    """
    communities = detect_entity_communities(
        driver, database=database, exclude_entity_types=exclude_entity_types, graph_name=graph_name
    )
    if not communities:
        return []

    with driver.session(database=database) as session:
        rows = session.run(
            """
            MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
            WHERE e.name IN $names
            RETURN e.name AS name, count(DISTINCT c.source_document_uid) AS span
            """,
            names=list(communities.keys()),
        )
        span = {rec["name"]: rec["span"] for rec in rows}

    by_community: Dict[int, List[str]] = {}
    for name, cid in communities.items():
        if is_low_value_entity_name(name) or _looks_like_table_fragment(name):
            continue
        by_community.setdefault(cid, []).append(name)
    representatives: List[str] = []
    for names in by_community.values():
        names_sorted = sorted(names, key=lambda n: span.get(n, 0), reverse=True)
        representatives.extend(names_sorted[:top_per_community])

    embeddings: Dict[str, List[float]] = {}
    with driver.session(database=database) as session:
        for name in representatives:
            rows = session.run(
                """
                MATCH (c:Chunk)-[:MENTIONS]->(e:Entity {name: $name})
                WHERE c.embeddings IS NOT NULL
                RETURN c.embeddings AS emb LIMIT 5
                """,
                name=name,
            )
            vecs = [rec["emb"] for rec in rows if rec["emb"]]
            if vecs:
                dim = len(vecs[0])
                embeddings[name] = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]

    candidates: List[Dict[str, Any]] = []
    names_list = list(embeddings.keys())
    with driver.session(database=database) as session:
        for i in range(len(names_list)):
            for j in range(i + 1, len(names_list)):
                a, b = names_list[i], names_list[j]
                if communities[a] == communities[b]:
                    continue
                sim = _cosine_similarity(embeddings[a], embeddings[b])
                if sim < similarity_threshold:
                    continue
                connected = session.run(
                    """
                    MATCH (x:Entity {name: $a})
                    OPTIONAL MATCH p = shortestPath((x)-[*..3]-(y:Entity {name: $b}))
                    RETURN p IS NOT NULL AS connected
                    """,
                    a=a,
                    b=b,
                ).single()["connected"]
                if connected:
                    continue
                candidates.append(
                    {
                        "source_name": a,
                        "target_name": b,
                        "similarity": round(sim, 4),
                        "source_community": communities[a],
                        "target_community": communities[b],
                    }
                )
    candidates.sort(key=lambda r: r["similarity"], reverse=True)
    return candidates[:limit]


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
    de entidad de bajo valor para este propósito (``Person``/``Location`` -- en papers
    científicos suelen ser autores citados, no conceptos). Degrada con gracia (betweenness=0 para todas) si GDS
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
