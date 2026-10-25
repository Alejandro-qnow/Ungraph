"""
Razonamiento multi-hop sobre el grafo ya construido (lectura, no crea nada).

Ver ``docs/concepts/knowledge-discovery.md``: razonar != descubrir. Esto responde
"¿cómo se conectan A y C?" devolviendo el camino real (entidades + tipos de relación)
entre hechos YA verificados, como evidencia explicable -- nunca asume ni persiste una
arista directa aunque exista un camino corto.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from neo4j import Driver


def shortest_path_between_entities(
    driver: Driver,
    *,
    database: str = "neo4j",
    source_name: str,
    target_name: str,
    max_hops: int = 3,
    only_curated: bool = False,
) -> Optional[Dict[str, Any]]:
    """Camino más corto (no dirigido) entre dos :Entity, con sus relaciones.

    Args:
        only_curated: si True, solo considera relaciones con
            ``curation_state = 'Curated'`` (evidencia ya verificada por el harness).
            Si False (default), incluye también ``Extracted`` (sin criticar) --
            útil cuando ``inference_critique_enabled`` está apagado.

    Returns:
        ``None`` si no hay camino en <= max_hops, o
        ``{'path_length', 'nodes': [...], 'relationships': [...]}``.
    """
    curation_filter = (
        "WHERE ALL(r IN relationships(p) WHERE r.curation_state = 'Curated')"
        if only_curated
        else ""
    )
    query = f"""
    MATCH p = shortestPath(
        (a:Entity {{name: $source_name}})-[*..{int(max_hops)}]-(b:Entity {{name: $target_name}})
    )
    {curation_filter}
    RETURN
        length(p) AS path_length,
        [n IN nodes(p) | n.name] AS node_names,
        [r IN relationships(p) | {{type: type(r), relation_type: r.relation_type, curation_state: r.curation_state}}] AS rels
    """
    with driver.session(database=database) as session:
        rec = session.run(
            query, source_name=source_name, target_name=target_name
        ).single()
    if rec is None:
        return None
    return {
        "path_length": int(rec["path_length"]),
        "nodes": list(rec["node_names"]),
        "relationships": list(rec["rels"]),
    }
