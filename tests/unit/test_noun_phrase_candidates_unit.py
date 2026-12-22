"""NounPhraseCandidateService: frases nominales como candidatas del modo hybrid."""

import pytest

from ungraph.domain.entities.chunk import Chunk


@pytest.fixture(scope="module")
def service():
    spacy = pytest.importorskip("spacy")
    try:
        nlp = spacy.load("es_core_news_sm", disable=["ner"])
    except OSError:
        pytest.skip("modelo es_core_news_sm no instalado")
    from ungraph.infrastructure.services.noun_phrase_candidate_service import (
        NounPhraseCandidateService,
    )

    return NounPhraseCandidateService(model_name="es_core_news_sm", nlp=nlp)


def test_noun_phrases_keep_short_and_extended_forms(service):
    text = "La métrica de información de Fisher se usa en el aprendizaje automático."
    phrases = {p.lower() for p in service.candidate_phrases(text)}
    assert "métrica de información de fisher" in phrases
    assert any(p.startswith("métrica") and "fisher" not in p for p in phrases)
    assert not any(p.startswith("la ") for p in phrases)  # sin determinante inicial


def test_entities_are_low_confidence_concepts(service):
    chunk = Chunk(
        id="c1",
        page_content="El entorno de desarrollo integrado facilita el trabajo.",
        metadata={},
    )
    ents = service.extract_entities(chunk)
    assert ents and all(e.type == "CONCEPT" and e.quality_score == 0.3 for e in ents)
    assert (
        service.extract_relations(chunk, ents) == []
        and service.infer_facts(chunk, ents) == []
    )
