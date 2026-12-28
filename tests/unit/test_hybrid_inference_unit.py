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
        "unapplied": 1,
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


# -- modo hybrid en la fábrica y aplicación diferida -----------------------------


class _FixedEntities:
    def __init__(self, names):
        self.names = names

    def extract_entities(self, chunk):
        return [
            Entity(id=f"x{i}", name=n, type="Thing", mentions=[chunk.id])
            for i, n in enumerate(self.names)
        ]


def test_factory_builds_hybrid_with_deferred_queue(tmp_path, monkeypatch):
    from ungraph.application import dependencies
    from ungraph.core.configuration import Settings

    monkeypatch.setattr(
        dependencies,
        "_hybrid_entity_extractors",
        lambda s, lang: [_FixedEntities(["Ada", "London"])],
    )
    settings = Settings(
        inference_mode="hybrid",
        inference_hybrid_queue_dir=str(tmp_path / "q"),
        inference_hybrid_relation_types=["born in"],
    )
    svc = dependencies.create_inference_service(settings)
    assert isinstance(svc, HybridInferenceService)
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    ents = svc.extract_entities(chunk)
    assert svc.extract_relations(chunk, ents) == []
    queue = JsonlRelationTaskQueue(tmp_path / "q")
    assert queue.stats()["pending"] == 1
    assert queue.get_schema("default").relation_types == ("born in",)


def test_factory_hybrid_without_queue_extracts_entities_only(monkeypatch):
    from ungraph.application import dependencies
    from ungraph.core.configuration import Settings

    monkeypatch.setattr(
        dependencies,
        "_hybrid_entity_extractors",
        lambda s, lang: [_FixedEntities(["Ada", "London"])],
    )
    svc = dependencies.create_inference_service(
        Settings(inference_mode="hybrid", inference_hybrid_relation_types=["born in"])
    )
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    assert svc.extract_relations(chunk, svc.extract_entities(chunk)) == []
    assert svc.stats["escalated"] == 0


def test_factory_hybrid_without_extractors_returns_none(monkeypatch):
    from ungraph.application import dependencies
    from ungraph.core.configuration import Settings

    monkeypatch.setattr(dependencies, "_hybrid_entity_extractors", lambda s, lang: [])
    assert (
        dependencies.create_inference_service(Settings(inference_mode="hybrid")) is None
    )


def test_apply_deferred_relations_verifies_saves_and_marks(tmp_path):
    from ungraph.application.dependencies import (
        create_apply_deferred_relations_use_case,
    )
    from ungraph.core.configuration import Settings

    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema(
        "default", ("born in", "birthplace of"), inverses={"born in": "birthplace of"}
    )
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"])], DeferredRelationExtractor(queue), schema
    )
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    svc.extract_relations(chunk, svc.extract_entities(chunk))
    [task] = queue.list_pending()
    queue.submit(
        RelationSubmission(
            task.task_id,
            parse_submitted_relations(
                [
                    {
                        "head": "Ada",
                        "type": "born in",
                        "tail": "London",
                        "evidence": "Ada was born in London",
                    },
                    {
                        "head": "Ada",
                        "type": "born in",
                        "tail": "London",
                        "evidence": "invented",
                    },
                ]
            ),
        )
    )

    class Repo:
        saved = []

        def save_relations(self, rels):
            self.saved.extend(rels)

    repo = Repo()
    uc = create_apply_deferred_relations_use_case(
        Settings(inference_hybrid_queue_dir=str(tmp_path)), chunk_repository=repo
    )
    assert uc.execute(dry_run=True).relations_saved == 2 and repo.saved == []
    res = uc.execute()
    assert res.tasks_applied == 1 and res.failed == []
    assert sorted(
        (r.source_entity_name, r.relation_type, r.target_entity_name)
        for r in repo.saved
    ) == [
        ("Ada", "born in", "London"),
        ("London", "birthplace of", "Ada"),
    ]
    assert all(
        r.evidence == "Ada was born in London" and r.provenance_ref == "c1"
        for r in repo.saved
    )
    assert uc.execute().tasks_applied == 0  # ya aplicada
    queue.submit(RelationSubmission(task.task_id, []))
    assert queue.stats()["unapplied"] == 1  # una respuesta nueva vuelve a aplicarse


# -- zona gris: fiabilidad por tipo aprendida de revisiones ------------------------


