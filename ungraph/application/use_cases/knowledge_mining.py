"""Re-ejecutar inferencia (facts) sobre chunks que aún no tienen :Fact derivados."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from ungraph.domain.repositories.chunk_repository import ChunkRepository
from ungraph.domain.services.index_service import IndexService
from ungraph.domain.services.inference_service import InferenceService
from ungraph.evaluation.cognitive_eval import CandidateFact, EvidenceIndex, Verifier
from ungraph.domain.value_objects.relation_types import STRUCTURAL_RELATION_TYPES

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KnowledgeMiningResult:
    chunks_pending: int
    chunks_inferred: int
    facts_persisted: int
    relations_persisted: int
    errors: int
    relations_curated: int = 0
    relations_invalid: int = 0


class KnowledgeMiningUseCase:
    """
    Minado de conocimiento sobre el grafo: chunks sin ``(:Fact)-[:DERIVED_FROM]->(:Chunk)``.
    """

    def __init__(
        self,
        chunk_repository: ChunkRepository,
        inference_service: InferenceService,
        *,
        index_service: Optional[IndexService] = None,
        verifier: Optional[Verifier] = None,
        evidence_window_sentences: int = 2,
    ) -> None:
        """
        Args:
            verifier: harness propose->critique->verify (``ungraph.reasoning.agentic``),
                opcional. Si se provee, cada ``Relation`` extraida se somete a critique
                contra la evidencia del propio chunk y su ``curation_state`` queda en
                Curated/Invalid antes de persistir. Sin verifier, el comportamiento es
                el de siempre (``curation_state`` = "Extracted").
        """
        self._repo = chunk_repository
        self._inference = inference_service
        self._index = index_service
        self._verifier = verifier
        self._evidence_window_sentences = evidence_window_sentences

    def execute(self, *, use_tqdm: bool = True, force: bool = False) -> KnowledgeMiningResult:
        """
        Mina facts/relaciones sobre chunks.

        Args:
            force: si es ``True``, re-mina TODOS los chunks (no solo los que carecen
                de facts derivados) borrando antes las derivaciones ``Extracted``
                previas. Permite actualizar una extracción NER previa con LLM sin que
                los chunks queden "congelados". Respeta lo ``Curated``/``Invalid``.
        """
        if force and hasattr(self._repo, "list_all_chunk_ids"):
            ids = self._repo.list_all_chunk_ids()
        else:
            ids = self._repo.list_chunk_ids_without_derived_facts()
        facts_total = 0
        relations_total = 0
        relations_curated = 0
        relations_invalid = 0
        errors = 0
        inferred = 0
        iterator: Any = ids
        if use_tqdm:
            try:
                from tqdm.auto import tqdm

                iterator = tqdm(ids, desc="kmining(force)" if force else "kmining", unit="chunk")
            except ImportError:
                pass
        for cid in iterator:
            chunk = self._repo.find_by_id(cid)
            if not chunk or not (chunk.page_content or "").strip():
                continue
            try:
                if force and hasattr(self._repo, "delete_derived_facts_for_chunk"):
                    self._repo.delete_derived_facts_for_chunk(cid)
                entities = self._inference.extract_entities(chunk)
                rels = self._inference.extract_relations(chunk, entities)
                facts = self._inference.infer_facts(chunk, entities=entities)
                if rels and self._verifier is not None:
                    curated, invalid = self._critique_relations(rels, chunk.page_content)
                    relations_curated += curated
                    relations_invalid += invalid
                if facts:
                    self._repo.save_facts(facts)
                    facts_total += len(facts)
                if rels:
                    self._repo.save_relations(rels)
                    relations_total += len(rels)
                inferred += 1
            except Exception as e:
                logger.warning("Knowledge mining failed for chunk %s: %s", cid, e)
                errors += 1
        if self._index is not None:
            self._index.setup_all_indexes()
        return KnowledgeMiningResult(
            chunks_pending=len(ids),
            chunks_inferred=inferred,
            facts_persisted=facts_total,
            relations_persisted=relations_total,
            errors=errors,
            relations_curated=relations_curated,
            relations_invalid=relations_invalid,
        )

    def _critique_relations(self, rels: list, chunk_text: str) -> tuple[int, int]:
        """Somete cada ``Relation`` **semántica** al harness propose->critique->verify.

        Setea ``rel.curation_state`` in-place (Curated/Invalid) antes de persistir;
        ``save_relations`` ya respeta ese estado y no lo degrada. La evidencia es el
        propio texto del chunk de origen de las relaciones.

        Relaciones con ``relation_type`` en ``STRUCTURAL_RELATION_TYPES`` (p. ej.
        ``CO_OCCURS_WITH``, emitida por ``ner``/``pattern``) se saltan: no son una
        afirmación verificable, solo proximidad textual -- criticarlas con un juicio
        de faithfulness es un error de categoría (confirmado empíricamente: 100% de
        rechazo en una corrida real contra ``kg_survey.md``). Quedan en "Extracted".
        """
        semantic_rels = [r for r in rels if r.relation_type not in STRUCTURAL_RELATION_TYPES]
        if not semantic_rels:
            return 0, 0
        evidence = EvidenceIndex.from_text(
            chunk_text, window_sentences=self._evidence_window_sentences
        )
        curated = 0
        invalid = 0
        for rel in semantic_rels:
            candidate = CandidateFact(
                subject=rel.source_entity_name or "",
                object=rel.target_entity_name or "",
                predicate_hint=rel.relation_type,
            )
            outcome = self._verifier(candidate, evidence)
            rel.curation_state = outcome.decision
            if outcome.accepted:
                curated += 1
            else:
                invalid += 1
        return curated, invalid

    def close(self) -> None:
        if hasattr(self._repo, "close"):
            self._repo.close()  # type: ignore[misc]
        if self._index is not None and hasattr(self._index, "close"):
            self._index.close()  # type: ignore[misc]
