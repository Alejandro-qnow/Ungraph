"""Unit: modo hybrid (unión de entidades, router, extracción diferida y verificación)
y la cola JSONL de tareas de relaciones. Sin modelos ni red."""

from __future__ import annotations

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.services.inference_service import InferenceService
from ungraph.infrastructure.services.hybrid_inference_service import (
    CURATED,
    EXTRACTED,
    INVALID,
    CallableRelationExtractor,
    DeferredRelationExtractor,
    HybridInferenceService,
    verify_relations,
)
from ungraph.infrastructure.services.relation_task_queue import (
    CandidateEntity,
    JsonlRelationTaskQueue,
    RelationSchema,
    RelationSubmission,
    SubmittedRelation,
    parse_submitted_relations,
)

TEXT = "Ada Lovelace was born in London. She worked with Charles Babbage."
SCHEMA = RelationSchema("s1", ("place of birth", "COLLABORATOR"))


class FakeExtractor(InferenceService):
    def __init__(self, ents):
        self.ents = ents

    def extract_entities(self, chunk):
        return [
            Entity(id=f"{n}-{t}", name=n, type=t, mentions=[chunk.id], quality_score=s)
            for n, t, s in self.ents
        ]

    def extract_relations(self, chunk, entities):
        return []

    def infer_facts(self, chunk, entities=None):
        return []


def _chunk(text=TEXT):
    return Chunk(id="c1", page_content=text, metadata={})


def _cands(*names):
    return [CandidateEntity(n, "X") for n in names]


def test_verify_states():
    rels = [
        SubmittedRelation(
            "Ada Lovelace",
            "PLACE_OF_BIRTH",
            "London",
            "Ada Lovelace was born in London.",
        ),
        SubmittedRelation(
            "Ada Lovelace",
            "collaborator",
            "Charles Babbage",
            "She worked with Charles Babbage",
        ),
        SubmittedRelation("Ada Lovelace", "collaborator", "Charles Babbage", ""),
        SubmittedRelation(
            "Ada Lovelace", "employer", "London", "Ada Lovelace was born in London."
        ),
        SubmittedRelation("Ada Lovelace", "place of birth", "Paris", "born in Paris"),
        SubmittedRelation(
            "Ada Lovelace", "place of birth", "London", "Ada was born in Paris"
        ),
        SubmittedRelation(
            "Ada Lovelace",
            "collaborator",
            "Charles Babbage",
            "Ada Lovelace was born in London ... She worked with Charles Babbage",
        ),
    ]
    out = verify_relations(
        TEXT, _cands("Ada Lovelace", "London", "Charles Babbage"), rels, SCHEMA
    )
    assert [v.state for v in out] == [
        CURATED,
        EXTRACTED,
        EXTRACTED,
        INVALID,
        INVALID,
        INVALID,
        CURATED,
    ]
    assert out[1].reasons == (
        "extremo ausente de la evidencia",
    )  # "She" = correferencia
    assert out[2].reasons == ("sin evidencia",)


def test_entity_union_first_type_wins_and_max_score():
    svc = HybridInferenceService(
        [
            FakeExtractor(
                [("Ada Lovelace", "person", 0.6), ("London", "location", 0.9)]
            ),
            FakeExtractor(
                [("Ada  Lovelace", "PERSON", 0.95), ("Charles Babbage", "PERSON", None)]
            ),
        ]
    )
    ents = {e.name: e for e in svc.extract_entities(_chunk())}
    assert set(ents) == {"Ada Lovelace", "London", "Charles Babbage"}
    assert (
        ents["Ada Lovelace"].type == "person"
        and ents["Ada Lovelace"].quality_score == 0.95
    )


def test_router_and_synchronous_extractor():
    calls = []

    def fn(task, schema):
        calls.append(task)
        return [
            SubmittedRelation(
                "Ada Lovelace",
                "place of birth",
                "London",
                "Ada Lovelace was born in London.",
                0.9,
            )
        ]

    one = FakeExtractor([("Ada Lovelace", "person", 0.9)])
    svc = HybridInferenceService([one], CallableRelationExtractor(fn), SCHEMA)
    assert (
        svc.extract_relations(_chunk(), svc.extract_entities(_chunk())) == []
    )  # 1 entidad: no escala
    two = FakeExtractor([("Ada Lovelace", "person", 0.9), ("London", "location", 0.8)])
    svc = HybridInferenceService([two], CallableRelationExtractor(fn), SCHEMA)
    [rel] = svc.extract_relations(_chunk(), svc.extract_entities(_chunk()))
    assert rel.curation_state == CURATED and rel.evidence and rel.confidence == 0.9
    assert (
        rel.source_entity_name == "Ada Lovelace" and rel.target_entity_name == "London"
    )
    assert len(calls) == 1 and [e.name for e in calls[0].entities] == [
        "Ada Lovelace",
        "London",
    ]
    assert svc.stats == {"chunks": 1, "escalated": 1, "deferred": 0}


