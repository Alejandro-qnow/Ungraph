"""
Caso de uso: aplicar al grafo las relaciones que llegan después de la ingesta.

Con ``inference_mode="hybrid"`` y una cola configurada, la ingesta guarda chunks y
entidades y deja una tarea por chunk; quien resuelve las tareas (un agente, una persona o
un proceso por lotes) responde fuera del proceso. Este caso de uso toma las respuestas que
aún no se aplicaron, las verifica con las mismas reglas que la ruta síncrona (esquema,
evidencia literal, inversas, cadenas) y las persiste. Una tarea se marca como aplicada
solo después de guardarse sin error.

Si una tarea recibe una respuesta corregida, al reaplicarla se retiran del grafo las
relaciones ``hybrid`` de ese chunk que la respuesta nueva ya no afirma (si el repositorio
ofrece ``retire_relations``).

.. warning:: Experimental.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class DeferredApplyResult:
    tasks_applied: int = 0
    relations_saved: int = 0
    relations_retired: int = 0
    by_state: Dict[str, int] = field(default_factory=dict)
    failed: List[str] = field(default_factory=list)


class ApplyDeferredRelationsUseCase:
    """Verifica y persiste las respuestas pendientes de una ``RelationTaskQueue``.

    Args:
        inference_service: ``HybridInferenceService`` con el esquema de relaciones.
        queue: cola con ``list_unapplied``, ``get_submission`` y ``mark_applied``.
        chunk_repository: repositorio con ``save_relations`` (p. ej. Neo4j). Con ``None``
            solo se calculan las relaciones (útil para inspeccionar antes de escribir).
    """

    def __init__(
        self, inference_service: Any, queue: Any, chunk_repository: Optional[Any] = None
    ) -> None:
        self.inference_service = inference_service
        self.queue = queue
        self.chunk_repository = chunk_repository

    def execute(
        self, limit: Optional[int] = None, dry_run: bool = False
    ) -> DeferredApplyResult:
        result = DeferredApplyResult()
        for task in self.queue.list_unapplied(limit=limit):
            sub = self.queue.get_submission(task.task_id)
            if sub is None:
                continue
            try:
                relations = self.inference_service.relations_from_task(
                    task, sub.relations
                )
                if relations and not dry_run and self.chunk_repository is not None:
                    # primero los extremos: save_relations solo une entidades que existen
                    mentions = getattr(self.inference_service, "mention_facts_for", None)
                    if mentions is not None and hasattr(self.chunk_repository, "save_facts"):
                        self.chunk_repository.save_facts(mentions(task, relations))
                    self.chunk_repository.save_relations(relations)
                if not dry_run and self.chunk_repository is not None:
                    result.relations_retired += self._retire(task.chunk_id, relations)
                if not dry_run:
                    self.queue.mark_applied(task.task_id)
            except Exception as e:  # una tarea mala no detiene las demás
                logger.warning("No se pudo aplicar la tarea %s: %s", task.task_id, e)
                result.failed.append(task.task_id)
                continue
            result.tasks_applied += 1
            result.relations_saved += len(relations)
            for r in relations:
                key = r.curation_state or "Extracted"
                result.by_state[key] = result.by_state.get(key, 0) + 1
        return result

    def _retire(self, chunk_id: str, relations: List[Any]) -> int:
        """Retira lo que una respuesta anterior afirmaba y la vigente ya no."""
        retire = getattr(self.chunk_repository, "retire_relations", None)
        if retire is None:
            return 0
        try:
            return int(retire(chunk_id, [r.id for r in relations]) or 0)
        except NotImplementedError:
            logger.warning(
                "El repositorio no retira relaciones: las que una respuesta corregida "
                "ya no afirma siguen en el grafo (chunk %s)", chunk_id,
            )
            return 0
