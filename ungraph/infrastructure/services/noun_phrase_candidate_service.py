"""
Implementación: NounPhraseCandidateService

Candidatas de entidad a partir de frases nominales (``noun_chunks`` de spaCy), pensadas
para el modo ``hybrid``: el escalón de relaciones trabaja en mundo cerrado sobre las
entidades candidatas, así que una entidad que nadie propuso no puede entrar en ninguna
relación. Los extractores de entidades con nombre (spaCy NER, GLiNER) no proponen
conceptos comunes ("lenguaje de marcado", "entorno de desarrollo integrado") y suelen
partir nombres compuestos ("métrica de información de Fisher").

Además de cada frase nominal (sin el determinante inicial), agrega su extensión con las
frases que la siguen unidas por un conector (``de``/``del`` en español, ``of`` en inglés),
de modo que conviven la forma corta y la larga y el extractor de relaciones elige.

No hace NER: sus entidades llevan tipo ``CONCEPT`` y una confianza baja fija; en el modo
hybrid conviene ponerlo después de los extractores de nombres, que dan el tipo.

.. warning:: Experimental.
"""

from __future__ import annotations

import uuid
from typing import Dict, List, Optional, Sequence

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.relation import Relation
from ungraph.domain.services.inference_service import InferenceService

DEFAULT_CONNECTORS = {"es": ("de", "del"), "en": ("of",)}
_LEADING_POS = {"DET", "PRON", "CCONJ", "SCONJ", "ADP"}
_BREAKS = {",", ";", ":", "(", ")", "[", "]", "\"", "«", "»"}
_CLAUSE_WORDS = {"que", "quien", "quienes", "cual", "cuyo", "cuya", "which", "who", "that"}


class NounPhraseCandidateService(InferenceService):
    def __init__(
        self,
        model_name: str = "es_core_news_sm",
        connectors: Optional[Sequence[str]] = None,
        max_extension: int = 2,
        max_tokens: int = 8,
        quality_score: float = 0.3,
        nlp=None,
    ) -> None:
        if nlp is None:
            import spacy

            nlp = spacy.load(model_name, disable=["ner"])
        self.nlp = nlp
        lang = model_name.split("_", 1)[0]
        self.connectors = {c.lower() for c in (connectors or DEFAULT_CONNECTORS.get(lang, ()))}
        self.max_extension = max_extension
        self.max_tokens = max_tokens
        self.quality_score = quality_score

    def candidate_phrases(self, text: str) -> List[str]:
        doc = self.nlp(text)
        chunks = list(doc.noun_chunks)
        out: Dict[str, None] = {}

        def start_of(chunk) -> int:
            i = chunk.start
            while i < chunk.end - 1 and (doc[i].pos_ in _LEADING_POS or doc[i].is_punct):
                i += 1
            return i

        def clean_span(start: int, end: int) -> bool:
            span = doc[start:end]
            if len(span) > self.max_tokens or not any(t.is_alpha for t in span):
                return False
            if span[0].pos_ == "PRON" or span[0].is_punct:
                return False
            return not any(t.text in _BREAKS or t.lower_ in _CLAUSE_WORDS for t in span)

        for k, chunk in enumerate(chunks):
            start = start_of(chunk)
            if not clean_span(start, chunk.end):
                continue
            out[doc[start : chunk.end].text] = None
            end = chunk.end
            for nxt in chunks[k + 1 : k + 1 + self.max_extension]:
                gap = doc[end : nxt.start]
                if not (len(gap) == 1 and gap[0].lower_ in self.connectors):
                    break
                if not clean_span(start, nxt.end):
                    break
                end = nxt.end
                out[doc[start:end].text] = None
        return [p for p in out if len(p) > 1]

    def extract_entities(self, chunk: Chunk) -> List[Entity]:
        if not chunk or not chunk.page_content:
            raise ValueError("Chunk cannot be empty")
        return [
            Entity(
                id=f"entity_{uuid.uuid4().hex[:8]}",
                name=phrase,
                type="CONCEPT",
                mentions=[chunk.id],
                extraction_method="noun_phrase",
                quality_score=self.quality_score,
            )
            for phrase in self.candidate_phrases(chunk.page_content)
        ]

    def extract_relations(self, chunk: Chunk, entities: List[Entity]) -> List[Relation]:
        return []

    def infer_facts(self, chunk: Chunk, entities: Optional[List[Entity]] = None) -> List[Fact]:
        return []