def test_deferred_roundtrip_through_jsonl_queue(tmp_path):
    queue = JsonlRelationTaskQueue(tmp_path / "q")
    queue.register_schema(SCHEMA)
    extractor = DeferredRelationExtractor(queue)
    svc = HybridInferenceService(
        [FakeExtractor([("Ada Lovelace", "person", 0.9), ("London", "location", 0.8)])],
        extractor,
        SCHEMA,
    )
    chunk = _chunk()
    ents = svc.extract_entities(chunk)
    assert svc.extract_relations(chunk, ents) == []
    assert svc.stats["deferred"] == 1

    # otro proceso (el agente) ve la misma cola
    other = JsonlRelationTaskQueue(tmp_path / "q")
    [task] = other.list_pending()
    assert other.get_schema(task.schema_id).relation_types == SCHEMA.relation_types
    assert task.text == TEXT and [c.name for c in task.entities] == [
        "Ada Lovelace",
        "London",
    ]
    subs = parse_submitted_relations(
        [
            {
                "head": "Ada Lovelace",
                "type": "place of birth",
                "tail": "London",
                "evidence": "Ada Lovelace was born in London.",
                "confidence": 0.8,
            }
        ]
    )
    other.submit(RelationSubmission(task.task_id, subs, agent="test"))
    assert other.list_pending() == [] and other.stats() == {
        "tasks": 1,
        "done": 1,
        "pending": 0,
    }

    sub = queue.get_submission(extractor.enqueued["c1"])
    [rel] = svc.relations_from_submission(chunk, ents, sub.relations)
    assert rel.curation_state == CURATED and rel.relation_type == "place of birth"


def test_queue_rejects_bad_input(tmp_path):
    queue = JsonlRelationTaskQueue(tmp_path)
    with pytest.raises(KeyError):
        queue.get_schema("nope")
    with pytest.raises(KeyError):
        queue.submit(RelationSubmission("rt_missing", []))
    with pytest.raises(ValueError):
        parse_submitted_relations([{"head": "A", "type": "", "tail": "B"}])
    with pytest.raises(ValueError):
        parse_submitted_relations(
            [{"head": "A", "type": "t", "tail": "B", "confidence": 2}]
        )


def test_invalid_kept_only_on_request():
    def fn(task, schema):
        return [
            SubmittedRelation(
                "Ada Lovelace", "employer", "London", "Ada Lovelace was born in London."
            )
        ]

    ents = FakeExtractor([("Ada Lovelace", "person", 0.9), ("London", "location", 0.8)])
    svc = HybridInferenceService([ents], CallableRelationExtractor(fn), SCHEMA)
    assert svc.extract_relations(_chunk(), svc.extract_entities(_chunk())) == []
    svc = HybridInferenceService(
        [ents], CallableRelationExtractor(fn), SCHEMA, keep_invalid=True
    )
    [rel] = svc.extract_relations(_chunk(), svc.extract_entities(_chunk()))
    assert rel.curation_state == INVALID


def test_inverse_and_symmetric_completion():
    schema = RelationSchema(
        "inv",
        ("part of", "has part", "sibling", "place of birth"),
        inverses={"part of": "has part", "sibling": "sibling"},
    )
    text = "Ada Lovelace and her brother Byron were part of London society."

    def fn(task, s):
        return [
            SubmittedRelation(
                "Ada Lovelace",
                "part of",
                "London",
                "Ada Lovelace and her brother Byron were part of London society.",
            ),
            SubmittedRelation(
                "Ada Lovelace", "sibling", "Byron", "Ada Lovelace and her brother Byron"
            ),
            SubmittedRelation(
                "Byron", "sibling", "Ada Lovelace", "Ada Lovelace and her brother Byron"
            ),
            SubmittedRelation("Ada Lovelace", "has part", "London", "not in the text"),
        ]

    ents = FakeExtractor(
        [
            ("Ada Lovelace", "person", 0.9),
            ("London", "location", 0.8),
            ("Byron", "person", 0.7),
        ]
    )
    svc = HybridInferenceService([ents], CallableRelationExtractor(fn), schema)
    chunk = _chunk(text)
    rels = svc.extract_relations(chunk, svc.extract_entities(chunk))
    triples = {
        (r.source_entity_name, r.relation_type, r.target_entity_name, r.curation_state)
        for r in rels
    }
    assert triples == {
        ("Ada Lovelace", "part of", "London", CURATED),
        (
            "London",
            "has part",
            "Ada Lovelace",
            CURATED,
        ),  # inversa de una relación válida
        ("Ada Lovelace", "sibling", "Byron", CURATED),
        ("Byron", "sibling", "Ada Lovelace", CURATED),  # ya enviada: no se duplica
    }
    plain = HybridInferenceService(
        [ents], CallableRelationExtractor(fn), schema, complete_inverse_relations=False
    )
    assert len(plain.extract_relations(chunk, plain.extract_entities(chunk))) == 3


