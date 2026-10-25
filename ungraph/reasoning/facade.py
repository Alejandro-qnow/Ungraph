"""
Fachadas de la fase Inference/Reasoning.

Funciones puras de conveniencia que arman el composition root, ejecutan un caso de
uso/servicio existente y devuelven un dict serializable. Lanzan excepciones en fallo
(el llamador —MCP/CLI— decide cómo reportarlas).
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from ungraph.core.configuration import get_settings

logger = logging.getLogger(__name__)


def _resolve_database(database: Optional[str]) -> str:
    if database:
        return database
    return get_settings().neo4j_database or "neo4j"


# ---------------------------------------------------------------- determinista
def graph_stats(database: Optional[str] = None) -> Dict[str, Any]:
    """Estadísticas estructurales del grafo (read-only): conteos por label y por
    tipo de relación. Base de graph-analytics para el razonamiento.
    """
    from ungraph.evaluation.graph_structural_stats import collect_structural_graph_stats
    from ungraph.utils.graph_operations import graph_session

    db = _resolve_database(database)
    driver = graph_session()
    try:
        stats = collect_structural_graph_stats(driver, database=db)
    finally:
        try:
            driver.close()
        except Exception:
            pass
    return stats.to_json_obj()


def validate_topology(
    database: Optional[str] = None,
    *,
    source_document_uid: Optional[str] = None,
    min_chunks: int = 1,
) -> Dict[str, Any]:
    """Valida invariantes estructurales (NEXT_CHUNK con alcance por documento, y
    opcionalmente la cadena de un documento). Regla semántica determinista.
    """
    from ungraph.utils.graph_operations import graph_session
    from ungraph.utils.graph_topology_validate import run_file_page_chunk_checks

    db = _resolve_database(database)
    driver = graph_session()
    try:
        report = run_file_page_chunk_checks(
            driver, db, source_document_uid=source_document_uid, min_chunks=min_chunks
        )
    finally:
        try:
            driver.close()
        except Exception:
            pass
    return {"ok": report.ok, "issues": list(report.issues)}


def curation_drift(database: Optional[str] = None) -> Dict[str, Any]:
    """Auto-evaluación read-only: conteos de ``curation_state`` + ratio de invalidez.

    Señal determinista para que un agente consumidor sepa si se está desviando: si
    ``inference_critique_enabled`` está activo (ver ``ungraph.core.configuration``),
    ``relation_invalid_ratio`` sube cuando el crítico rechaza una fracción creciente de
    las relaciones extraídas. Sin crítica wireada, los conteos quedan en "Extracted" y
    ``relation_invalid_ratio`` es ``None`` (nada que medir, no "todo bien").
    """
    from ungraph.evaluation.curation_stats import collect_curation_state_stats
    from ungraph.utils.graph_operations import graph_session

    db = _resolve_database(database)
    driver = graph_session()
    try:
        stats = collect_curation_state_stats(driver, database=db)
    finally:
        try:
            driver.close()
        except Exception:
            pass
    return stats.to_json_obj()


def evaluate_chunk_extraction(
    chunk_id: str,
    database: Optional[str] = None,
    *,
    inference_language: str = "en",
    relevancy_threshold: float = 0.5,
) -> Dict[str, Any]:
    """Auto-evaluación no-determinista: ¿las entidades extraídas de este chunk tienen
    apoyo real en su texto? Usa DeepEval ``ContextualRelevancyMetric`` (requiere
    ``pip install 'ungraph[eval]'`` y un juez LLM configurado, p. ej. ``OPENAI_API_KEY``).

    Re-extrae entidades con el ``InferenceService`` configurado (no persiste nada;
    es una medición, no un re-minado) y puntúa cada una contra el texto del chunk.

    Returns:
        Ver ``extraction_deepeval.try_score_extractions_contextual_relevancy``; si
        DeepEval no está instalado, ``available=False`` sin romper al llamador.
    """
    from ungraph.application.dependencies import create_inference_service
    from ungraph.evaluation.extraction_deepeval import (
        try_score_extractions_contextual_relevancy,
    )
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )

    db = _resolve_database(database)
    settings = get_settings()
    repo = Neo4jChunkRepository(database=db)
    try:
        chunk = repo.find_by_id(chunk_id)
        if chunk is None:
            raise ValueError(f"Chunk no encontrado: {chunk_id}")
        inference = create_inference_service(settings, language=inference_language)
        if inference is None:
            raise RuntimeError(
                "Inference service no disponible (ver UNGRAPH_INFERENCE_MODE)."
            )
        entities = inference.extract_entities(chunk)
        result = try_score_extractions_contextual_relevancy(
            chunk_text=chunk.page_content,
            entities=entities,
            relevancy_threshold=relevancy_threshold,
        )
    finally:
        if hasattr(repo, "close"):
            try:
                repo.close()
            except Exception:
                pass
    result["chunk_id"] = chunk_id
    result["entities_extracted"] = len(entities)
    return result


def _build_discovery_verifier(settings: Any):
    """Harness de crítica compartido por cualquier mecanismo de descubrimiento.

    Sin cooccurrence/ontología (no aplican a candidatos cross-chunk por
    construcción); domina el juicio de faithfulness del crítico LLM. Forzado
    independientemente de ``inference_critique_enabled`` (ese flag solo gobierna
    ``mine_knowledge``) -- descubrir siempre exige la vara más alta.
    """
    from ungraph.application.dependencies import _chat_openai_for_llm_inference
    from ungraph.reasoning.agentic import (
        SignalWeights,
        make_llm_fact_critic,
        make_structural_verifier,
    )

    critic = make_llm_fact_critic(_chat_openai_for_llm_inference(settings))
    return make_structural_verifier(
        ontology=None,
        llm_critic=critic,
        accept_threshold=0.5,
        weights=SignalWeights(
            cooccurrence=0.0, both_mentioned=0.2, predicate_ontology=0.0, llm_faithfulness=0.8
        ),
    )


def _critique_and_persist_pairs(
    pairs: List[Dict[str, Any]],
    *,
    database: str,
    verifier: Any,
    extraction_method: str,
    decision_log_prefix: str,
) -> Dict[str, Any]:
    """Critica y persiste una lista de candidatos ``{source_name, target_name, ...}``.

    Compartido por ``discover_knowledge`` (candidatos por regla estructural) y
    ``critique_candidate_links`` (candidatos propuestos por un agente externo) --
    **mismo harness, misma persistencia, mismo contrato de salida** para que ambos
    mecanismos sean comparables bajo la misma Y (ver docs/concepts/knowledge-discovery.md).
    """
    from uuid import uuid4

    from ungraph.domain.entities.relation import Relation
    from ungraph.evaluation.cognitive_eval import CandidateFact, EvidenceIndex
    from ungraph.evaluation.knowledge_discovery import mentions_text_for_entity
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )
    from ungraph.utils.graph_operations import graph_session

    driver = graph_session()
    try:
        relations: list = []
        for cand in pairs:
            src, tgt = cand["source_name"], cand["target_name"]
            a_text = mentions_text_for_entity(driver, database=database, entity_name=src)
            b_text = mentions_text_for_entity(driver, database=database, entity_name=tgt)
            evidence = EvidenceIndex.from_text(f"{a_text}\n{b_text}")
            candidate_fact = CandidateFact(subject=src, object=tgt, predicate_hint="DISCOVERED_LINK")
            outcome = verifier(candidate_fact, evidence)
            tag = cand.get("tag", "")
            relations.append(
                Relation(
                    id=f"discovery_{uuid4().hex[:8]}",
                    source_entity_id=f"entity_{src}",
                    target_entity_id=f"entity_{tgt}",
                    relation_type="DISCOVERED_LINK",
                    confidence=outcome.score,
                    provenance_ref=f"{extraction_method}:{tag}" if tag else extraction_method,
                    extraction_method=extraction_method,
                    decision_log_id=f"{decision_log_prefix}:{tag}" if tag else decision_log_prefix,
                    source_entity_name=src,
                    target_entity_name=tgt,
                    curation_state=outcome.decision,
                )
            )
        repo = Neo4jChunkRepository(database=database)
        try:
            if relations:
                repo.save_relations(relations)
        finally:
            if hasattr(repo, "close"):
                repo.close()
    finally:
        try:
            driver.close()
        except Exception:
            pass

    curated = sum(1 for r in relations if r.curation_state == "Curated")
    invalid = sum(1 for r in relations if r.curation_state == "Invalid")
    return {
        "available": True,
        "candidates_generated": len(pairs),
        "curated": curated,
        "invalid": invalid,
        "details": [
            {
                "source": r.source_entity_name,
                "target": r.target_entity_name,
                "curation_state": r.curation_state,
                "confidence": r.confidence,
            }
            for r in relations
        ],
    }


def discover_knowledge(
    database: Optional[str] = None,
    *,
    mechanism: str = "common_neighbors",
    min_common_neighbors: int = 2,
    similarity_cutoff: float = 0.1,
    embedding_similarity_threshold: float = 0.75,
    limit: int = 20,
) -> Dict[str, Any]:
    """Genera y critica hipótesis de descubrimiento (conocimiento NO visto).

    Ver ``docs/concepts/knowledge-discovery.md`` para la definición estricta.
    Tres fuentes de candidatos posibles (``mechanism``), **mismo gate** para las tres:

    - ``"common_neighbors"`` (default): pares de :Entity sin arista directa que
      comparten >= N vecinos comunes (regla artesanal, 100% Cypher) -- familia
      ``discovery_structural``.
    - ``"topological"``: mismo tipo de candidato, pero generado con
      ``gds.nodeSimilarity`` (Jaccard real sobre vecinos compartidos, server-side
      en Neo4j) -- familia ``discovery_topological``.
    - ``"semantic"``: pares en comunidades Louvain DISTINTAS (sin camino
      estructural entre ellas) cuyo embedding de texto es semánticamente cercano
      -- familia ``discovery_semantic``. Complementa a las dos anteriores (ambas
      basadas en proximidad estructural): este mecanismo encuentra el caso
      opuesto, "se parecen por significado pero el grafo no los conecta".

    Las tres requieren GDS; si no está, devuelven ``available=False`` con el
    motivo (no rompe, Ungraph no exige GDS).

    En todos los casos, cada candidato pasa por el harness propose->critique->verify
    (``ungraph.reasoning.agentic``) con un crítico LLM **obligatorio** (a
    diferencia de ``mine_knowledge``, aquí no hay señal de co-ocurrencia textual
    posible por construcción -- sin LLM no hay vara real que aplicar).

    Returns:
        ``{'available', 'candidates_generated', 'curated', 'invalid', 'reason'?}``.
        ``available=False`` si no hay ``openai_api_key``, o si GDS no está
        disponible en el servidor (mechanism != "common_neighbors").
    """
    from ungraph.evaluation.knowledge_discovery import (
        find_common_neighbor_candidates,
        find_embedding_bridge_candidates,
        find_topological_candidates,
    )
    from ungraph.utils.graph_operations import graph_session

    settings = get_settings()
    if not getattr(settings, "openai_api_key", None):
        return {
            "available": False,
            "reason": (
                "discover_knowledge requiere openai_api_key: sin crítico LLM no hay "
                "co-ocurrencia textual posible para estos candidatos (por "
                "construcción), así que no hay vara real que aplicar."
            ),
        }
    if mechanism not in ("common_neighbors", "topological", "semantic"):
        raise ValueError(f"mechanism inválido: {mechanism!r} (common_neighbors|topological|semantic)")

    db = _resolve_database(database)
    verifier = _build_discovery_verifier(settings)

    driver = graph_session()
    try:
        if mechanism == "topological":
            candidates = find_topological_candidates(
                driver, database=db, similarity_cutoff=similarity_cutoff, limit=limit
            )
            if not candidates:
                return {
                    "available": False,
                    "reason": "GDS no disponible en el servidor o sin candidatos topológicos por encima del cutoff.",
                }
            tag_key, extraction_method, decision_prefix = "similarity", "discovery_topological", "node_similarity"
        elif mechanism == "semantic":
            candidates = find_embedding_bridge_candidates(
                driver, database=db, similarity_threshold=embedding_similarity_threshold, limit=limit
            )
            if not candidates:
                return {
                    "available": False,
                    "reason": "GDS no disponible en el servidor o sin candidatos semánticos por encima del umbral.",
                }
            tag_key, extraction_method, decision_prefix = "similarity", "discovery_semantic", "embedding_bridge"
        else:
            candidates = find_common_neighbor_candidates(
                driver, database=db, min_common_neighbors=min_common_neighbors, limit=limit
            )
            tag_key, extraction_method, decision_prefix = "common_neighbors", "discovery_structural", "common_neighbors"
    finally:
        try:
            driver.close()
        except Exception:
            pass

    pairs = [
        {
            "source_name": c["source_name"],
            "target_name": c["target_name"],
            "tag": f"{tag_key}={c[tag_key]}",
        }
        for c in candidates
    ]
    result = _critique_and_persist_pairs(
        pairs,
        database=db,
        verifier=verifier,
        extraction_method=extraction_method,
        decision_log_prefix=decision_prefix,
    )
    result.pop("details", None)  # discover_knowledge no expone detalle (ver tool MCP para eso)
    return result


def critique_candidate_links(
    pairs: List[Dict[str, str]],
    database: Optional[str] = None,
) -> Dict[str, Any]:
    """Critica pares propuestos por un agente externo (familia ``discovery_agentic``).

    Mismo harness y la misma persistencia que ``discover_knowledge`` -- la
    diferencia es el **origen** del candidato: aquí lo propone un agente (p. ej.
    Claude vía MCP, explorando el grafo/documentos con su propio criterio) en vez
    de una regla estructural fija. Permite comparar, bajo la misma Y
    (``curation_drift`` filtrado por ``extraction_method``), si un mecanismo
    agéntico encuentra candidatos D3+ que el mecanismo estructural no alcanza
    (ver docs/concepts/knowledge-discovery.md).

    Args:
        pairs: ``[{"source": str, "target": str, "rationale"?: str}, ...]`` --
            ``rationale`` (opcional) es la justificación del agente, se guarda en
            ``decision_log_id`` para trazabilidad (truncada a 80 caracteres).

    Returns:
        ``{'available', 'candidates_generated', 'curated', 'invalid', 'details'}``.
    """
    settings = get_settings()
    if not getattr(settings, "openai_api_key", None):
        return {
            "available": False,
            "reason": "critique_candidate_links requiere openai_api_key (mismo motivo que discover_knowledge).",
        }

    db = _resolve_database(database)
    verifier = _build_discovery_verifier(settings)
    cand_pairs = [
        {
            "source_name": p["source"],
            "target_name": p["target"],
            "tag": (p.get("rationale") or "")[:80],
        }
        for p in pairs
    ]
    return _critique_and_persist_pairs(
        cand_pairs,
        database=db,
        verifier=verifier,
        extraction_method="discovery_agentic",
        decision_log_prefix="agentic_mcp",
    )


def corpus_orientation(
    database: Optional[str] = None,
    *,
    max_communities: int = 20,
    top_entities_per_community: int = 5,
    excerpt_chars: int = 280,
) -> Dict[str, Any]:
    """Mapa barato de un corpus ya ingerido, para orientar a un agente sin que lea todo.

    Determinista, sin LLM, sin costo de tokens: comunidades (Louvain vía GDS) +
    entidades representativas + UN extracto de texto real por comunidad. Es la
    pieza de "Plug And Infer" del lado de Ungraph -- cualquier LLM/agente que
    consuma esto via MCP decide qué leer/razonar a fondo (p. ej. con
    ``reason_over_graph``/``critique_candidate_links``), Ungraph solo reduce el
    costo de orientarse. Requiere GDS; si no está, ``available=False``.

    Returns:
        ``{'available', 'communities': [...]}`` -- cada comunidad con
        ``community_id``, ``size``, ``top_entities``, ``representative_excerpt``.
    """
    from ungraph.evaluation.corpus_orientation import build_corpus_orientation
    from ungraph.utils.graph_operations import graph_session

    db = _resolve_database(database)
    driver = graph_session()
    try:
        communities = build_corpus_orientation(
            driver,
            database=db,
            max_communities=max_communities,
            top_entities_per_community=top_entities_per_community,
            excerpt_chars=excerpt_chars,
        )
    finally:
        try:
            driver.close()
        except Exception:
            pass
    if not communities:
        return {"available": False, "reason": "GDS no disponible en el servidor o sin comunidades detectadas."}
    return {"available": True, "communities": communities}


def critique_prioritized_relations(
    database: Optional[str] = None,
    *,
    limit: int = 20,
    exclude_entity_types: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Critica las relaciones ``Extracted`` más prometedoras, no todas (costo controlado).

    `mine_knowledge(inference_critique_enabled=True)` critica a ciegas; sobre un
    grafo de cientos de relaciones, la mayoría es ruido (coautores que co-ocurren,
    citas bibliográficas) y el costo LLM crece linealmente sin discriminar. Esta
    función prioriza con señal determinista -- ``find_priority_relations_to_critique``
    (span multi-documento + betweenness GDS, excluye ``Person``/``Location``) -- y
    solo gasta crítica LLM en el top-K resultante.

    A diferencia de ``discover_knowledge``/``critique_candidate_links`` (que
    PERSISTEN una arista ``DISCOVERED_LINK`` nueva), esta función actualiza
    in-place el ``curation_state`` de relaciones YA existentes (mismo
    ``relation_id`` -- ``save_relations`` hace MERGE por esa clave), y usa como
    evidencia el chunk EXACTO de origen (``provenance_ref``), no una agregación
    amplia de menciones -- evidencia más precisa que la disponible para candidatos
    de descubrimiento.

    Returns:
        ``{'available', 'candidates_considered', 'curated', 'invalid', 'details'}``.
        ``available=False`` si no hay ``openai_api_key``.
    """
    from ungraph.domain.entities.relation import Relation
    from ungraph.evaluation.cognitive_eval import CandidateFact, EvidenceIndex
    from ungraph.evaluation.knowledge_discovery import find_priority_relations_to_critique
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )
    from ungraph.utils.graph_operations import graph_session

    settings = get_settings()
    if not getattr(settings, "openai_api_key", None):
        return {
            "available": False,
            "reason": "critique_prioritized_relations requiere openai_api_key (crítico LLM obligatorio).",
        }

    db = _resolve_database(database)
    verifier = _build_discovery_verifier(settings)
    excluded_types = tuple(exclude_entity_types) if exclude_entity_types else ("Person", "Location")

    driver = graph_session()
    try:
        candidates = find_priority_relations_to_critique(
            driver, database=db, limit=limit, exclude_entity_types=excluded_types
        )
        repo = Neo4jChunkRepository(database=db)
        try:
            relations: list = []
            for cand in candidates:
                chunk = repo.find_by_id(cand["provenance_ref"])
                chunk_text = chunk.page_content if chunk is not None else ""
                evidence = EvidenceIndex.from_text(chunk_text)
                candidate_fact = CandidateFact(
                    subject=cand["source_name"],
                    object=cand["target_name"],
                    predicate_hint=cand["relation_type"],
                )
                outcome = verifier(candidate_fact, evidence)
                relations.append(
                    Relation(
                        id=cand["relation_id"],
                        source_entity_id=f"entity_{cand['source_name']}",
                        target_entity_id=f"entity_{cand['target_name']}",
                        relation_type=cand["relation_type"],
                        confidence=outcome.score,
                        provenance_ref=cand["provenance_ref"],
                        extraction_method=cand.get("extraction_method") or "unknown",
                        decision_log_id="priority_critique",
                        source_entity_name=cand["source_name"],
                        target_entity_name=cand["target_name"],
                        curation_state=outcome.decision,
                    )
                )
            if relations:
                repo.save_relations(relations)
        finally:
            if hasattr(repo, "close"):
                repo.close()
    finally:
        try:
            driver.close()
        except Exception:
            pass

    curated = sum(1 for r in relations if r.curation_state == "Curated")
    invalid = sum(1 for r in relations if r.curation_state == "Invalid")
    return {
        "available": True,
        "candidates_considered": len(candidates),
        "curated": curated,
        "invalid": invalid,
        "details": [
            {
                "relation_id": r.id,
                "source": r.source_entity_name,
                "target": r.target_entity_name,
                "relation_type": r.relation_type,
                "curation_state": r.curation_state,
                "confidence": r.confidence,
            }
            for r in relations
        ],
    }