def test_type_reliability_scores_and_priority():
    from ungraph.infrastructure.services.hybrid_inference_service import TypeReliability

    rel = TypeReliability.from_verdicts(
        [("Born In", True)] * 4 + [("born in", False)] + [("genre", False)] * 5
    )
    assert rel.reviews("born in") == 5 and rel.score("born in") == pytest.approx(5 / 7)
    assert rel.is_reliable("born in", 0.6, 5) and not rel.is_reliable("genre", 0.6, 5)
    assert not rel.is_reliable("born in", 0.6, 6)  # pocas revisiones
    assert rel.review_priority("unseen", 5) > rel.review_priority("born in", 5)


def test_reliability_decides_curated_and_marks_derived(tmp_path):
    from ungraph.infrastructure.services.hybrid_inference_service import TypeReliability

    schema = RelationSchema(
        "s",
        ("born in", "birthplace of", "genre"),
        inverses={"born in": "birthplace of"},
    )
    reliability = TypeReliability.from_verdicts(
        [("born in", True)] * 6 + [("genre", False)] * 6
    )
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London", "poetry"])],
        None,
        schema,
        type_reliability=reliability,
    )
    chunk = Chunk(
        id="c1", page_content="Ada was born in London and wrote poetry.", metadata={}
    )
    ents = svc.extract_entities(chunk)
    subs = parse_submitted_relations(
        [
            {
                "head": "Ada",
                "type": "born in",
                "tail": "London",
                "evidence": "Ada was born in London",
            },
            {
                "head": "Ada",
                "type": "genre",
                "tail": "poetry",
                "evidence": "Ada was born in London and wrote poetry",
            },
        ]
    )
    rels = {
        r.relation_type: r for r in svc.relations_from_submission(chunk, ents, subs)
    }
    assert (
        rels["born in"].curation_state == CURATED
        and rels["born in"].extraction_method == "hybrid"
    )
    assert rels["genre"].curation_state == EXTRACTED  # tipo revisado y poco fiable
    # la inversa no tiene revisiones: zona gris, marcada como derivada
    assert rels["birthplace of"].curation_state == EXTRACTED
    assert rels["birthplace of"].extraction_method == "hybrid:rule"
    order = [r.relation_type for r in svc.review_order(list(rels.values()))]
    assert order == ["birthplace of", "genre"]


def test_queue_reviews_feed_the_factory(tmp_path, monkeypatch):
    from ungraph.application import dependencies
    from ungraph.core.configuration import Settings
    from ungraph.infrastructure.services.relation_task_queue import RelationReview

    monkeypatch.setattr(
        dependencies,
        "_hybrid_entity_extractors",
        lambda s, lang: [_FixedEntities(["Ada", "London"])],
    )
    settings = Settings(
        inference_mode="hybrid",
        inference_hybrid_queue_dir=str(tmp_path),
        inference_hybrid_relation_types=["born in"],
        inference_hybrid_min_type_reviews=2,
    )
    svc = dependencies.create_inference_service(settings)
    assert svc.type_reliability is None  # sin revisiones, se mantiene la regla anterior
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    svc.extract_relations(chunk, svc.extract_entities(chunk))
    queue = JsonlRelationTaskQueue(tmp_path)
    [task] = queue.list_pending()
    queue.submit_review(RelationReview(task.task_id, "Ada", "born in", "London", False))
    queue.submit_review(
        RelationReview(task.task_id, "Ada", "born in", "London", True)
    )  # corrige
    queue.submit_review(RelationReview(task.task_id, "Ada", "born in", "Paris", True))
    assert len(queue.list_reviews()) == 2
    svc = dependencies.create_inference_service(settings)
    assert svc.type_reliability.reviews("born in") == 2
    with pytest.raises(KeyError):
        queue.submit_review(RelationReview("nope", "a", "born in", "b", True))


# -- coherencia con el propósito: trazabilidad y curación independiente ------------


def test_reliability_never_curates_without_textual_verification():
    from ungraph.infrastructure.services.hybrid_inference_service import TypeReliability

    schema = RelationSchema("s", ("born in",))
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"])],
        None,
        schema,
        type_reliability=TypeReliability.from_verdicts([("born in", True)] * 10),
    )
    chunk = Chunk(id="c1", page_content="Ada was born. London is big.", metadata={})
    subs = parse_submitted_relations(
        [
            {
                "head": "Ada",
                "type": "born in",
                "tail": "London",
                "evidence": "Ada was born",
            }
        ]
    )
    [rel] = svc.relations_from_submission(chunk, svc.extract_entities(chunk), subs)
    assert rel.curation_state == EXTRACTED  # London no está en la evidencia


class _Support(_FixedEntities):
    def extract_entities(self, chunk):
        return [
            Entity(
                id=f"np-{n}",
                name=n,
                type="CONCEPT",
                mentions=[chunk.id],
                extraction_method="noun_phrase",
            )
            for n in self.names
        ]