def test_chain_rules_transitive_and_propagation():
    schema = RelationSchema(
        "geo",
        ("located in", "contains", "country"),
        inverses={"located in": "contains"},
        chains=(
            ("located in", "located in", "located in"),
            ("located in", "country", "country"),
        ),
    )
    text = "Westmere is in Guilderland. Guilderland is in Albany County. Albany County is in the United States."

    def fn(task, s):
        return [
            SubmittedRelation(
                "Westmere", "located in", "Guilderland", "Westmere is in Guilderland."
            ),
            SubmittedRelation(
                "Guilderland",
                "located in",
                "Albany County",
                "Guilderland is in Albany County.",
            ),
            SubmittedRelation(
                "Albany County",
                "country",
                "United States",
                "Albany County is in the United States.",
                0.6,
            ),
        ]

    names = ["Westmere", "Guilderland", "Albany County", "United States"]
    ents = FakeExtractor([(n, "location", 0.9) for n in names])
    svc = HybridInferenceService([ents], CallableRelationExtractor(fn), schema)
    chunk = _chunk(text)
    rels = svc.extract_relations(chunk, svc.extract_entities(chunk))
    triples = {
        (r.source_entity_name, r.relation_type, r.target_entity_name) for r in rels
    }
    assert ("Westmere", "located in", "Albany County") in triples
    assert ("Westmere", "country", "United States") in triples  # dos pasos de cadena
    assert ("Guilderland", "country", "United States") in triples
    assert (
        "Albany County",
        "contains",
        "Westmere",
    ) in triples  # inversa de un hecho derivado
    derived = next(
        r
        for r in rels
        if (r.source_entity_name, r.target_entity_name) == ("Westmere", "United States")
    )
    assert derived.confidence == 0.6 and derived.curation_state == CURATED
    assert "Westmere is in Guilderland." in derived.evidence
    off = HybridInferenceService(
        [ents], CallableRelationExtractor(fn), schema, apply_chain_rules=False
    )
    assert (
        len(off.extract_relations(chunk, off.extract_entities(chunk))) == 3 + 2
    )  # + 2 inversas


def test_chain_schema_roundtrips_through_jsonl(tmp_path):
    schema = RelationSchema("g", ("a", "b"), chains=(("a", "a", "a"),))
    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(schema)
    assert queue.get_schema("g").chains == (("a", "a", "a"),)


def test_implications_feed_chains():
    schema = RelationSchema(
        "geo2",
        ("located in", "country", "location"),
        chains=(("location", "located in", "located in"),),
        implies={"country": ("located in",)},
    )
    text = "The 2010 Games were held in Vancouver. Vancouver is a city of Canada."

    def fn(task, s):
        return [
            SubmittedRelation(
                "2010 Games",
                "location",
                "Vancouver",
                "The 2010 Games were held in Vancouver.",
            ),
            SubmittedRelation(
                "Vancouver", "country", "Canada", "Vancouver is a city of Canada."
            ),
        ]

    ents = FakeExtractor(
        [
            ("2010 Games", "event", 0.9),
            ("Vancouver", "location", 0.9),
            ("Canada", "location", 0.9),
        ]
    )
    svc = HybridInferenceService([ents], CallableRelationExtractor(fn), schema)
    chunk = _chunk(text)
    triples = {
        (r.source_entity_name, r.relation_type, r.target_entity_name)
        for r in svc.extract_relations(chunk, svc.extract_entities(chunk))
    }
    assert ("Vancouver", "located in", "Canada") in triples  # implicación
    assert ("2010 Games", "located in", "Canada") in triples  # implicación + cadena