def reason_over_graph(
    source_entity: str,
    target_entity: str,
    database: Optional[str] = None,
    *,
    max_hops: int = 3,
    only_curated: bool = False,
) -> Dict[str, Any]:
    """Camino explicable entre dos entidades sobre hechos ya verificados (lectura).

    No crea ni persiste nada. Si no hay camino en ``max_hops``, devuelve
    ``{'found': False}`` -- eso no implica que no exista relación, solo que no hay
    evidencia conectada dentro del radio pedido.
    """
    from ungraph.evaluation.graph_reasoning import shortest_path_between_entities
    from ungraph.utils.graph_operations import graph_session

    db = _resolve_database(database)
    driver = graph_session()
    try:
        result = shortest_path_between_entities(
            driver,
            database=db,
            source_name=source_entity,
            target_name=target_entity,
            max_hops=max_hops,
            only_curated=only_curated,
        )
    finally:
        try:
            driver.close()
        except Exception:
            pass
    if result is None:
        return {"found": False, "source_entity": source_entity, "target_entity": target_entity}
    return {"found": True, **result}


def consolidate_entities(
    database: Optional[str] = None,
    *,
    resolve_punctuation: bool = True,
) -> Dict[str, Any]:
    """Fusiona nodos :Entity duplicados (case-insensitive y, opcionalmente, sin
    puntuación). Consolidación determinista del subgrafo de entidades (I19).

    Returns:
        {'merged_case_insensitive': int, 'merged_punctuation': int}
    """
    from ungraph.application.dependencies import (
        create_entity_graph_maintenance_service,
    )

    db = _resolve_database(database)
    service = create_entity_graph_maintenance_service(database=db)
    merged_ci = service.consolidate_entities_case_insensitive()
    merged_punct = 0
    if resolve_punctuation:
        merged_punct = service.resolve_entities_strip_punctuation()
    result = {
        "merged_case_insensitive": int(merged_ci),
        "merged_punctuation": int(merged_punct),
    }
    if hasattr(service, "close"):
        try:
            service.close()  # type: ignore[misc]
        except Exception:
            pass
    return result


