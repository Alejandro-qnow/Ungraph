"""
Implementación: GlinerInferenceService

Implementa InferenceService usando GLiNER (NER zero-shot, bidirectional
transformer encoder) para extracción de entidades de tipos arbitrarios
declarados en tiempo de ejecución (``labels``), sin reentrenar ni depender
de un esquema fijo como spaCy.

Posición en la taxonomía de familias de inferencia (ver
``docs/concepts/inference-slot.md``):

- ``ner`` (spaCy): tipos de entidad **fijos** (PERSON, ORG, LOC, ...), rápido,
  determinista, sin coste de API.
- ``llm``: tipos de entidad **arbitrarios** + relaciones semánticas complejas,
  flexible pero caro (latencia/coste de API) y no determinista.
- ``gliner`` (esta clase): tipos de entidad **arbitrarios** declarados por
  ``labels`` (igual que LLM), pero con un encoder local (sin llamadas de red),
  más barato y más determinista que LLM. No extrae relaciones semánticas
  tipadas -- igual que spaCy, genera ``CO_OCCURS_WITH`` por coocurrencia.

Cuándo usar ``gliner`` en vez de ``ner``: cuando el dominio necesita tipos de
entidad que spaCy no reconoce out-of-the-box (ej. "QUANTUM_GATE", "CVE",
"REACTION_CONDITION") y no se justifica el coste/latencia de ``llm``.

Cuándo usar ``gliner`` en vez de ``llm``: cuando solo se necesitan entidades
(no relaciones semánticas tipadas) y se quiere una extracción local y
determinista, comparable entre familias.

Referencia: https://graphrag.com/reference/preparation/ner/ (sección GLiNER).
"""

import logging
import re
import uuid
from typing import Dict, List, Optional, Set, Tuple

from ungraph.domain.services.inference_service import InferenceService
from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.relation import Relation
from ungraph.domain.value_objects.entity_quality import is_low_value_entity_name
from ungraph.domain.value_objects.relation_types import CO_OCCURS_WITH_RELATION_TYPE
from ungraph.infrastructure.services.spacy_inference_service import (
    _normalize_markdown_for_ner,
)

logger = logging.getLogger(__name__)

try:
    from gliner import GLiNER
    GLINER_AVAILABLE = True
except ImportError:
    GLINER_AVAILABLE = False

DEFAULT_GLINER_MODEL = "urchade/gliner_medium-v2.1"

# GLiNER trunca cada entrada a ``max_len`` tokens (384 en los checkpoints v2.1) y rinde
# mejor con contextos cortos: el texto se parte en ventanas de oraciones completas.
DEFAULT_WINDOW_WORDS = 64

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'“‘(\[]?[A-ZÁÉÍÓÚÑÜ0-9])|\n{2,}")


def split_into_windows(text: str, max_words: int) -> List[str]:
    """Parte ``text`` en ventanas de oraciones completas de hasta ``max_words`` palabras.

    Una oración más larga que ``max_words`` se corta por palabras. ``max_words <= 0``
    devuelve el texto entero en una sola ventana.
    """
    text = (text or "").strip()
    if not text:
        return []
    if max_words <= 0:
        return [text]
    windows: List[str] = []
    current: List[str] = []
    count = 0
    for sentence in (s.strip() for s in _SENTENCE_END.split(text)):
        if not sentence:
            continue
        words = sentence.split()
        while len(words) > max_words:
            if current:
                windows.append(" ".join(current))
                current, count = [], 0
            windows.append(" ".join(words[:max_words]))
            words = words[max_words:]
        if current and count + len(words) > max_words:
            windows.append(" ".join(current))
            current, count = [], 0
        current.append(" ".join(words))
        count += len(words)
    if current:
        windows.append(" ".join(current))
    return windows

DEFAULT_LABELS: List[str] = [
    "person",
    "organization",
    "location",
    "date",
    "product",
    "event",
    "concept",
]


