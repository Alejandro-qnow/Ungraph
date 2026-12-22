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
    ):
        """
        Inicializa el servicio de inferencia con GLiNER.

        Args:
            model_name: Checkpoint de GLiNER a cargar desde HuggingFace Hub.
            labels: Tipos de entidad a buscar (zero-shot). Si None, usa
                ``DEFAULT_LABELS`` (genéricos, equivalentes a spaCy).
            threshold: Umbral de confianza de predicción (0.0-1.0).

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

        predictions = self.model.predict_entities(
            text_for_ner, self.labels, threshold=self.threshold
        )

        entities_dict: Dict[Tuple[str, str], Entity] = {}

        for pred in predictions:
            span_text = pred["text"].strip()
            if is_low_value_entity_name(span_text):
                continue
            entity_type = pred["label"].upper()

            key = (span_text, entity_type)

            if key not in entities_dict:
                entity_id = f"entity_{uuid.uuid4().hex[:8]}"
                entity = Entity(
                    id=entity_id,
                    name=span_text,
                    type=entity_type,
                    mentions=[chunk.id],
                    extraction_method="gliner",
                )
                entities_dict[key] = entity
            else:
                entities_dict[key].add_mention(chunk.id)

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
