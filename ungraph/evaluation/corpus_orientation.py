"""
Orientación barata de un corpus ya ingerido (sin LLM, sin re-leer el corpus crudo).

Motivo: la señal mecanizable mas simple (lista de entidades por span) resulto
ser mayormente ruido en la practica (nombres de autores, "Model"/"Data"/
"Training"). Un agente que
necesita orientarse en un corpus grande (decenas de documentos) sin leerlo
completo necesita una senal con CONTENIDO real, no solo nombres de entidad:
un mapa de comunidades (Louvain, ver `detect_entity_communities`) con un
extracto de texto representativo por comunidad. Esto no reemplaza el
razonamiento del agente -- solo reduce el costo de orientarse antes de pedirle
que lea/razone sobre algo puntual (via `mentions_text_for_entity` o el
documento completo).

Rankear ``top_entities`` por *span multi-documento descendente* (como hacía
la versión anterior) premia la UBICUIDAD, no la especificidad: un término
genérico gana a uno específico porque aparece en más documentos, no porque
represente mejor el contenido de su comunidad. ``_specificity_score`` invierte
ese criterio (estilo TF-IDF: frecuencia de mención ponderada por rareza
global) para que entidades concentradas en pocos documentos, pero repetidas
dentro de ellos, ganen sobre términos genéricos difundidos por todo el corpus.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Dict, List

from neo4j import Driver

from ungraph.domain.value_objects.entity_quality import is_low_value_entity_name
from ungraph.evaluation.knowledge_discovery import (
    _looks_like_table_fragment,
    detect_entity_communities,
    detect_entity_communities_attributed,
)

logger = logging.getLogger(__name__)


def _specificity_score(mentions: int, span: int) -> float:
    """Frecuencia de mención ponderada por rareza global (estilo TF-IDF).

    ``span`` (documentos distintos que mencionan la entidad) mide difusión;
    bajo span = rara en el corpus = más probable que sea un concepto
    específico de un paper/sección, no un término genérico del dominio.
    ``mentions`` (menciones totales) evita premiar entidades que aparecen
    una sola vez por accidente -- deben repetirse dentro de su conjunto
    acotado de documentos para contar como representativas.
    """
    if span <= 0:
        return 0.0
    return mentions / (span ** 2)


def build_corpus_orientation(
    driver: Driver,
    *,
    database: str = "neo4j",
    max_communities: int = 20,
    top_entities_per_community: int = 5,
    excerpt_chars: int = 280,
    exclude_entity_types: tuple = ("Person", "Location"),
    community_detection: str = "structural",
    semantic_similarity_threshold: float = 0.8,
) -> List[Dict[str, Any]]:
    """Mapa de comunidades con entidades representativas + un extracto de texto real.

    Devuelve, por comunidad (ordenadas por tamaño), las entidades más
    ESPECÍFICAS (ver ``_specificity_score`` -- rareza global, no ubicuidad) y
    UN extracto de texto (``page_content`` del chunk que menciona a la
    entidad mas representativa) -- suficiente para que un agente decida si
    esa comunidad le interesa, sin leer el corpus completo.

    Args:
        community_detection: ``"structural"`` (default, Louvain sobre
            coocurrencia, ``detect_entity_communities``) o ``"attributed"``
            (Louvain ponderado por similitud semántica de embedding además de
            estructura, ``detect_entity_communities_attributed``, en la
            línea de ArchRAG). Contraste A/B, no reemplazo
            silencioso -- el caller decide cuál usar.
    """
    if community_detection == "attributed":
        communities = detect_entity_communities_attributed(
            driver,
            database=database,
            exclude_entity_types=exclude_entity_types,
            semantic_similarity_threshold=semantic_similarity_threshold,
        )
    elif community_detection == "structural":
        communities = detect_entity_communities(
            driver, database=database, exclude_entity_types=exclude_entity_types
        )
    else:
        raise ValueError(f"community_detection inválido: {community_detection!r} (structural|attributed)")
    if not communities:
        return []

    with driver.session(database=database) as session:
        rows = session.run(
            """
            MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
            WHERE e.name IN $names
            RETURN e.name AS name,
                   count(DISTINCT c.source_document_uid) AS span,
                   count(c) AS mentions
            """,
            names=list(communities.keys()),
        )
        stats = {rec["name"]: (rec["mentions"], rec["span"]) for rec in rows}

    by_community: Dict[int, List[str]] = defaultdict(list)
    for name, cid in communities.items():
        if is_low_value_entity_name(name) or _looks_like_table_fragment(name):
            continue
        by_community[cid].append(name)

    summaries: List[Dict[str, Any]] = []
    with driver.session(database=database) as session:
        for cid, names in by_community.items():
            top_names = sorted(
                names,
                key=lambda n: _specificity_score(*stats.get(n, (0, 0))),
                reverse=True,
            )[:top_entities_per_community]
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