class GlinerInferenceService(InferenceService):
    """
    Implementación de InferenceService usando GLiNER (NER zero-shot).

    - Extrae entidades de los tipos declarados en ``labels`` (configurable
      por dominio; no requiere reentrenar el modelo).
    - Genera relaciones ``CO_OCCURS_WITH`` por coocurrencia en el mismo
      chunk -- mismo contrato estructural que ``SpacyInferenceService``.
    - Genera facts simples: ``(chunk_id, "MENTIONS", entity_name)``.

    Ejemplo:
        service = GlinerInferenceService(labels=["person", "organization", "cve"])
        facts = service.infer_facts(chunk)
    """

    def __init__(
        self,
        model_name: str = DEFAULT_GLINER_MODEL,
        labels: Optional[List[str]] = None,
        threshold: float = 0.5,
        window_words: int = DEFAULT_WINDOW_WORDS,
    ):
        """
        Inicializa el servicio de inferencia con GLiNER.

        Args:
            model_name: Checkpoint de GLiNER a cargar desde HuggingFace Hub.
            labels: Tipos de entidad a buscar (zero-shot). Si None, usa
                ``DEFAULT_LABELS`` (genéricos, equivalentes a spaCy).
            threshold: Umbral de confianza de predicción (0.0-1.0).
            window_words: Tamaño máximo (en palabras) de cada ventana de oraciones que
                se pasa al modelo. ``0`` pasa el chunk entero (se trunca a ``max_len``).

        Raises:
            ImportError: Si el paquete ``gliner`` no está instalado.
        """
        if not GLINER_AVAILABLE:
            raise ImportError(
                "gliner no está instalado. Instala con: pip install ungraph[infer-gliner]"
            )

        self.model_name = model_name
        self.labels = labels or list(DEFAULT_LABELS)
        self.threshold = threshold
        self.window_words = window_words

        logger.info(f"Loading GLiNER model: {model_name}")
        self.model = GLiNER.from_pretrained(model_name)
        logger.info("GLiNER model loaded successfully")

    def extract_entities(self, chunk: Chunk) -> List[Entity]:
        """
        Extrae entidades del chunk usando GLiNER (zero-shot, ``self.labels``).

        Args:
            chunk: Chunk de texto del cual extraer entidades

        Returns:
            Lista de entidades Entity extraídas

        Raises:
            ValueError: Si el chunk es inválido
        """
        if not chunk or not chunk.page_content:
            raise ValueError("Chunk cannot be empty")

        logger.debug(f"Extracting entities from chunk: {chunk.id}")

        plain = _normalize_markdown_for_ner(chunk.page_content)
        text_for_ner = plain if plain.strip() else chunk.page_content

        predictions = [
            pred
            for window in split_into_windows(text_for_ner, self.window_words)
            for pred in self.model.predict_entities(window, self.labels, threshold=self.threshold)
        ]

        entities_dict: Dict[Tuple[str, str], Entity] = {}

        for pred in predictions:
            span_text = pred["text"].strip()
            if is_low_value_entity_name(span_text):
                continue
            entity_type = pred["label"].upper()
            score = pred.get("score")
            score = round(float(score), 4) if score is not None else None

            key = (span_text, entity_type)

            if key not in entities_dict:
                entity_id = f"entity_{uuid.uuid4().hex[:8]}"
                entity = Entity(
                    id=entity_id,
                    name=span_text,
                    type=entity_type,
                    mentions=[chunk.id],
                    extraction_method="gliner",
                    # confianza del modelo (máxima entre las menciones del chunk)
                    quality_score=score,
                )
                entities_dict[key] = entity
            else:
                existing = entities_dict[key]
                existing.add_mention(chunk.id)
                if score is not None and (existing.quality_score or 0.0) < score:
                    existing.quality_score = score

        entities = list(entities_dict.values())
        logger.debug(f"Extracted {len(entities)} entities from chunk {chunk.id}")

        return entities

    def extract_relations(self, chunk: Chunk, entities: List[Entity]) -> List[Relation]:
        """
        Extrae relaciones de coocurrencia entre entidades del chunk.

        GLiNER no produce relaciones semánticas tipadas -- igual que spaCy,
        esto genera ``CO_OCCURS_WITH`` (señal de proximidad textual, no una
        afirmación verificable; ver ``relation_types.py``).

        Args:
            chunk: Chunk de texto
            entities: Lista de entidades previamente extraídas

        Returns:
            Lista de relaciones Relation extraídas
        """
        if not entities:
            return []

        logger.debug(f"Extracting relations from {len(entities)} entities in chunk {chunk.id}")

        relations = []
        seen_pairs: Set[Tuple[str, str]] = set()

        for i, source_entity in enumerate(entities):
            for target_entity in entities[i + 1:]:
                a, b = sorted((source_entity.name, target_entity.name))
                pair_key = (a, b)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                relation_id = f"rel_{uuid.uuid4().hex[:8]}"
                relation = Relation(
                    id=relation_id,
                    source_entity_id=source_entity.id,
                    target_entity_id=target_entity.id,
                    relation_type=CO_OCCURS_WITH_RELATION_TYPE,
                    confidence=0.7,
                    provenance_ref=chunk.id,
                    extraction_method="gliner",
                    source_entity_name=source_entity.name,
                    target_entity_name=target_entity.name,
                )
                relations.append(relation)

        logger.debug(f"Extracted {len(relations)} relations from chunk {chunk.id}")

        return relations

    def infer_facts(self, chunk: Chunk, entities: Optional[List[Entity]] = None) -> List[Fact]:
        """
        Genera facts estructurados desde el chunk usando GLiNER.

        Genera facts del tipo: (chunk_id, "MENTIONS", entity_name).

        Args:
            chunk: Chunk de texto del cual inferir facts
            entities: Si se pasa, reutiliza estas entidades (evita segunda pasada GLiNER).

        Returns:
            Lista de facts Fact con subject, predicate, object, confidence y provenance

        Raises:
            ValueError: Si el chunk es inválido
        """
        if not chunk or not chunk.page_content:
            raise ValueError("Chunk cannot be empty")

        logger.debug(f"Inferring facts from chunk: {chunk.id}")

        ent_list = entities if entities is not None else self.extract_entities(chunk)

        facts = []
        for entity in ent_list:
            fact_id = f"fact_{uuid.uuid4().hex[:8]}"
            fact = Fact(
                id=fact_id,
                subject=chunk.id,
                predicate="MENTIONS",
                object=entity.name,
                confidence=0.75,
                provenance_ref=chunk.id,
                object_entity_type=entity.type,
            )
            facts.append(fact)

        logger.info(f"Inferred {len(facts)} facts from chunk {chunk.id}")

        return facts