def test_support_candidates_persist_only_when_used():
    schema = RelationSchema("s", ("located in",))
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"]), _Support(["old house", "garden"])],
        CallableRelationExtractor(
            lambda task, schema: parse_submitted_relations(
                [
                    {
                        "head": "Ada",
                        "type": "located in",
                        "tail": "old house",
                        "evidence": "Ada lived in the old house",
                    }
                ]
            )
        ),
        schema,
    )
    chunk = Chunk(
        id="c1",
        page_content="Ada lived in the old house in London near a garden.",
        metadata={},
    )
    ents = svc.extract_entities(chunk)
    assert len(svc.extract_relations(chunk, ents)) == 1
    names = sorted(f.object for f in svc.infer_facts(chunk, entities=ents))
    assert names == ["Ada", "London", "old house"]  # "garden" no entra en el grafo
    facts = svc.mention_facts_for(svc.build_task(chunk, ents), [])
    assert facts == []


def test_apply_deferred_saves_endpoints_before_relations(tmp_path):
    from ungraph.application.use_cases.apply_deferred_relations import (
        ApplyDeferredRelationsUseCase,
    )

    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema("s", ("located in",))
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"]), _Support(["old house"])],
        DeferredRelationExtractor(queue),
        schema,
    )
    chunk = Chunk(
        id="c1", page_content="Ada lived in the old house in London.", metadata={}
    )
    ents = svc.extract_entities(chunk)
    svc.extract_relations(chunk, ents)
    assert [f.object for f in svc.infer_facts(chunk, entities=ents)] == [
        "Ada",
        "London",
    ]
    [task] = queue.list_pending()
    queue.submit(
        RelationSubmission(
            task.task_id,
            parse_submitted_relations(
                [
                    {
                        "head": "Ada",
                        "type": "located in",
                        "tail": "old house",
                        "evidence": "Ada lived in the old house",
                    }
                ]
            ),
        )
    )
    calls = []

    class Repo:
        def save_facts(self, facts):
            calls.append(("facts", sorted(f.object for f in facts)))

        def save_relations(self, rels):
            calls.append(("relations", len(rels)))

    ApplyDeferredRelationsUseCase(svc, queue, Repo()).execute()
    assert calls == [("facts", ["Ada", "old house"]), ("relations", 1)]


def test_mention_fact_ids_are_deterministic():
    from ungraph.infrastructure.services.hybrid_inference_service import mention_fact

    a = mention_fact("c1", "The Old House", "CONCEPT", None)
    b = mention_fact("c1", "old house", "CONCEPT", 0.3)
    assert a.id == b.id and a.id != mention_fact("c2", "old house", None, None).id


def test_self_reviews_do_not_feed_reliability(tmp_path):
    from ungraph.application.dependencies import _type_reliability_from_queue
    from ungraph.infrastructure.services.relation_task_queue import RelationReview

    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema("s", ("born in",))
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"])], DeferredRelationExtractor(queue), schema
    )
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    svc.extract_relations(chunk, svc.extract_entities(chunk))
    [task] = queue.list_pending()
    queue.submit(RelationSubmission(task.task_id, [], agent="extractor"))
    queue.submit_review(
        RelationReview(
            task.task_id, "Ada", "born in", "London", True, reviewer="extractor"
        )
    )
    assert _type_reliability_from_queue(queue) is None
    queue.submit_review(
        RelationReview(
            task.task_id, "Ada", "born in", "London", True, reviewer="critic"
        )
    )
    assert _type_reliability_from_queue(queue).reviews("born in") == 1


def test_relation_ids_are_stable_across_reapplication():
    schema = RelationSchema("s", ("born in",))
    svc = HybridInferenceService([_FixedEntities(["Ada", "London"])], None, schema)
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    ents = svc.extract_entities(chunk)
    subs = parse_submitted_relations(
        [
            {
                "head": "Ada",
                "type": "born in",
                "tail": "London",
                "evidence": "Ada was born in London",
            }
        ]
    )
    first = svc.relations_from_submission(chunk, ents, subs)
    again = svc.relations_from_submission(chunk, ents, subs)
    assert [r.id for r in first] == [r.id for r in again]