# ------------------------------------------------------------- no-determinista
def mine_knowledge(
    database: Optional[str] = None,
    *,
    inference_language: str = "en",
    use_tqdm: bool = False,
) -> Dict[str, Any]:
    """Re-ejecuta inferencia (facts/relations) sobre chunks aún sin :Fact derivados.

    Requiere un InferenceService disponible (spaCy con ``ungraph[infer]`` o LLM con
    ``OPENAI_API_KEY`` / ``UNGRAPH_INFERENCE_MODE=llm``); si no, lanza RuntimeError.

    Returns:
        Conteos del minado (chunks pendientes/inferidos, facts/relaciones, errores).
    """
    from ungraph.application.dependencies import create_knowledge_mining_use_case

    db = _resolve_database(database)
    settings = get_settings()
    use_case = create_knowledge_mining_use_case(
        settings=settings, database=db, inference_language=inference_language
    )
    try:
        result = use_case.execute(use_tqdm=use_tqdm)
    finally:
        use_case.close()
    return asdict(result)


def infer_over_document(
    document_path: str,
    database: Optional[str] = None,
    *,
    inference_language: str = "en",
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
) -> Dict[str, Any]:
    """Ingesta un documento ejecutando la fase Infer del patrón ETI.

    El motor de inferencia lo determina la configuración (``inference_mode``:
    ner/llm). Devuelve conteo de chunks e indica el modo usado; para ver los facts
    resultantes, usa ``graph_stats`` o ``mine_knowledge``.
    """
    from ungraph.application.dependencies import create_ingest_document_use_case

    path = Path(document_path)
    if not path.is_file():
        raise FileNotFoundError(f"Documento no encontrado: {document_path}")

    db = _resolve_database(database)
    settings = get_settings()
    use_case = create_ingest_document_use_case(
        settings=settings, database=db, inference_language=inference_language
    )
    chunks = use_case.execute(
        path, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    has_inference = use_case.inference_service is not None
    return {
        "document_path": document_path,
        "chunks_created": len(chunks),
        "inference_mode": settings.inference_mode,
        "inference_active": has_inference,
    }


def ingest_tabular(
    file_path: str,
    database: Optional[str] = None,
    *,
    apply: bool = False,
    mapping: Optional[list] = None,
    use_llm: bool = True,
    batch_size: int = 1000,
) -> Dict[str, Any]:
    """Ingesta guiada por esquema (SGI) de una fuente tabular (CSV/XLSX).

    Corre en paralelo al ETI de texto: la estructura de una tabla ya es explícita,
    así que en vez de chunkear+extraer con NLP se infiere el mapeo columna→rol y se
    materializan las filas como nodos/relaciones. Flujo de dos pasos:

    - ``apply=False`` (default, dry-run): infiere y devuelve la propuesta de esquema
      SIN escribir en el grafo. El llamador la revisa/edita y vuelve a llamar.
    - ``apply=True``: persiste al grafo. Si se pasa ``mapping`` (propuestas
      confirmadas/editadas, como lista de dicts al estilo ``TabularSchemaProposal``),
      se usan en lugar de re-inferir.

    La desambiguación LLM se activa con ``use_llm`` solo si hay ``OPENAI_API_KEY``;
    de lo contrario, inferencia heurística pura (determinista).

    Returns:
        ``{'file_path', 'persisted': bool, 'proposals': [dict...], 'stats': [dict...]}``.
        En dry-run ``persisted`` es False y ``stats`` está vacío.
    """
    from ungraph.application.dependencies import create_ingest_tabular_use_case
    from ungraph.domain.value_objects.tabular_schema import TabularSchemaProposal

    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Archivo tabular no encontrado: {file_path}")

    db = _resolve_database(database)
    settings = get_settings()
    use_case = create_ingest_tabular_use_case(
        settings=settings, database=db, use_llm_disambiguation=use_llm
    )

    confirmed: Optional[list] = None
    if mapping:
        confirmed = [TabularSchemaProposal.from_dict(m) for m in mapping]

    try:
        result = use_case.execute(
            path, dry_run=not apply, mappings=confirmed, batch_size=batch_size
        )
    finally:
        repo = getattr(use_case, "tabular_repository", None)
        if repo is not None and hasattr(repo, "close"):
            try:
                repo.close()
            except Exception:
                pass

    return {
        "file_path": file_path,
        "persisted": result.persisted,
        "proposals": [p.to_dict() for p in result.proposals],
        "stats": list(result.stats),
    }
