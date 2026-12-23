"""
Implementación: HybridInferenceService (``inference_mode="hybrid"``)

Una escalera de costo: cada escalón corre solo si el anterior no alcanza.

1. **Entidades en local.** Se unen las entidades de varios extractores baratos (p. ej.
   GLiNER y spaCy). El orden importa: el tipo de una entidad lo da el primer extractor
   que la encuentra; la confianza es la máxima. La unión prioriza cobertura, porque el
   escalón siguiente trabaja en mundo cerrado y no puede recuperar una entidad perdida.
2. **Router determinista.** Solo se piden relaciones tipadas para los chunks con al
   menos ``min_entities`` entidades con nombre (las candidatas de apoyo no cuentan) y si
   hay un esquema de relaciones.
3. **Relaciones tipadas** con un ``RelationExtractor`` intercambiable: síncrono (una
   función, p. ej. un LLM) o diferido (``DeferredRelationExtractor``: encola la tarea
   para un agente externo y la ingesta sigue sin esperar).
4. **Reglas de cadena e inversas por esquema** (deterministas, sin costo): las reglas
   ``(r1, r2, r3)`` del esquema derivan hechos nuevos (p. ej. ubicación transitiva) y,
   si el esquema declara tipos inversos o simétricos, cada relación aceptada agrega su
   inversa.
5. **Verificación determinista** (``verify_relations``): sin evidencia literal en el
   texto o con un tipo no permitido, la relación es ``Invalid``; si sus dos extremos son
   candidatos y aparecen en la evidencia, ``Curated``; el resto queda ``Extracted``
   (zona gris, para revisión). Si el esquema declara la firma de un tipo (tipos de
   entidad de cabeza y cola), una relación que llega al revés se voltea.
6. **Fiabilidad por tipo aprendida de revisiones** (``TypeReliability``, opcional): que
   los extremos aparezcan en la evidencia no distingue bien una relación correcta de una
   incorrecta, y ni la confianza que declara el extractor ni la fiabilidad del tipo
   alcanzan por separado en todos los corpus. Con veredictos de un crítico (un agente o
   una persona distinta de quien extrajo), cada tipo de relación acumula aciertos;
   ``Curated`` pasa a exigir, además de la verificación textual, un tipo revisado y que
   ``confianza × fiabilidad del tipo`` llegue a ``min_curated_score``, y
   ``review_order`` pone primero lo que más informa revisar. La fiabilidad depende del
   dominio y de cómo se anota: se aprende con revisiones del propio corpus.

Las relaciones derivadas por reglas se guardan con ``extraction_method="hybrid:rule"``.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.relation import Relation
from ungraph.domain.services.inference_service import InferenceService
from ungraph.domain.value_objects.text_normalization import (
    evidence_fragments,
    normalize_mention,
    normalize_relation_type,
)
from ungraph.infrastructure.services.relation_task_queue import (
    CandidateEntity,
    RelationSchema,
    RelationTask,
    RelationTaskQueue,
    SubmittedRelation,
    new_task_id,
)

logger = logging.getLogger(__name__)

CURATED = "Curated"
EXTRACTED = "Extracted"
INVALID = "Invalid"



class RelationExtractor(Protocol):
    """Resuelve una tarea de relaciones. Devuelve ``None`` si la respuesta llegará luego."""

    def extract(self, task: RelationTask, schema: RelationSchema) -> Optional[List[SubmittedRelation]]: ...


@dataclass
class CallableRelationExtractor:
    """Adapta una función ``(task, schema) -> relaciones`` (p. ej. una llamada a un LLM)."""

    fn: Callable[[RelationTask, RelationSchema], List[SubmittedRelation]]

    def extract(self, task: RelationTask, schema: RelationSchema) -> Optional[List[SubmittedRelation]]:
        return self.fn(task, schema)


@dataclass
class DeferredRelationExtractor:
    """Encola la tarea para un agente externo y devuelve ``None`` (sin bloquear)."""

    queue: RelationTaskQueue
    enqueued: Dict[str, str] = field(default_factory=dict)  # chunk_id -> task_id

    def extract(self, task: RelationTask, schema: RelationSchema) -> Optional[List[SubmittedRelation]]:
        self.queue.enqueue(task)
        self.enqueued[task.chunk_id] = task.task_id
        return None


def inverse_map(schema: RelationSchema) -> Dict[str, str]:
    """Mapa normalizado tipo -> inverso, cerrado en ambos sentidos."""
    out: Dict[str, str] = {}
    for a, b in schema.inverses.items():
        na, nb = normalize_relation_type(a), normalize_relation_type(b)
        out.setdefault(na, b)
        out.setdefault(nb, a)
    return out


def complete_inverses(relations: Sequence[SubmittedRelation], schema: RelationSchema) -> List[SubmittedRelation]:
    """Agrega la relación inversa de cada relación cuyo tipo la declara en el esquema
    (misma evidencia y confianza), salvo que ya esté presente."""
    inv = inverse_map(schema)
    seen = {(normalize_mention(r.head), normalize_relation_type(r.type), normalize_mention(r.tail)) for r in relations}
    out = list(relations)
    for r in relations:
        target = inv.get(normalize_relation_type(r.type))
        if not target:
            continue
        key = (normalize_mention(r.tail), normalize_relation_type(target), normalize_mention(r.head))
        if key not in seen:
            seen.add(key)
            out.append(SubmittedRelation(r.tail, target, r.head, r.evidence, r.confidence))
    return out


DERIVED_REASONS = ("implicación", "cadena", "inversa")

#: extractores que proponen candidatas de apoyo, no entidades con nombre
SUPPORT_EXTRACTION_METHODS = ("noun_phrase",)


def is_support_candidate(entity: Entity) -> bool:
    method = (entity.extraction_method or "").split(":")[-1]
    return method in SUPPORT_EXTRACTION_METHODS


def relation_id(chunk_id: str, head: str, relation_type: str, tail: str) -> str:
    """Id determinista por chunk y triple: reaplicar una respuesta actualiza la misma
    arista en el grafo en vez de duplicarla."""
    key = "|".join((chunk_id, normalize_mention(head), relation_type.strip().lower(), normalize_mention(tail)))
    return "rel_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def mention_fact(chunk_id: str, name: str, entity_type: Optional[str], score: Optional[float]) -> Fact:
    """Hecho ``(chunk, MENTIONS, entidad)`` con id determinista por chunk y mención."""
    digest = hashlib.sha1(f"{chunk_id}|{normalize_mention(name)}".encode("utf-8")).hexdigest()[:12]
    return Fact(
        id=f"fact_{digest}",
        subject=chunk_id,
        predicate="MENTIONS",
        object=name,
        confidence=score if score is not None else 0.75,
        provenance_ref=chunk_id,
        object_entity_type=entity_type,
    )


@dataclass
class TypeReliability:
    """Fiabilidad de cada tipo de relación según veredictos de revisión.

    La estimación es la media de una Beta(1, 1): ``(aciertos + 1) / (revisiones + 2)``.
    """

    counts: Dict[str, List[int]] = field(default_factory=dict)

    def update(self, relation_type: str, correct: bool) -> None:
        c = self.counts.setdefault(normalize_relation_type(relation_type), [0, 0])
        c[0] += int(bool(correct))
        c[1] += 1

    @classmethod
    def from_verdicts(cls, verdicts: Iterable[Tuple[str, bool]]) -> "TypeReliability":
        out = cls()
        for relation_type, correct in verdicts:
            out.update(relation_type, correct)
        return out

    def reviews(self, relation_type: str) -> int:
        return self.counts.get(normalize_relation_type(relation_type), [0, 0])[1]

    def score(self, relation_type: str) -> float:
        hits, total = self.counts.get(normalize_relation_type(relation_type), [0, 0])
        return (hits + 1) / (total + 2)

    def is_reliable(self, relation_type: str, min_score: float, min_reviews: int) -> bool:
        return self.reviews(relation_type) >= min_reviews and self.score(relation_type) >= min_score

    def review_priority(self, relation_type: str, min_reviews: int) -> float:
        """Más alta cuanto menos se sabe del tipo: sin revisiones suficientes, o con una
        fiabilidad cerca de 0,5."""
        n = self.reviews(relation_type)
        if n < min_reviews:
            return 1.0 + (min_reviews - n) / max(1, min_reviews)
        return 1.0 - abs(self.score(relation_type) - 0.5) * 2


DIRECTION_FIXED = "dirección corregida"


def signature_map(schema: RelationSchema) -> Dict[str, Tuple[frozenset, frozenset]]:
    """Firmas del esquema con el tipo de relación normalizado y los tipos de entidad en
    minúsculas."""
    return {
        normalize_relation_type(k): (
            frozenset(t.strip().lower() for t in heads),
            frozenset(t.strip().lower() for t in tails),
        )
        for k, (heads, tails) in schema.signatures.items()
    }


def _fits(sig: Tuple[frozenset, frozenset], head_type: str, tail_type: str) -> bool:
    heads, tails = sig
    return (not heads or head_type in heads) and (not tails or tail_type in tails)


@dataclass(frozen=True)
class VerifiedRelation:
    relation: SubmittedRelation
    state: str
    reasons: Tuple[str, ...]


def verify_relations(
    text: str,
    candidates: Sequence[CandidateEntity],
    relations: Sequence[SubmittedRelation],
    schema: RelationSchema,
) -> List[VerifiedRelation]:
    """Verificación determinista de relaciones propuestas contra el texto del chunk.

    - ``Invalid``: tipo fuera del esquema, cabeza igual a cola, evidencia que no está
      literal en el texto, o un extremo que no es candidato ni aparece en el texto.
    - ``Curated``: evidencia literal, ambos extremos candidatos y presentes en la evidencia.
    - ``Extracted``: el resto (sin evidencia, extremo fuera de los candidatos o ausente de
      la evidencia, p. ej. por correferencia, o tipos de entidad fuera de la firma del
      tipo de relación): queda para revisión.

    Si el esquema declara la firma del tipo (``signatures``) y los dos extremos tienen un
    tipo de entidad conocido, una relación que solo encaja al revés se voltea y conserva
    su estado (motivo ``"dirección corregida"``).
    """
    allowed = {normalize_relation_type(t) for t in schema.relation_types}
    cand = {normalize_mention(c.name) for c in candidates}
    cand_types = {
        normalize_mention(c.name): c.type.strip().lower()
        for c in candidates
        if c.type and c.type.strip() and not c.support
    }
    sigs = signature_map(schema)
    text_n = normalize_mention(text)
    out: List[VerifiedRelation] = []
    for rel in relations:
        reasons: List[str] = []
        head, tail = normalize_mention(rel.head), normalize_mention(rel.tail)
        if normalize_relation_type(rel.type) not in allowed:
            out.append(VerifiedRelation(rel, INVALID, ("tipo no permitido",)))
            continue
        if not head or head == tail:
            out.append(VerifiedRelation(rel, INVALID, ("extremos vacíos o iguales",)))
            continue
        missing = [n for n in (head, tail) if n not in cand and n not in text_n]
        if missing:
            out.append(VerifiedRelation(rel, INVALID, ("extremo ausente del texto",)))
            continue
        fragments = evidence_fragments(rel.evidence)
        if fragments and not all(f in text_n for f in fragments):
            out.append(VerifiedRelation(rel, INVALID, ("evidencia que no está en el texto",)))
            continue
        if not fragments:
            reasons.append("sin evidencia")
        if head not in cand or tail not in cand:
            reasons.append("extremo fuera de los candidatos")
        evidence_n = " ".join(fragments)
        if fragments and not (head in evidence_n and tail in evidence_n):
            reasons.append("extremo ausente de la evidencia")
        sig = sigs.get(normalize_relation_type(rel.type))
        h_type, t_type = cand_types.get(head), cand_types.get(tail)
        if sig is not None and h_type and t_type and not _fits(sig, h_type, t_type):
            if _fits(sig, t_type, h_type):
                rel = SubmittedRelation(rel.tail, rel.type, rel.head, rel.evidence, rel.confidence)
                reasons.append(DIRECTION_FIXED)
            else:
                reasons.append("tipos fuera de la firma")
        demoting = [r for r in reasons if r != DIRECTION_FIXED]
        out.append(VerifiedRelation(rel, EXTRACTED if demoting else CURATED, tuple(reasons)))
    return out


_STATE_RANK = {CURATED: 0, EXTRACTED: 1, INVALID: 2}


def _dedupe_relations(relations: Sequence[Relation]) -> List[Relation]:
    """Una relación por id (chunk + triple): si llega dos veces (p. ej. el agente la manda
    en ambos sentidos y la firma voltea una), queda la de mejor estado."""
    best: Dict[str, Relation] = {}
    for r in relations:
        cur = best.get(r.id)
        if cur is None or _STATE_RANK.get(r.curation_state or EXTRACTED, 1) < _STATE_RANK.get(
            cur.curation_state or EXTRACTED, 1
        ):
            best[r.id] = r
    return list(best.values())


class HybridInferenceService(InferenceService):
    """Entidades locales unidas + router determinista + relaciones tipadas verificadas."""

    def __init__(
        self,
        entity_extractors: Sequence[InferenceService],
        relation_extractor: Optional[RelationExtractor] = None,
        schema: Optional[RelationSchema] = None,
        *,
        min_entities: int = 2,
        keep_invalid: bool = False,
        default_confidence: float = 0.7,
        complete_inverse_relations: bool = True,
        apply_chain_rules: bool = True,
        max_chain_iterations: int = 5,
        type_reliability: Optional[TypeReliability] = None,
        min_curated_score: float = 0.4,
        min_type_reviews: int = 3,
    ) -> None:
        if not entity_extractors:
            raise ValueError("HybridInferenceService necesita al menos un extractor de entidades")
        self.entity_extractors = list(entity_extractors)
        self.relation_extractor = relation_extractor
        self.schema = schema
        self.min_entities = min_entities
        self.keep_invalid = keep_invalid
        self.default_confidence = default_confidence
        self.complete_inverse_relations = complete_inverse_relations
        self.apply_chain_rules = apply_chain_rules
        self.max_chain_iterations = max_chain_iterations
        self.type_reliability = type_reliability
        self.min_curated_score = min_curated_score
        self.min_type_reviews = min_type_reviews
        self.stats: Dict[str, int] = {"chunks": 0, "escalated": 0, "deferred": 0}
        # extremos de relaciones aceptadas por chunk: una candidata que solo sirve de
        # apoyo (p. ej. una frase nominal) se persiste solo si participa en una relación
        self._endpoints: Dict[str, set] = {}

    # -- escalones 0-1: entidades ---------------------------------------------
    def extract_entities(self, chunk: Chunk) -> List[Entity]:
        if not chunk or not chunk.page_content:
            raise ValueError("Chunk cannot be empty")
        merged: Dict[str, Entity] = {}
        for extractor in self.entity_extractors:
            for ent in extractor.extract_entities(chunk):
                key = normalize_mention(ent.name)
                if not key:
                    continue
                if key not in merged:
                    merged[key] = Entity(
                        id=f"entity_{uuid.uuid4().hex[:8]}",
                        name=ent.name,
                        type=ent.type,
                        mentions=list(ent.mentions),
                        extraction_method="hybrid:" + (ent.extraction_method or "?"),
                        quality_score=ent.quality_score,
                    )
                else:
                    cur = merged[key]
                    for m in ent.mentions:
                        cur.add_mention(m)
                    if ent.quality_score is not None and (cur.quality_score or 0.0) < ent.quality_score:
                        cur.quality_score = ent.quality_score
        return list(merged.values())

    # -- router -----------------------------------------------------------------
    def should_escalate(self, entities: Sequence[Entity]) -> bool:
        # las candidatas de apoyo no cuentan: casi todo chunk tiene dos frases nominales,
        # y contarlas mandaría al extractor de relaciones chunks sin entidades con nombre
        named = [e for e in entities if not is_support_candidate(e)]
        return (
            self.relation_extractor is not None
            and self.schema is not None
            and len(named) >= self.min_entities
        )

    def build_task(self, chunk: Chunk, entities: Sequence[Entity]) -> RelationTask:
        assert self.schema is not None
        return RelationTask(
            task_id=new_task_id(),
            chunk_id=chunk.id,
            text=chunk.page_content,
            entities=[
                CandidateEntity(e.name, e.type, e.quality_score, support=is_support_candidate(e))
                for e in entities
            ],
            schema_id=self.schema.schema_id,
        )

    # -- escalones 2-3: relaciones + verificación -------------------------------
    def extract_relations(self, chunk: Chunk, entities: List[Entity]) -> List[Relation]:
        self.stats["chunks"] += 1
        if not self.should_escalate(entities):
            return []
        self.stats["escalated"] += 1
        task = self.build_task(chunk, entities)
        submitted = self.relation_extractor.extract(task, self.schema)  # type: ignore[union-attr]
        if submitted is None:
            self.stats["deferred"] += 1
            return []
        relations = self.relations_from_submission(chunk, entities, submitted)
        self._endpoints.setdefault(chunk.id, set()).update(
            normalize_mention(n) for r in relations for n in (r.source_entity_name, r.target_entity_name)
        )
        return relations

    def relations_from_submission(
        self, chunk: Chunk, entities: Sequence[Entity], submitted: Sequence[SubmittedRelation]
    ) -> List[Relation]:
        """Verifica relaciones propuestas (síncronas o llegadas de la cola) y las convierte
        en ``Relation`` con evidencia y estado de curación."""
        assert self.schema is not None
        candidates = [
            CandidateEntity(e.name, e.type, e.quality_score, support=is_support_candidate(e))
            for e in entities
        ]
        by_name = {normalize_mention(e.name): e for e in entities}
        relations: List[Relation] = []
        verified = verify_relations(chunk.page_content, candidates, submitted, self.schema)
        if self.apply_chain_rules and (self.schema.chains or self.schema.implies):
            verified = self._with_chains(verified)
        if self.complete_inverse_relations and self.schema.inverses:
            verified = self._with_inverses(verified)
        for v in verified:
            if v.state == INVALID and not self.keep_invalid:
                continue
            r = v.relation
            state = v.state
            if state != INVALID and self.type_reliability is not None:
                confidence = r.confidence if r.confidence is not None else self.default_confidence
                reviewed = self.type_reliability.reviews(r.type) >= self.min_type_reviews
                score = confidence * self.type_reliability.score(r.type)
                # la fiabilidad solo restringe: Curated sigue exigiendo la verificación textual
                passes = reviewed and score >= self.min_curated_score
                state = CURATED if state == CURATED and passes else EXTRACTED
            derived = any(reason in DERIVED_REASONS for reason in v.reasons)
            src = by_name.get(normalize_mention(r.head))
            tgt = by_name.get(normalize_mention(r.tail))
            relations.append(
                Relation(
                    id=relation_id(chunk.id, r.head, r.type, r.tail),
                    source_entity_id=src.id if src else f"ext:{normalize_mention(r.head)}",
                    target_entity_id=tgt.id if tgt else f"ext:{normalize_mention(r.tail)}",
                    relation_type=r.type,
                    confidence=r.confidence if r.confidence is not None else self.default_confidence,
                    provenance_ref=chunk.id,
                    extraction_method="hybrid:rule" if derived else "hybrid",
                    source_entity_name=src.name if src else r.head,
                    target_entity_name=tgt.name if tgt else r.tail,
                    curation_state=state,
                    evidence=r.evidence or None,
                )
            )
        return _dedupe_relations(relations)

    def review_order(self, relations: Sequence[Relation]) -> List[Relation]:
        """Relaciones de la zona gris (``Extracted``), primero las que más informa revisar:
        tipos sin revisiones suficientes o con fiabilidad dudosa, y a igual tipo, las de
        menor confianza."""
        reliability = self.type_reliability or TypeReliability()
        gray = [r for r in relations if r.curation_state == EXTRACTED]
        return sorted(
            gray,
            key=lambda r: (
                -reliability.review_priority(r.relation_type, self.min_type_reviews),
                r.confidence if r.confidence is not None else 0.0,
            ),
        )

    def relations_from_task(self, task: RelationTask, submitted: Sequence[SubmittedRelation]) -> List[Relation]:
        """Como ``relations_from_submission``, pero reconstruye chunk y entidades desde la
        tarea encolada: sirve para procesar respuestas que llegan después de la ingesta."""
        chunk = Chunk(id=task.chunk_id, page_content=task.text, metadata={})
        entities = [
            Entity(
                id=f"entity_{uuid.uuid4().hex[:8]}",
                name=c.name,
                type=c.type or "Entity",
                mentions=[task.chunk_id],
                quality_score=c.score,
                extraction_method=SUPPORT_EXTRACTION_METHODS[0] if c.support else None,
            )
            for c in task.entities
        ]
        return self.relations_from_submission(chunk, entities, submitted)

    def _with_chains(self, verified: List[VerifiedRelation]) -> List[VerifiedRelation]:
        """Aplica implicaciones y reglas de cadena del esquema hasta un punto fijo (o
        ``max_chain_iterations``). Un hecho derivado lleva la evidencia de sus premisas y
        el estado más débil de ellas; no se derivan hechos con cabeza igual a cola."""
        assert self.schema is not None
        rules = [
            (normalize_relation_type(a), normalize_relation_type(b), c) for a, b, c in self.schema.chains
        ]
        implies = {normalize_relation_type(k): list(v) for k, v in self.schema.implies.items()}

        def key(r: SubmittedRelation) -> Tuple[str, str, str]:
            return (normalize_mention(r.head), normalize_relation_type(r.type), normalize_mention(r.tail))

        out = list(verified)
        seen = {key(v.relation) for v in out}
        for _ in range(self.max_chain_iterations):
            valid = [v for v in out if v.state != INVALID]
            by_head: Dict[Tuple[str, str], List[VerifiedRelation]] = {}
            for v in valid:
                by_head.setdefault(
                    (normalize_mention(v.relation.head), normalize_relation_type(v.relation.type)), []
                ).append(v)
            new: List[VerifiedRelation] = []
            for v in valid:
                r = v.relation
                for target in implies.get(normalize_relation_type(r.type), []):
                    derived = SubmittedRelation(r.head, target, r.tail, r.evidence, r.confidence)
                    k = key(derived)
                    if k not in seen:
                        seen.add(k)
                        new.append(VerifiedRelation(derived, v.state, v.reasons + ("implicación",)))
            for first in valid:
                r1 = first.relation
                for t1, t2, t3 in rules:
                    if normalize_relation_type(r1.type) != t1:
                        continue
                    for second in by_head.get((normalize_mention(r1.tail), t2), []):
                        r2 = second.relation
                        derived = SubmittedRelation(
                            r1.head, t3, r2.tail,
                            " ... ".join(e for e in (r1.evidence, r2.evidence) if e),
                            min(c for c in (r1.confidence, r2.confidence, 1.0) if c is not None),
                        )
                        k = key(derived)
                        if k[0] == k[2] or k in seen:
                            continue
                        seen.add(k)
                        state = CURATED if first.state == second.state == CURATED else EXTRACTED
                        new.append(VerifiedRelation(derived, state, ("cadena",)))
            if not new:
                break
            out.extend(new)
        return out

    def _with_inverses(self, verified: List[VerifiedRelation]) -> List[VerifiedRelation]:
        """Agrega la inversa de cada relación no inválida; hereda su estado de verificación."""
        assert self.schema is not None
        inv = inverse_map(self.schema)
        seen = {
            (normalize_mention(v.relation.head), normalize_relation_type(v.relation.type),
             normalize_mention(v.relation.tail))
            for v in verified
        }
        out = list(verified)
        for v in verified:
            target = inv.get(normalize_relation_type(v.relation.type))
            if v.state == INVALID or not target:
                continue
            r = v.relation
            key = (normalize_mention(r.tail), normalize_relation_type(target), normalize_mention(r.head))
            if key in seen:
                continue
            seen.add(key)
            out.append(VerifiedRelation(
                SubmittedRelation(r.tail, target, r.head, r.evidence, r.confidence),
                v.state, v.reasons + ("inversa",),
            ))
        return out

    def infer_facts(self, chunk: Chunk, entities: Optional[List[Entity]] = None) -> List[Fact]:
        if not chunk or not chunk.page_content:
            raise ValueError("Chunk cannot be empty")
        ents = entities if entities is not None else self.extract_entities(chunk)
        used = self._endpoints.pop(chunk.id, set())
        return [
            mention_fact(chunk.id, e.name, e.type, e.quality_score)
            for e in ents
            if not is_support_candidate(e) or normalize_mention(e.name) in used
        ]

    def mention_facts_for(self, task: RelationTask, relations: Sequence[Relation]) -> List[Fact]:
        """Hechos ``MENTIONS`` de los extremos de relaciones que llegan tarde, para que
        existan en el grafo aunque la ingesta no los haya persistido (p. ej. frases
        nominales). Los ids son deterministas: repetir la operación no duplica nada."""
        types = {normalize_mention(c.name): (c.type, c.score) for c in task.entities}
        names = {n: None for r in relations for n in (r.source_entity_name, r.target_entity_name) if n}
        out = []
        for name in names:
            etype, score = types.get(normalize_mention(name), (None, None))
            out.append(mention_fact(task.chunk_id, name, etype or "Entity", score))
        return out
