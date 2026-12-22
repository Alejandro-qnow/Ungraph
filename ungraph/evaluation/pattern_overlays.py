"""Overlays de Capa 0/1 reusables (comunidades, metadatos de dominio y
secciones procedurales) aplicados sobre un grafo ya ingerido.

Invocables desde CLI o desde ``run_architecture_online`` (factor
``overlay_level``).
Cada función es idempotente (``MERGE``) y opera sobre un grafo YA ingerido
-- ninguna reingresa PDFs ni reprocesa Docling.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Sequence

#: Orden acumulativo del factor ``overlay_level`` del Diseño D.
OVERLAY_LEVELS = ["entity_only", "+community", "+domain_temporal", "+procedural"]


def apply_community_overlay(database: str) -> Dict[str, Any]:
    """GRAPHRAG_ENTITY_COMMUNITY: Louvain (GDS, gratis) + resumen por LLM.

    Requiere ``ungraph[gds]`` + Neo4j GDS plugin + LLM configurado
    (``OPENAI_API_KEY``). Ver ``GDSService.detect_communities`` /
    ``generate_community_summaries`` (bug de columnas YIELD corregido en
    esta misma sesión para GDS 2.24).
    """
    from ungraph.application.dependencies import _chat_openai_for_llm_inference
    from ungraph.core.configuration import get_settings
    from ungraph.infrastructure.services.gds_service import GDSService
    from ungraph.utils.graph_operations import graph_session

    graph_name = f"{database}-chunk-graph"

    # La proyección GDS es un snapshot estático -- si el grafo subyacente se
    # wipeó/reingirió (p. ej. entre celdas de un DoE), una proyección vieja
    # con ese mismo nombre sigue "existiendo" para GDS pero apunta a datos
    # que ya no están. Se tira antes de proyectar de nuevo para no detectar
    # comunidades sobre un grafo obsoleto.
    driver = graph_session()
    try:
        with driver.session(database=database) as session:
            session.run("CALL gds.graph.drop($name, false)", name=graph_name)
    finally:
        driver.close()

    svc = GDSService(database=database)
    detect_stats = svc.detect_communities(graph_name=graph_name, algorithm="louvain")
    llm = _chat_openai_for_llm_inference(get_settings())
    summary_stats = svc.generate_community_summaries(llm=llm)
    return {"detect": detect_stats, "summaries": summary_stats}


def apply_domain_temporal_overlay(domain_dir: Path, database: str) -> Dict[str, Any]:
    """DOMAIN_GRAPH + TEMPORAL_MEMORY_GRAPH desde ``manifest.yaml`` (sin LLM)."""
    import yaml

    from ungraph.utils.graph_operations import graph_session

    manifest_path = Path(domain_dir) / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    papers = manifest.get("papers") or []
    if not papers:
        return {"matched": 0, "total": 0, "chains_created": 0, "subtopics": 0}

    driver = graph_session()
    matched = 0
    by_subtopic: Dict[str, List[tuple]] = defaultdict(list)
    try:
        with driver.session(database=database) as session:
            for paper in papers:
                paper_id = paper["id"]
                subtopic = paper["subtopic"]
                date = paper.get("date")
                result = session.run(
                    """
                    MATCH (f:File)
                    WHERE f.filename STARTS WITH $prefix
                    MERGE (s:Subtopic {name: $subtopic})
                    MERGE (f)-[:BELONGS_TO_SUBTOPIC]->(s)
                    SET f.published_date = $date
                    RETURN f.filename AS filename
                    """,
                    prefix=f"{paper_id}_",
                    subtopic=subtopic,
                    date=date,
                ).data()
                for row in result:
                    matched += 1
                    by_subtopic[subtopic].append((date or "", row["filename"]))

            chains_created = 0
            for subtopic, entries in by_subtopic.items():
                entries.sort(key=lambda e: e[0])
                for (_d1, f1), (_d2, f2) in zip(entries, entries[1:]):
                    session.run(
                        """
                        MATCH (a:File {filename: $f1}), (b:File {filename: $f2})
                        MERGE (a)-[:PUBLISHED_BEFORE]->(b)
                        """,
                        f1=f1, f2=f2,
                    )
                    chains_created += 1
    finally:
        driver.close()

    return {
        "matched": matched,
        "total": len(papers),
        "chains_created": chains_created,
        "subtopics": len(by_subtopic),
    }


def _find_offset(full_text: str, page_content: str) -> int:
    snippet = page_content[:60].strip()
    if not snippet:
        return -1
    offset = full_text.find(snippet)
    if offset != -1:
        return offset
    norm_text = " ".join(full_text.split())
    norm_snippet = " ".join(snippet.split())
    norm_offset = norm_text.find(norm_snippet)
    if norm_offset == -1:
        return -1
    ratio = norm_offset / max(len(norm_text), 1)
    return int(ratio * len(full_text))


def apply_procedural_overlay(corpus_paths: Sequence[Path], database: str) -> Dict[str, Any]:
    """PROCEDURAL_MEMORY_GRAPH: secciones IEEE detectadas en markdown ya extraído.

    Cobertura parcial por diseño -- ver ``SectionDetectionService``.
    """
    from ungraph.infrastructure.services.section_detection_service import (
        SectionDetectionService,
    )
    from ungraph.utils.graph_operations import graph_session

    svc = SectionDetectionService()
    papers_with_sections = 0
    chunks_assigned = 0
    chunks_total = 0

    driver = graph_session()
    try:
        with driver.session(database=database) as session:
            for path in corpus_paths:
                path = Path(path)
                text = path.read_text(encoding="utf-8", errors="ignore")
                sections = svc.detect_sections(text)
                if sections:
                    papers_with_sections += 1

                rows = session.run(
                    """
                    MATCH (c:Chunk {filename: $filename})
                    RETURN c.chunk_id AS chunk_id, c.page_content AS page_content
                    ORDER BY c.chunk_id_consecutive
                    """,
                    filename=path.name,
                ).data()
                chunks_total += len(rows)
                if not sections or not rows:
                    continue

                for row in rows:
                    offset = _find_offset(text, row["page_content"] or "")
                    if offset == -1:
                        continue
                    section = svc.section_for_offset(sections, offset)
                    if section is None:
                        continue
                    session.run(
                        """
                        MATCH (c:Chunk {chunk_id: $chunk_id})
                        MERGE (s:Section {title: $title, filename: $filename})
                        SET s.order = $order
                        MERGE (c)-[:PART_OF_SECTION]->(s)
                        """,
                        chunk_id=row["chunk_id"],
                        title=section.title,
                        filename=path.name,
                        order=section.order,
                    )
                    chunks_assigned += 1
    finally:
        driver.close()

    return {
        "papers_with_sections": papers_with_sections,
        "total_papers": len(corpus_paths),
        "chunks_assigned": chunks_assigned,
        "chunks_total": chunks_total,
    }


def apply_overlay_level(
    overlay_level: str,
    *,
    domain_dir: Path,
    corpus_paths: Sequence[Path],
    database: str,
) -> Dict[str, Any]:
    """Aplica, de forma acumulativa, los overlays hasta ``overlay_level``
    (``OVERLAY_LEVELS``). ``entity_only`` es no-op (estado post-ingesta ya
    incluye Entity/MENTIONS si ``inference`` != none)."""
    if overlay_level not in OVERLAY_LEVELS:
        raise ValueError(f"overlay_level desconocido: {overlay_level!r}. Válidos: {OVERLAY_LEVELS}")

    rank = OVERLAY_LEVELS.index(overlay_level)
    applied: Dict[str, Any] = {"overlay_level": overlay_level}
    if rank >= OVERLAY_LEVELS.index("+community"):
        applied["community"] = apply_community_overlay(database)
    if rank >= OVERLAY_LEVELS.index("+domain_temporal"):
        applied["domain_temporal"] = apply_domain_temporal_overlay(domain_dir, database)
    if rank >= OVERLAY_LEVELS.index("+procedural"):
        applied["procedural"] = apply_procedural_overlay(corpus_paths, database)
    return applied