def test_router_ignores_support_candidates_and_task_is_compact(tmp_path):
    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema("s", ("located in",))
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada"]), _Support(["old house", "garden"])],
        DeferredRelationExtractor(queue),
        schema,
    )
    chunk = Chunk(
        id="c1", page_content="Ada lived in the old house near a garden.", metadata={}
    )
    ents = svc.extract_entities(chunk)
    assert len(ents) == 3 and not svc.should_escalate(ents)  # una sola con nombre
    svc2 = HybridInferenceService(
        [_FixedEntities(["Ada", "London"]), _Support(["old house"])],
        DeferredRelationExtractor(queue),
        schema,
    )
    chunk2 = Chunk(
        id="c2", page_content="Ada left London for the old house.", metadata={}
    )
    svc2.extract_relations(chunk2, svc2.extract_entities(chunk2))
    [task] = queue.list_pending()  # se relee del JSONL: la marca de apoyo sobrevive
    assert task.compact_candidates() == ["Ada (Thing)", "London (Thing)", "old house"]


def test_tasks_written_before_support_flag_still_load(tmp_path):
    import json

    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(SCHEMA)
    record = {
        "task_id": "rt_old",
        "chunk_id": "c1",
        "text": TEXT,
        "entities": [{"name": "Ada Lovelace", "type": "PERSON", "score": 0.9}],
        "schema_id": SCHEMA.schema_id,
    }
    with open(tmp_path / "tasks.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    [task] = queue.list_pending()
    assert task.entities[0].support is False


# -- dirección por tipo (firmas del esquema) ---------------------------------------

SIG_TEXT = "The Analytical Engine was designed by Charles Babbage."
SIG_SCHEMA = RelationSchema(
    "sig",
    ("artifact", "related to"),
    inverses={"artifact": "made by"},
    signatures={"artifact": (("person", "org"), ("product",))},
)
SIG_CANDS = [
    CandidateEntity("Charles Babbage", "PERSON"),
    CandidateEntity("Analytical Engine", "PRODUCT"),
    CandidateEntity("engine", "", support=True),
]
EV = "The Analytical Engine was designed by Charles Babbage"


def test_signature_flips_inverted_relation_and_keeps_state():
    rel = SubmittedRelation("Analytical Engine", "artifact", "Charles Babbage", EV, 0.9)
    [v] = verify_relations(SIG_TEXT, SIG_CANDS, [rel], SIG_SCHEMA)
    assert (v.relation.head, v.relation.tail) == (
        "Charles Babbage",
        "Analytical Engine",
    )
    assert v.state == CURATED and v.reasons == ("dirección corregida",)


def test_signature_keeps_correct_direction_and_flags_mismatch():
    ok = SubmittedRelation("Charles Babbage", "artifact", "Analytical Engine", EV)
    cands = SIG_CANDS + [CandidateEntity("Babbage Ltd", "ORG")]
    text = SIG_TEXT + " Babbage Ltd sold it."
    bad = SubmittedRelation(
        "Charles Babbage", "artifact", "Babbage Ltd", "Babbage Ltd sold it"
    )
    out = verify_relations(text, cands, [ok, bad], SIG_SCHEMA)
    assert out[0].state == CURATED and out[0].relation.head == "Charles Babbage"
    assert out[1].state == EXTRACTED and "tipos fuera de la firma" in out[1].reasons
    assert out[1].relation.head == "Charles Babbage"  # no se voltea si tampoco encaja


def test_signature_ignores_unknown_and_support_types():
    # sin firma para el tipo, o con un extremo de apoyo (sin tipo fiable): no se toca
    rels = [
        SubmittedRelation("Analytical Engine", "related to", "Charles Babbage", EV),
        SubmittedRelation("engine", "artifact", "Charles Babbage", EV),
    ]
    out = verify_relations(SIG_TEXT, SIG_CANDS, rels, SIG_SCHEMA)
    assert [(v.relation.head, v.reasons) for v in out] == [
        ("Analytical Engine", ()),
        ("engine", ()),
    ]


def test_signature_flip_feeds_inverses_and_dedupes(tmp_path):
    # el agente manda la relación en los dos sentidos: la firma voltea una y queda una sola
    def fn(task, s):
        return [
            SubmittedRelation("Analytical Engine", "artifact", "Charles Babbage", EV),
            SubmittedRelation("Charles Babbage", "artifact", "Analytical Engine", EV),
        ]

    class _Typed:
        def extract_entities(self, chunk):
            return [
                Entity(
                    id="p", name="Charles Babbage", type="PERSON", mentions=[chunk.id]
                ),
                Entity(
                    id="q",
                    name="Analytical Engine",
                    type="PRODUCT",
                    mentions=[chunk.id],
                ),
            ]

    svc = HybridInferenceService([_Typed()], CallableRelationExtractor(fn), SIG_SCHEMA)
    chunk = Chunk(id="c1", page_content=SIG_TEXT, metadata={})
    rels = svc.extract_relations(chunk, svc.extract_entities(chunk))
    assert sorted(
        (r.source_entity_name, r.relation_type, r.target_entity_name) for r in rels
    ) == [
        ("Analytical Engine", "made by", "Charles Babbage"),
        ("Charles Babbage", "artifact", "Analytical Engine"),
    ]
    assert len({r.id for r in rels}) == len(rels)

    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(SIG_SCHEMA)
    assert queue.get_schema("sig").signatures == {
        "artifact": (("person", "org"), ("product",))
    }


def test_deferred_task_keeps_support_flag_for_signatures(tmp_path):
    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(SIG_SCHEMA)
    svc = HybridInferenceService([_FixedEntities(["x"])], None, SIG_SCHEMA)
    from ungraph.infrastructure.services.relation_task_queue import RelationTask

    task = RelationTask("t1", "c1", SIG_TEXT, SIG_CANDS, "sig")
    rels = svc.relations_from_task(
        task,
        [SubmittedRelation("Analytical Engine", "artifact", "Charles Babbage", EV)],
    )
    assert ("Charles Babbage", "artifact", "Analytical Engine") in {
        (r.source_entity_name, r.relation_type, r.target_entity_name) for r in rels
    }


# -- relaciones retiradas por una respuesta corregida ------------------------------


def test_apply_deferred_retires_relations_dropped_by_correction(tmp_path):
    from ungraph.application.use_cases.apply_deferred_relations import (
        ApplyDeferredRelationsUseCase,
    )

    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema("default", ("born in", "lived in"))
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"])], DeferredRelationExtractor(queue), schema
    )
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    svc.extract_relations(chunk, svc.extract_entities(chunk))
    [task] = queue.list_pending()

    class Repo:
        def __init__(self):
            self.graph = {}
            self.retire_calls = []

        def save_relations(self, rels):
            self.graph.update({r.id: r for r in rels})

        def retire_relations(self, chunk_id, keep_ids):
            self.retire_calls.append((chunk_id, sorted(keep_ids)))
            stale = [
                i
                for i, r in self.graph.items()
                if r.provenance_ref == chunk_id and i not in keep_ids
            ]
            for i in stale:
                del self.graph[i]
            return len(stale)

    repo = Repo()
    uc = ApplyDeferredRelationsUseCase(svc, queue, repo)
    first = [
        {
            "head": "Ada",
            "type": "born in",
            "tail": "London",
            "evidence": "Ada was born in London",
        },
        {
            "head": "Ada",
            "type": "lived in",
            "tail": "London",
            "evidence": "Ada was born in London",
        },
    ]
    queue.submit(RelationSubmission(task.task_id, parse_submitted_relations(first)))
    res = uc.execute()
    assert (
        res.relations_saved == 2 and res.relations_retired == 0 and len(repo.graph) == 2
    )

    # la respuesta corregida retira "lived in"
    queue.submit(RelationSubmission(task.task_id, parse_submitted_relations(first[:1])))
    res = uc.execute()
    assert res.relations_retired == 1
    assert [r.relation_type for r in repo.graph.values()] == ["born in"]

    # una respuesta vacía retira todo, y dry_run no toca el grafo
    queue.submit(RelationSubmission(task.task_id, []))
    assert uc.execute(dry_run=True).relations_retired == 0 and len(repo.graph) == 1
    assert uc.execute().relations_retired == 1 and repo.graph == {}


def test_apply_deferred_tolerates_repo_without_retire(tmp_path, caplog):
    from ungraph.application.use_cases.apply_deferred_relations import (
        ApplyDeferredRelationsUseCase,
    )

    queue = JsonlRelationTaskQueue(tmp_path)
    schema = RelationSchema("default", ("born in",))
    queue.register_schema(schema)
    svc = HybridInferenceService(
        [_FixedEntities(["Ada", "London"])], DeferredRelationExtractor(queue), schema
    )
    chunk = Chunk(id="c1", page_content="Ada was born in London.", metadata={})
    svc.extract_relations(chunk, svc.extract_entities(chunk))
    [task] = queue.list_pending()
    queue.submit(RelationSubmission(task.task_id, []))

    class Repo:
        def save_relations(self, rels):
            pass

        def retire_relations(self, chunk_id, keep_ids):
            raise NotImplementedError

    res = ApplyDeferredRelationsUseCase(svc, queue, Repo()).execute()
    assert res.tasks_applied == 1 and res.failed == [] and "no retira" in caplog.text
