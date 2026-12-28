"""``UnPipeline``: orquestador reusable de ingesta (``sources -> target`` Neo4j).

Evita escribir un script de ingesta de un solo uso por cada corpus.
v1 cubre SOLO la etapa de ingesta -- discovery (``discover_knowledge``,
``corpus_orientation``, crítica agéntica) sigue siendo una llamada aparte.

Decisiones de diseño:

- Nunca llama ``configure()`` (muta un singleton global de proceso -- dos
  pipelines con distinto ``database``/``inference_mode`` se pisarían). En su
  lugar clona ``Settings`` vía ``model_copy`` y la pasa explícita a las
  factories, igual que ``ungraph.evaluation.domain_pipeline.run_architecture_online``.
- ``graph_shape_optimizer`` no existe todavía: el parámetro se acepta solo
  para no romper la firma futura, pero debe quedar en ``None``.
- ``graph_shape_pattern`` resuelve contra ``PATTERN_REGISTRY``; un patrón con
  ``ingestable=False`` (p. ej. ``GRAPHRAG_ENTITY_COMMUNITY``) es rechazado
  explícitamente -- usarlo como ``pattern=`` de ingesta generaría un MERGE
  sin sentido (ver ``Neo4jChunkRepository.save_with_pattern``).
- El retry reintenta reenviando SOLO las rutas en estado ``error`` a
  ``BulkIngestDocumentsUseCase.execute()`` -- es seguro porque el catálogo
  solo registra un documento tras éxito, así que un documento fallido nunca
  queda marcado como duplicado en el reintento.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

from ungraph.application.dependencies import create_bulk_ingest_documents_use_case
from ungraph.application.retry_policy import RetryPolicy
from ungraph.core.configuration import Settings, get_settings
from ungraph.domain.value_objects.graph_pattern import GraphPattern
from ungraph.domain.value_objects.predefined_patterns import resolve_graph_pattern

logger = logging.getLogger(__name__)

InferenceMode = Literal["ner", "pattern", "gliner", "llm"]


@dataclass(frozen=True)
class PipelineResult:
    database: str
    pattern_name: str
    inference_mode: str
    outcomes: List[Tuple[Path, str, Optional[str]]]
    ok: int
    skipped: int
    error: int
    attempts_used: int

    def to_json_dict(self) -> Dict[str, Any]:
        return {
            "database": self.database,
            "pattern_name": self.pattern_name,
            "inference_mode": self.inference_mode,
            "outcomes": [[str(p), s, d] for p, s, d in self.outcomes],
            "ok": self.ok,
            "skipped": self.skipped,
            "error": self.error,
            "attempts_used": self.attempts_used,
        }


def _collect_folder_paths(folder: Path) -> List[Path]:
    """Documentos soportados en ``folder`` (misma lista que la CLI, sin depender de ``typer``)."""
    from ungraph.utils.document_paths import collect_document_paths

    return collect_document_paths(folder)


class UnPipeline:
    """Orquesta ``sources -> target`` (ingesta) sobre los casos de uso
    existentes. No reemplaza ``BulkIngestDocumentsUseCase``/``IngestDocumentUseCase``
    -- es una capa de composición encima.
    """

    def __init__(
        self,
        sources: Sequence[Union[str, Path]] = (),
        raw_folder: Optional[Union[str, Path]] = None,
        *,
        target: Dict[str, Any],
        graph_shape_pattern: Union[str, GraphPattern] = "FILE_PAGE_CHUNK",
        graph_shape_optimizer: Any = None,
        inference_mode: Optional[InferenceMode] = None,
        retry_policy: Union[bool, RetryPolicy] = False,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2",
        inference_language: str = "en",
        inference_model_budget: Optional[Literal["economy", "balanced", "quality"]] = None,
        inference_critique_enabled: Optional[bool] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        if graph_shape_optimizer is not None:
            raise NotImplementedError(
                "graph_shape_optimizer aún no existe (v1 de UnPipeline). "
                "Usa graph_shape_pattern con un valor fijo."
            )

        paths: List[Path] = [Path(p) for p in sources]
        if raw_folder is not None:
            paths.extend(_collect_folder_paths(Path(raw_folder)))
        paths = sorted(set(paths))
        if not paths:
            raise ValueError("UnPipeline necesita al menos un source (sources o raw_folder).")
        self._paths = paths

        if "database" not in target:
            raise KeyError("target debe incluir 'database' (ej. target={'database': 'mydb'}).")
        self._target = dict(target)

        pattern = resolve_graph_pattern(graph_shape_pattern)
        if not pattern.ingestable:
            raise ValueError(
                f"El patrón '{pattern.name}' es descriptivo (ingestable=False): "
                "documenta una forma de grafo producida por Inference/GDS, no una "
                "forma alternativa de persistir chunks durante la ingesta. "
                "Usa 'FILE_PAGE_CHUNK' para ingerir."
            )
        self._pattern = pattern

        overrides: Dict[str, Any] = {}
        if inference_mode is not None:
            overrides["inference_mode"] = inference_mode
        if inference_model_budget is not None:
            overrides["inference_model_budget"] = inference_model_budget
        if inference_critique_enabled is not None:
            overrides["inference_critique_enabled"] = inference_critique_enabled
        base_settings = settings or get_settings()
        self._settings = base_settings.model_copy(update=overrides) if overrides else base_settings

        if retry_policy is True:
            self._retry_policy: Optional[RetryPolicy] = RetryPolicy.default()
        elif retry_policy is False or retry_policy is None:
            self._retry_policy = None
        else:
            self._retry_policy = retry_policy

        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._embedding_model = embedding_model
        self._inference_language = inference_language

    def _ensure_database(self) -> None:
        from ungraph.utils.graph_operations import graph_session

        from ungraph.utils.cypher_identifiers import cypher_database_name

        database = cypher_database_name(self._target["database"], "database")
        driver = graph_session()
        try:
            with driver.session(database="system") as s:
                s.run(f"CREATE DATABASE `{database}` IF NOT EXISTS")
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                with driver.session(database="system") as s:
                    rows = s.run(f"SHOW DATABASE `{database}`").data()
                if rows and rows[0].get("currentStatus") == "online":
                    return
                time.sleep(1)
            logger.warning("Base '%s' no reportó 'online' tras 30s de espera.", database)
        finally:
            driver.close()

    def run(self, *, report_path: Optional[Path] = None) -> PipelineResult:
        database = self._target["database"]
        if self._target.get("ensure_database", True):
            self._ensure_database()

        bulk = create_bulk_ingest_documents_use_case(
            settings=self._settings,
            database=database,
            embedding_model=self._embedding_model,
            inference_language=self._inference_language,
        )
        try:
            outcomes = bulk.execute(
                self._paths,
                use_tqdm_progress=True,
                chunk_size=self._chunk_size,
                chunk_overlap=self._chunk_overlap,
                pattern=self._pattern,
            )

            attempts_used = 1
            if self._retry_policy is not None:
                policy = self._retry_policy
                outcomes_by_path = {p: (p, s, d) for p, s, d in outcomes}
                for attempt in range(1, policy.max_attempts):
                    failed = [p for p, (_, s, _) in outcomes_by_path.items() if s == "error"]
                    if not failed:
                        break
                    backoff = policy.backoff_seconds * (policy.backoff_multiplier ** (attempt - 1))
                    logger.info(
                        "Reintento %s/%s para %s documento(s) fallido(s) (espera %.1fs)...",
                        attempt, policy.max_attempts - 1, len(failed), backoff,
                    )
                    time.sleep(backoff)
                    retry_outcomes = bulk.execute(
                        failed,
                        use_tqdm_progress=True,
                        chunk_size=self._chunk_size,
                        chunk_overlap=self._chunk_overlap,
                        pattern=self._pattern,
                    )
                    for p, s, d in retry_outcomes:
                        outcomes_by_path[p] = (p, s, d)
                    attempts_used = attempt + 1
                outcomes = list(outcomes_by_path.values())
        finally:
            bulk.close()

        ok = sum(1 for _p, s, _d in outcomes if s == "ok")
        skipped = sum(1 for _p, s, _d in outcomes if s == "skipped")
        error = sum(1 for _p, s, _d in outcomes if s == "error")
        result = PipelineResult(
            database=database,
            pattern_name=self._pattern.name,
            inference_mode=self._settings.inference_mode,
            outcomes=outcomes,
            ok=ok,
            skipped=skipped,
            error=error,
            attempts_used=attempts_used,
        )

        if report_path is not None:
            report_path = Path(report_path)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(
                json.dumps(result.to_json_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        return result
