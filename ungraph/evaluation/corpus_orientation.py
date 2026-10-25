"""
Orientación barata de un corpus ya ingerido (sin LLM, sin re-leer el corpus crudo).

Motivo: la señal mecanizable mas simple (lista de entidades por span) resulto
ser mayormente ruido en la practica (nombres de autores, "Model"/"Data"/
"Training") -- confirmado empiricamente sobre `corpus_b`. Un agente que
necesita orientarse en un corpus grande (decenas de documentos) sin leerlo
completo necesita una senal con CONTENIDO real, no solo nombres de entidad:
un mapa de comunidades (Louvain, ver `detect_entity_communities`) con un
extracto de texto representativo por comunidad. Esto no reemplaza el
razonamiento del agente -- solo reduce el costo de orientarse antes de pedirle
que lea/razone sobre algo puntual (via `mentions_text_for_entity` o el
documento completo).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Dict, List

from neo4j import Driver

from ungraph.domain.value_objects.entity_quality import is_low_value_entity_name
from ungraph.evaluation.knowledge_discovery import _looks_like_table_fragment, detect_entity_communities

logger = logging.getLogger(__name__)


def build_corpus_orientation(
    driver: Driver,
    *,
    database: str = "neo4j",
    max_communities: int = 20,
    top_entities_per_community: int = 5,
    excerpt_chars: int = 280,
    exclude_entity_types: tuple = ("Person", "Location"),
) -> List[Dict[str, Any]]:
    """Mapa de comunidades con entidades representativas + un extracto de texto real.

    Devuelve, por comunidad (ordenadas por tamaño), las entidades con mayor span
    multi-documento y UN extracto de texto (``page_content`` del chunk que
    menciona a la entidad mas representativa) -- suficiente para que un agente
    decida si esa comunidad le interesa, sin leer el corpus completo.
    """
    communities = detect_entity_communities(
        driver, database=database, exclude_entity_types=exclude_entity_types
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

    by_community: Dict[int, List[str]] = defaultdict(list)
    for name, cid in communities.items():
        if is_low_value_entity_name(name) or _looks_like_table_fragment(name):
            continue
        by_community[cid].append(name)

    summaries: List[Dict[str, Any]] = []
    with driver.session(database=database) as session:
        for cid, names in by_community.items():
            top_names = sorted(names, key=lambda n: span.get(n, 0), reverse=True)[
                :top_entities_per_community
            ]
            if not top_names:
                continue
            rec = session.run(
                """
                MATCH (c:Chunk)-[:MENTIONS]->(e:Entity {name: $name})
                RETURN c.page_content AS text, c.filename AS filename
                LIMIT 1
                """,
                name=top_names[0],
            ).single()
            text = rec["text"] if rec else None
            excerpt = (text[:excerpt_chars] + "...") if text else ""
            summaries.append(
                {
                    "community_id": cid,
                    "size": len(names),
                    "top_entities": top_names,
                    "representative_excerpt": excerpt,
                    "representative_source": rec["filename"] if rec else None,
                }
            )
    summaries.sort(key=lambda s: s["size"], reverse=True)
    return summaries[:max_communities]
