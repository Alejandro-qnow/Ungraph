"""
Cola de tareas de extracción de relaciones para un agente externo.

El modo ``hybrid`` resuelve las entidades en local y deja la extracción de relaciones
tipadas a un ``RelationExtractor``. Cuando ese extractor es un agente fuera del proceso
(por ejemplo, un modelo detrás de un servidor MCP), las tareas se encolan aquí y el agente
las resuelve cuando puede: la ingesta no se bloquea esperándolo.

Una tarea lleva todo lo que el agente necesita y nada más:

- el texto del chunk;
- las entidades candidatas (nombre, tipo y confianza), en *mundo cerrado*: el agente solo
  relaciona estas entidades;
- el id de un esquema de relaciones registrado aparte (para no repetir la lista de tipos
  en cada tarea).

El agente responde con relaciones ``{head, type, tail, evidence, confidence}``, donde
``evidence`` es la frase literal del texto que sustenta la relación.

``JsonlRelationTaskQueue`` guarda todo en archivos JSONL de solo agregado: sin
dependencias, legible y apto para que otro proceso (el servidor del agente) lo comparta.
Ungraph no incluye ningún servidor: quien expone la cola por MCP u otro medio lo hace
fuera de la librería.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple

PENDING = "pending"
DONE = "done"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class CandidateEntity:
    name: str
    type: str
    score: Optional[float] = None
    # candidata de apoyo (p. ej. una frase nominal): sirve de extremo, pero no es una
    # entidad con nombre ni cuenta para decidir si un chunk se escala
    support: bool = False


@dataclass(frozen=True)
class RelationSchema:
    """Tipos de relación permitidos, con una descripción opcional de cada uno."""

    schema_id: str
    relation_types: Sequence[str]
    descriptions: Dict[str, str] = field(default_factory=dict)
    instructions: str = ""
    # tipo -> tipo inverso (p. ej. "part of" -> "has part"); un tipo simétrico apunta a sí
    # mismo. Con esto el agente no necesita enviar las inversas: se completan solas.
    inverses: Dict[str, str] = field(default_factory=dict)
    # reglas de cadena (r1, r2, r3): A -r1-> B y B -r2-> C implican A -r3-> C
    # (p. ej. "located in" transitivo, o "located in" + "country" -> "country").
    chains: Sequence[Tuple[str, str, str]] = ()
    # implicaciones (rdfs:subPropertyOf): A -r1-> B implica A -r2-> B para cada r2
    implies: Dict[str, Sequence[str]] = field(default_factory=dict)
    # firma por tipo: tipo -> (tipos de entidad admitidos en la cabeza, en la cola), p. ej.
    # {"artifact": (("PERSON", "ORG"), ("PRODUCT",))}. Fija la dirección: si una relación
    # llega al revés y la firma invertida encaja, se voltea; si no encaja de ningún modo,
    # queda en la zona gris. Una lista vacía admite cualquier tipo en ese extremo.
    signatures: Dict[str, Tuple[Sequence[str], Sequence[str]]] = field(default_factory=dict)


@dataclass
class RelationTask:
    task_id: str
    chunk_id: str
    text: str
    entities: List[CandidateEntity]
    schema_id: str
    created_at: str = field(default_factory=_now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def compact_candidates(self) -> List[str]:
        """Candidatas en una lista corta para un prompt: ``"nombre (TIPO)"`` para las
        entidades con nombre y solo ``"nombre"`` para las de apoyo. Ocupa alrededor de la
        mitad que serializar cada candidata como objeto."""
        return [
            e.name if e.support or not e.type else f"{e.name} ({e.type})"
            for e in self.entities
        ]


@dataclass(frozen=True)
class SubmittedRelation:
    head: str
    type: str
    tail: str
    evidence: str = ""
    confidence: Optional[float] = None


@dataclass
class RelationReview:
    """Veredicto de un crítico (agente o persona) sobre una relación propuesta."""

    task_id: str
    head: str
    type: str
    tail: str
    correct: bool
    reviewer: str = ""
    note: str = ""
    reviewed_at: str = field(default_factory=_now)


@dataclass
class RelationSubmission:
    task_id: str
    relations: List[SubmittedRelation]
    agent: str = ""
    submitted_at: str = field(default_factory=_now)


class RelationTaskQueue(Protocol):
    """Contrato mínimo de una cola de tareas de relaciones."""

    def register_schema(self, schema: RelationSchema) -> None: ...

    def get_schema(self, schema_id: str) -> RelationSchema: ...

    def enqueue(self, task: RelationTask) -> str: ...

    def get_task(self, task_id: str) -> RelationTask: ...

    def list_pending(self, limit: Optional[int] = None) -> List[RelationTask]: ...

    def submit(self, submission: RelationSubmission) -> None: ...

    def get_submission(self, task_id: str) -> Optional[RelationSubmission]: ...

    def list_unapplied(self, limit: Optional[int] = None) -> List[RelationTask]: ...

    def mark_applied(self, task_id: str) -> None: ...


def new_task_id() -> str:
    return f"rt_{uuid.uuid4().hex[:12]}"


def _task_from_dict(d: Dict[str, Any]) -> RelationTask:
    return RelationTask(
        task_id=d["task_id"],
        chunk_id=d["chunk_id"],
        text=d["text"],
        entities=[CandidateEntity(**e) for e in d.get("entities", [])],
        schema_id=d["schema_id"],
        created_at=d.get("created_at", ""),
        metadata=d.get("metadata", {}),
    )


def _submission_from_dict(d: Dict[str, Any]) -> RelationSubmission:
    return RelationSubmission(
        task_id=d["task_id"],
        relations=[SubmittedRelation(**r) for r in d.get("relations", [])],
        agent=d.get("agent", ""),
        submitted_at=d.get("submitted_at", ""),
    )


def parse_submitted_relations(raw: Sequence[Dict[str, Any]]) -> List[SubmittedRelation]:
    """Valida relaciones en forma de dict (p. ej. las que llegan de un agente)."""
    out: List[SubmittedRelation] = []
    for i, r in enumerate(raw):
        if not isinstance(r, dict):
            raise ValueError(f"relación {i}: se esperaba un objeto")
        head, rtype, tail = (str(r.get(k, "")).strip() for k in ("head", "type", "tail"))
        if not head or not rtype or not tail:
            raise ValueError(f"relación {i}: head, type y tail son obligatorios")
        conf = r.get("confidence")
        if conf is not None:
            conf = float(conf)
            if not 0.0 <= conf <= 1.0:
                raise ValueError(f"relación {i}: confidence debe estar entre 0 y 1")
        out.append(SubmittedRelation(head, rtype, tail, str(r.get("evidence", "") or "").strip(), conf))
    return out


class JsonlRelationTaskQueue:
    """Cola en un directorio: ``schemas.jsonl``, ``tasks.jsonl`` y ``submissions.jsonl``.

    Los archivos son de solo agregado; se releen en cada operación, así que dos procesos
    (quien encola y quien resuelve) pueden compartir el directorio. Si una tarea recibe
    varias respuestas, vale la última.
    """

    def __init__(self, directory: "str | os.PathLike[str]") -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # -- archivos -------------------------------------------------------------
    def _path(self, name: str) -> Path:
        return self.dir / f"{name}.jsonl"

    def _append(self, name: str, record: Dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False)
        with self._lock, open(self._path(name), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def _read(self, name: str) -> List[Dict[str, Any]]:
        path = self._path(name)
        if not path.exists():
            return []
        out = []
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    # -- esquemas -------------------------------------------------------------
    def register_schema(self, schema: RelationSchema) -> None:
        record = asdict(schema)
        record["relation_types"] = list(schema.relation_types)
        record["chains"] = [list(c) for c in schema.chains]
        record["implies"] = {k: list(v) for k, v in schema.implies.items()}
        record["signatures"] = {k: [list(h), list(t)] for k, (h, t) in schema.signatures.items()}
        self._append("schemas", record)

    def get_schema(self, schema_id: str) -> RelationSchema:
        found = [s for s in self._read("schemas") if s["schema_id"] == schema_id]
        if not found:
            raise KeyError(f"esquema desconocido: {schema_id}")
        s = found[-1]
        return RelationSchema(
            schema_id=s["schema_id"],
            relation_types=tuple(s["relation_types"]),
            descriptions=s.get("descriptions", {}),
            instructions=s.get("instructions", ""),
            inverses=s.get("inverses", {}),
            chains=tuple(tuple(c) for c in s.get("chains", [])),
            implies={k: tuple(v) for k, v in s.get("implies", {}).items()},
            signatures={
                k: (tuple(h), tuple(t)) for k, (h, t) in s.get("signatures", {}).items()
            },
        )

    # -- tareas ---------------------------------------------------------------
    def enqueue(self, task: RelationTask) -> str:
        record = asdict(task)
        self._append("tasks", record)
        return task.task_id

    def _tasks(self) -> Dict[str, RelationTask]:
        return {d["task_id"]: _task_from_dict(d) for d in self._read("tasks")}

    def _submissions(self) -> Dict[str, RelationSubmission]:
        return {d["task_id"]: _submission_from_dict(d) for d in self._read("submissions")}

    def get_task(self, task_id: str) -> RelationTask:
        tasks = self._tasks()
        if task_id not in tasks:
            raise KeyError(f"tarea desconocida: {task_id}")
        return tasks[task_id]

    def status(self, task_id: str) -> str:
        return DONE if task_id in self._submissions() else PENDING

    def list_pending(self, limit: Optional[int] = None) -> List[RelationTask]:
        done = set(self._submissions())
        pending = [t for t in self._tasks().values() if t.task_id not in done]
        return pending if limit is None else pending[:limit]

    def submit(self, submission: RelationSubmission) -> None:
        if submission.task_id not in self._tasks():
            raise KeyError(f"tarea desconocida: {submission.task_id}")
        self._append("submissions", asdict(submission))

    def get_submission(self, task_id: str) -> Optional[RelationSubmission]:
        return self._submissions().get(task_id)

    # -- revisiones -------------------------------------------------------------
    def submit_review(self, review: RelationReview) -> None:
        if review.task_id not in self._tasks():
            raise KeyError(f"tarea desconocida: {review.task_id}")
        self._append("reviews", asdict(review))

    def list_reviews(self) -> List[RelationReview]:
        """Veredictos vigentes: si una misma relación se revisa dos veces, vale el último."""
        latest: Dict[Any, RelationReview] = {}
        for d in self._read("reviews"):
            r = RelationReview(**d)
            latest[(r.task_id, r.head, r.type, r.tail)] = r
        return list(latest.values())

    # -- aplicación al grafo ----------------------------------------------------
    def _submission_seq(self) -> Dict[str, int]:
        """Posición (línea) de la respuesta vigente de cada tarea en ``submissions.jsonl``."""
        return {d["task_id"]: i for i, d in enumerate(self._read("submissions"))}

    def _applied(self) -> Dict[str, int]:
        return {d["task_id"]: d.get("seq", -1) for d in self._read("applied")}

    def list_unapplied(self, limit: Optional[int] = None) -> List[RelationTask]:
        """Tareas resueltas cuya respuesta vigente todavía no se aplicó al grafo. Si una
        tarea recibe una respuesta nueva después de aplicarse, vuelve a aparecer."""
        tasks, seq, applied = self._tasks(), self._submission_seq(), self._applied()
        out = [tasks[tid] for tid, i in seq.items() if tid in tasks and applied.get(tid) != i]
        return out if limit is None else out[:limit]

    def mark_applied(self, task_id: str) -> None:
        seq = self._submission_seq()
        if task_id not in seq:
            raise KeyError(f"la tarea {task_id} no tiene respuesta")
        self._append("applied", {"task_id": task_id, "seq": seq[task_id], "applied_at": _now()})

    def stats(self) -> Dict[str, int]:
        tasks, subs = self._tasks(), self._submissions()
        return {
            "tasks": len(tasks),
            "done": len(set(tasks) & set(subs)),
            "pending": len(set(tasks) - set(subs)),
            "unapplied": len(self.list_unapplied()),
        }
