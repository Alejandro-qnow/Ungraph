"""
Métricas de extracción contra un gold: entidades, relaciones tipadas y evidencia anclada.

Responden cuatro preguntas sobre lo que un ``InferenceService`` deja entrar al grafo:

1. ¿Extrae bien las entidades?            → precisión / cobertura / F1 de entidades.
2. ¿Lo que entra es correcto?              → precisión de relaciones tipadas.
3. ¿Se pierden hechos?                     → cobertura de relaciones tipadas.
4. ¿Cada hecho tiene evidencia anclada?    → tasa de evidencia literal y de evidencia
                                              que coincide con la del gold.

Todo es puro (sin Neo4j ni LLM) y agnóstico del dataset: el gold se describe con
``GoldEntity`` / ``GoldRelation`` y las predicciones son las ``Entity`` / ``Relation``
de dominio. Los cargadores de datasets concretos (p. ej. ``ungraph.evaluation.docred``)
producen estos tipos.

Unidades:
- Una entidad gold es un *cluster* de menciones (alias). Se cuenta como encontrada si
  alguna entidad predicha coincide con alguna de sus menciones.
- Una relación gold es la tripleta dirigida ``(cabeza, tipo, cola)`` entre clusters.
- Las predicciones se deduplican por nombre normalizado (entidades) y por
  ``(cabeza, tipo, cola)`` normalizados (relaciones), para no premiar ni castigar
  repeticiones.
- Las métricas se agregan en *micro* (se suman los conteos de todos los documentos).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.relation import Relation

_ARTICLES = ("the ", "a ", "an ")
_EDGE_PUNCT = " \t\n\"'`“”‘’.,;:!?()[]{}"


def normalize_mention(text: str) -> str:
    """Forma canónica para comparar menciones: minúsculas, NFKC, sin espacios antes de
    signos, sin comillas/puntuación en los bordes y sin artículo inglés inicial."""
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;:!?)\]}'’])", r"\1", s)
    s = re.sub(r"([(\[{])\s+", r"\1", s)
    s = s.strip(_EDGE_PUNCT)
    for art in _ARTICLES:
        if s.startswith(art) and len(s) > len(art) + 2:
            s = s[len(art):].strip(_EDGE_PUNCT)
            break
    return s


def normalize_relation_type(text: str) -> str:
    """``"COUNTRY_OF_CITIZENSHIP"``, ``"country-of-citizenship"`` y
    ``"country of citizenship"`` comparan igual."""
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"[_\-/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass(frozen=True)
class GoldEntity:
    """Entidad gold: un id estable, sus menciones (alias) y un tipo opcional."""

    id: str
    mentions: Tuple[str, ...]
    type: Optional[str] = None


@dataclass(frozen=True)
class GoldRelation:
    """Relación gold dirigida entre dos ``GoldEntity`` por id.

    ``evidence`` son los textos de las oraciones que la sustentan (vacío si el gold no
    los anota: esa relación no entra en la métrica de evidencia).
    """

    head: str
    tail: str
    type: str
    evidence: Tuple[str, ...] = ()


@dataclass
class GoldDocument:
    """Un documento con su texto y su gold."""

    doc_id: str
    text: str
    entities: List[GoldEntity]
    relations: List[GoldRelation]
    sentences: List[str] = field(default_factory=list)
    title: str = ""


@dataclass
class PRF:
    """Conteos y precisión / cobertura / F1 (None cuando el denominador es 0)."""

    tp_pred: int = 0  # predicciones correctas
    n_pred: int = 0
    tp_gold: int = 0  # unidades gold encontradas
    n_gold: int = 0

    def add(self, other: "PRF") -> None:
        self.tp_pred += other.tp_pred
        self.n_pred += other.n_pred
        self.tp_gold += other.tp_gold
        self.n_gold += other.n_gold

    @property
    def precision(self) -> Optional[float]:
        return round(self.tp_pred / self.n_pred, 4) if self.n_pred else None

    @property
    def recall(self) -> Optional[float]:
        return round(self.tp_gold / self.n_gold, 4) if self.n_gold else None

    @property
    def f1(self) -> Optional[float]:
        p, r = self.precision, self.recall
        if p is None or r is None:
            return None
        if p + r == 0:
            return 0.0
        return round(2 * p * r / (p + r), 4)

    def as_dict(self) -> Dict[str, object]:
        return {
            "precision": self.precision,
            "recall": self.recall,
            "f1": self.f1,
            "n_pred": self.n_pred,
            "n_gold": self.n_gold,
            "tp_pred": self.tp_pred,
            "tp_gold": self.tp_gold,
        }


@dataclass
class EvidenceStats:
    """Anclaje de la evidencia de las relaciones predichas.

    - ``with_evidence``: relaciones predichas que traen un texto de evidencia.
    - ``grounded``: de esas, cuántas tienen la evidencia literal en el documento.
    - ``tp_scored`` / ``tp_supported``: relaciones correctas cuyo gold anota evidencia,
      y cuántas de ellas traen evidencia que coincide con una oración de evidencia gold.
    """

    n_pred: int = 0
    with_evidence: int = 0
    grounded: int = 0
    tp_scored: int = 0
    tp_supported: int = 0

    def add(self, other: "EvidenceStats") -> None:
        self.n_pred += other.n_pred
        self.with_evidence += other.with_evidence
        self.grounded += other.grounded
        self.tp_scored += other.tp_scored
        self.tp_supported += other.tp_supported

    def as_dict(self) -> Dict[str, object]:
        def ratio(a: int, b: int) -> Optional[float]:
            return round(a / b, 4) if b else None

        return {
            # sobre todas las relaciones predichas: ¿traen evidencia literal del texto?
            "grounded_rate": ratio(self.grounded, self.n_pred),
            "evidence_present_rate": ratio(self.with_evidence, self.n_pred),
            # sobre las correctas con evidencia gold: ¿la evidencia es la que corresponde?
            "evidence_match_rate": ratio(self.tp_supported, self.tp_scored),
            "n_pred": self.n_pred,
            "with_evidence": self.with_evidence,
            "grounded": self.grounded,
            "tp_scored": self.tp_scored,
            "tp_supported": self.tp_supported,
        }


EvidenceGetter = Callable[[Relation], Optional[str]]


def default_evidence_getter(relation: Relation) -> Optional[str]:
    """Lee la evidencia de ``relation.evidence`` si el objeto la trae (las relaciones de
    dominio actuales no tienen ese campo: devuelve None)."""
    value = getattr(relation, "evidence", None)
    return str(value) if value else None


def _mention_index(entities: Sequence[GoldEntity]) -> Dict[str, Set[str]]:
    index: Dict[str, Set[str]] = {}
    for ent in entities:
        for m in ent.mentions:
            key = normalize_mention(m)
            if key:
                index.setdefault(key, set()).add(ent.id)
    return index


def entity_prf(
    gold: Sequence[GoldEntity],
    predicted: Sequence[Entity],
    *,
    type_map: Optional[Callable[[str], Optional[str]]] = None,
    typed: bool = False,
) -> PRF:
    """Precisión / cobertura de entidades para un documento.

    ``typed=True`` exige además que el tipo predicho, pasado por ``type_map``, sea el
    tipo del gold. Sin ``type_map`` se compara el tipo normalizado tal cual.
    """
    index = _mention_index(gold)
    gold_type = {e.id: (e.type or "") for e in gold}

    def ptype(raw: str) -> str:
        mapped = type_map(raw) if type_map else raw
        return (mapped or "").strip().upper()

    seen: Dict[str, Set[str]] = {}  # nombre normalizado -> tipos predichos
    for ent in predicted:
        key = normalize_mention(ent.name)
        if key:
            seen.setdefault(key, set()).add(ptype(ent.type or ""))

    hit_gold: Set[str] = set()
    tp_pred = 0
    for key, types in seen.items():
        ids = index.get(key, set())
        if typed:
            ids = {i for i in ids if gold_type[i].upper() in types}
        if ids:
            tp_pred += 1
            hit_gold |= ids
    return PRF(tp_pred=tp_pred, n_pred=len(seen), tp_gold=len(hit_gold), n_gold=len(gold))


def _relation_endpoint_names(rel: Relation, by_id: Mapping[str, str]) -> Tuple[str, str]:
    head = rel.source_entity_name or by_id.get(rel.source_entity_id, rel.source_entity_id)
    tail = rel.target_entity_name or by_id.get(rel.target_entity_id, rel.target_entity_id)
    return head or "", tail or ""


def _evidence_matches(evidence: str, gold_sentences: Iterable[str], *, min_overlap: float) -> bool:
    ev = normalize_mention(evidence)
    if not ev:
        return False
    ev_tokens = set(ev.split())
    for sent in gold_sentences:
        s = normalize_mention(sent)
        if not s:
            continue
        if ev in s or s in ev:
            return True
        if ev_tokens and len(ev_tokens & set(s.split())) / len(ev_tokens) >= min_overlap:
            return True
    return False


def relation_prf(
    doc: GoldDocument,
    predicted_relations: Sequence[Relation],
    predicted_entities: Sequence[Entity] = (),
    *,
    typed: bool = True,
    directed: bool = True,
    relation_type_map: Optional[Callable[[str], Optional[str]]] = None,
    evidence_getter: EvidenceGetter = default_evidence_getter,
    evidence_min_overlap: float = 0.6,
) -> Tuple[PRF, EvidenceStats]:
    """Precisión / cobertura de relaciones de un documento, y el anclaje de su evidencia.

    Cada extremo predicho se resuelve a los clusters gold cuyas menciones coinciden. Una
    relación predicha es correcta si existe una relación gold con cabeza y cola entre
    esos clusters y (con ``typed``) el mismo tipo normalizado. ``relation_type_map``
    traduce el tipo predicho antes de comparar (p. ej. un id de Wikidata a su nombre).
    ``directed=False`` ignora la dirección (útil para pares sin tipo: la co-ocurrencia es
    simétrica).
    """
    index = _mention_index(doc.entities)
    by_id = {e.id: e.name for e in predicted_entities}
    gold_by_key: Dict[Tuple[str, str, str], GoldRelation] = {}
    for g in doc.relations:
        gtype = normalize_relation_type(g.type) if typed else ""
        h_id, t_id = (g.head, g.tail) if directed else tuple(sorted((g.head, g.tail)))
        gold_by_key.setdefault((h_id, t_id, gtype), g)

    text_norm = normalize_mention(doc.text)
    stats = EvidenceStats()
    seen: Dict[Tuple[str, str, str], Optional[str]] = {}
    for rel in predicted_relations:
        h, t = _relation_endpoint_names(rel, by_id)
        rtype = rel.relation_type or ""
        if relation_type_map:
            rtype = relation_type_map(rtype) or rtype
        hn, tn = normalize_mention(h), normalize_mention(t)
        if not directed:
            hn, tn = sorted((hn, tn))
        key = (hn, tn, normalize_relation_type(rtype) if typed else "")
        if not key[0] or not key[1]:
            continue
        if key not in seen or (seen[key] is None and evidence_getter(rel)):
            seen[key] = evidence_getter(rel)

    hit_gold: Set[Tuple[str, str, str]] = set()
    tp_pred = 0
    for (h, t, rtype), evidence in seen.items():
        stats.n_pred += 1
        if evidence:
            stats.with_evidence += 1
            if normalize_mention(evidence) in text_norm:
                stats.grounded += 1
        candidates = {
            (hid, tid) if directed else tuple(sorted((hid, tid)))
            for hid in index.get(h, ()) for tid in index.get(t, ())
        }
        matches = sorted({(a, b, rtype) for a, b in candidates if (a, b, rtype) in gold_by_key})
        if not matches:
            continue
        tp_pred += 1
        hit_gold.update(matches)
        with_gold_evidence = [gold_by_key[k] for k in matches if gold_by_key[k].evidence]
        if with_gold_evidence:
            stats.tp_scored += 1
            if evidence and any(
                _evidence_matches(evidence, g.evidence, min_overlap=evidence_min_overlap)
                for g in with_gold_evidence
            ):
                stats.tp_supported += 1

    prf = PRF(tp_pred=tp_pred, n_pred=len(seen), tp_gold=len(hit_gold), n_gold=len(gold_by_key))
    return prf, stats


@dataclass
class ExtractionScore:
    """Resultado agregado (micro) sobre varios documentos."""

    entities: PRF = field(default_factory=PRF)
    entities_typed: PRF = field(default_factory=PRF)
    relations: PRF = field(default_factory=PRF)
    relation_pairs: PRF = field(default_factory=PRF)
    evidence: EvidenceStats = field(default_factory=EvidenceStats)
    n_docs: int = 0

    def as_dict(self) -> Dict[str, object]:
        return {
            "n_docs": self.n_docs,
            "entities": self.entities.as_dict(),
            "entities_typed": self.entities_typed.as_dict(),
            "relations_typed": self.relations.as_dict(),
            "relation_pairs_untyped": self.relation_pairs.as_dict(),
            "evidence": self.evidence.as_dict(),
        }


def score_document(
    doc: GoldDocument,
    entities: Sequence[Entity],
    relations: Sequence[Relation],
    *,
    entity_type_map: Optional[Callable[[str], Optional[str]]] = None,
    relation_type_map: Optional[Callable[[str], Optional[str]]] = None,
    evidence_getter: EvidenceGetter = default_evidence_getter,
) -> ExtractionScore:
    """Las cuatro familias de métricas para un documento."""
    rel_prf, ev = relation_prf(
        doc, relations, entities, typed=True,
        relation_type_map=relation_type_map, evidence_getter=evidence_getter,
    )
    pair_prf, _ = relation_prf(
        doc, relations, entities, typed=False, directed=False, evidence_getter=evidence_getter
    )
    return ExtractionScore(
        entities=entity_prf(doc.entities, entities),
        entities_typed=entity_prf(doc.entities, entities, type_map=entity_type_map, typed=True),
        relations=rel_prf,
        relation_pairs=pair_prf,
        evidence=ev,
        n_docs=1,
    )


def aggregate_scores(scores: Iterable[ExtractionScore]) -> ExtractionScore:
    """Suma micro de varios ``ExtractionScore``."""
    total = ExtractionScore()
    for s in scores:
        total.entities.add(s.entities)
        total.entities_typed.add(s.entities_typed)
        total.relations.add(s.relations)
        total.relation_pairs.add(s.relation_pairs)
        total.evidence.add(s.evidence)
        total.n_docs += s.n_docs
    return total


def restrict_gold(doc: GoldDocument, keep_entity: Callable[[GoldEntity], bool]) -> GoldDocument:
    """Vista del gold que conserva solo las entidades que cumplen ``keep_entity`` y las
    relaciones entre ellas (p. ej. para excluir las entidades puramente numéricas que un
    extractor descarta por diseño)."""
    kept = [e for e in doc.entities if keep_entity(e)]
    ids = {e.id for e in kept}
    return GoldDocument(
        doc_id=doc.doc_id,
        text=doc.text,
        entities=kept,
        relations=[r for r in doc.relations if r.head in ids and r.tail in ids],
        sentences=doc.sentences,
        title=doc.title,
    )


@dataclass
class ExtractionRun:
    """Resultado de correr un ``InferenceService`` sobre documentos gold."""

    method: str
    score: ExtractionScore
    seconds: float
    docs_ok: int
    docs_failed: int
    per_doc: List[Dict[str, object]] = field(default_factory=list)
    views: Dict[str, ExtractionScore] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, object]:
        n = self.docs_ok or 1
        return {
            "method": self.method,
            "seconds": round(self.seconds, 2),
            "seconds_per_doc": round(self.seconds / n, 4),
            "docs_ok": self.docs_ok,
            "docs_failed": self.docs_failed,
            **self.score.as_dict(),
            "views": {name: sc.as_dict() for name, sc in self.views.items()},
        }


def run_extraction_eval(
    service: "object",
    docs: Sequence[GoldDocument],
    to_chunk: Callable[[GoldDocument], "object"],
    *,
    method: str,
    entity_type_map: Optional[Callable[[str], Optional[str]]] = None,
    relation_type_map: Optional[Callable[[str], Optional[str]]] = None,
    evidence_getter: EvidenceGetter = default_evidence_getter,
    progress: bool = True,
    views: Optional[Mapping[str, Callable[[GoldDocument], GoldDocument]]] = None,
    keep_predictions: bool = False,
) -> ExtractionRun:
    """Corre ``service.extract_entities`` / ``extract_relations`` sobre cada documento
    (convertido a chunk con ``to_chunk``) y agrega las métricas. No escribe en Neo4j.

    Un documento que falla se cuenta en ``docs_failed`` y puntúa como extracción vacía,
    para no inflar las métricas descartando los casos difíciles.

    ``views`` puntúa las mismas predicciones contra variantes del gold (nombre → función
    que transforma el documento, p. ej. con ``restrict_gold``).
    ``keep_predictions=True`` guarda en ``per_doc`` las entidades y relaciones extraídas,
    para volver a puntuar sin volver a correr el extractor.
    """
    import logging
    import time

    if service is None:
        raise ValueError(
            f"run_extraction_eval({method!r}): el servicio es None; la fábrica no pudo "
            "construirlo (revisa el aviso de create_inference_service: extra o modelo faltante)."
        )
    log = logging.getLogger(__name__)
    iterator: Iterable[GoldDocument] = docs
    if progress:
        try:
            from tqdm.auto import tqdm

            iterator = tqdm(docs, desc=method, unit="doc")
        except ImportError:  # pragma: no cover
            pass

    scores: List[ExtractionScore] = []
    view_scores: Dict[str, List[ExtractionScore]] = {name: [] for name in (views or {})}
    per_doc: List[Dict[str, object]] = []
    ok = failed = 0
    t0 = time.perf_counter()
    for doc in iterator:
        chunk = to_chunk(doc)
        t_doc = time.perf_counter()
        error: Optional[str] = None
        try:
            entities = service.extract_entities(chunk)  # type: ignore[attr-defined]
            relations = service.extract_relations(chunk, entities)  # type: ignore[attr-defined]
            ok += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] %s falló: %s", method, doc.doc_id, exc)
            entities, relations = [], []
            failed += 1
            error = f"{type(exc).__name__}: {exc}"
        names_by_id = {e.id: e.name for e in entities}
        s = score_document(
            doc, entities, relations,
            entity_type_map=entity_type_map, relation_type_map=relation_type_map,
            evidence_getter=evidence_getter,
        )
        scores.append(s)
        for name, view in (views or {}).items():
            view_scores[name].append(score_document(
                view(doc), entities, relations,
                entity_type_map=entity_type_map, relation_type_map=relation_type_map,
                evidence_getter=evidence_getter,
            ))
        per_doc.append({
            "doc_id": doc.doc_id,
            "seconds": round(time.perf_counter() - t_doc, 4),
            "n_entities": len(entities),
            "n_relations": len(relations),
            "relations_tp": s.relations.tp_pred,
            **({"error": error} if error else {}),
            **({"predictions": {
                "entities": [
                    {"name": e.name, "type": e.type, "score": e.quality_score} for e in entities
                ],
                "relations": [
                    {
                        "head": head,
                        "tail": tail,
                        "type": r.relation_type,
                        "confidence": r.confidence,
                        "evidence": evidence_getter(r),
                    }
                    for r in relations
                    for head, tail in [_relation_endpoint_names(r, names_by_id)]
                ],
            }} if keep_predictions else {}),
        })
    return ExtractionRun(
        method=method,
        score=aggregate_scores(scores),
        seconds=time.perf_counter() - t0,
        docs_ok=ok,
        docs_failed=failed,
        per_doc=per_doc,
        views={name: aggregate_scores(v) for name, v in view_scores.items()},
    )
