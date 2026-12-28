"""Integration: el modo hybrid contra un Neo4j real (requiere Neo4j).

Usa la fixture ``neo4j_clean_bundle`` (skip si no hay servidor; vacía el grafo al
inicio y al final, así que no debe apuntar a una base con datos). Verifica, de punta
a punta, lo que el modo promete:

- cada relación llega al grafo con su evidencia, su chunk de origen y su estado;
- las candidatas de apoyo (frases nominales) solo entran si son extremo de una relación;
- una relación que llega después por la cola se guarda aunque su extremo no existiera,
  y repetir la aplicación no duplica entidades ni aristas;
- una respuesta corregida retira las aristas que la anterior afirmaba y ya no.
"""

from __future__ import annotations

import pytest

from ungraph.application.use_cases.apply_deferred_relations import (
    ApplyDeferredRelationsUseCase,
)
from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
    Neo4jChunkRepository,
)
from ungraph.infrastructure.services.hybrid_inference_service import (
    CURATED,
    CallableRelationExtractor,
    DeferredRelationExtractor,
    HybridInferenceService,
)
from ungraph.infrastructure.services.relation_task_queue import (
    JsonlRelationTaskQueue,
    RelationSchema,
    RelationSubmission,
    parse_submitted_relations,
)

pytestmark = pytest.mark.integration

TEXT = "Ada lived in the old house in London near a garden."
SCHEMA = RelationSchema("s", ("located in",))
ANSWER = [
    {
        "head": "Ada",
        "type": "located in",
        "tail": "old house",
        "evidence": "Ada lived in the old house",
    }
]


class _Names:
    def __init__(self, names, method=None, etype="Thing"):
        self.names, self.method, self.etype = names, method, etype

    def extract_entities(self, chunk):
        return [
            Entity(
                id=f"{self.etype}-{n}",
                name=n,
                type=self.etype,
                mentions=[chunk.id],
                extraction_method=self.method,
            )
            for n in self.names
        ]


def _extractors():
    return [
        _Names(["Ada", "London"]),
        _Names(["old house", "garden"], method="noun_phrase", etype="CONCEPT"),
    ]


def _setup(bundle, chunk_id):
    with bundle["driver"].session(database=bundle["database"]) as s:
        s.run(
            "CREATE (:Chunk {chunk_id: $id, page_content: $text})",
            id=chunk_id,
            text=TEXT,
        )
    return Chunk(id=chunk_id, page_content=TEXT, metadata={}), Neo4jChunkRepository(
        database=bundle["database"]
    )


def _graph(bundle):
    with bundle["driver"].session(database=bundle["database"]) as s:
        entities = sorted(
            r["name"] for r in s.run("MATCH (e:Entity) RETURN e.name AS name")
        )
        rels = [
            dict(r)
            for r in s.run(
                "MATCH (a:Entity)-[r]->(b:Entity) RETURN a.name AS head, "
                "r.relation_type AS type, b.name AS tail, r.evidence AS evidence, "
                "r.provenance_ref AS chunk, r.curation_state AS state"
            )
        ]
    return entities, rels


def test_hybrid_sync_persists_relation_with_evidence(neo4j_clean_bundle):
    chunk, repo = _setup(neo4j_clean_bundle, "hyb-sync-1")
    svc = HybridInferenceService(
        _extractors(),
        CallableRelationExtractor(
            lambda task, schema: parse_submitted_relations(ANSWER)
        ),
        SCHEMA,
    )
    ents = svc.extract_entities(chunk)
    rels = svc.extract_relations(chunk, ents)
    repo.save_facts(svc.infer_facts(chunk, entities=ents))
    repo.save_relations(rels)

    entities, saved = _graph(neo4j_clean_bundle)
    assert entities == ["Ada", "London", "old house"]  # "garden" no entra
    assert saved == [
        {
            "head": "Ada",
            "type": "located in",
            "tail": "old house",
            "evidence": "Ada lived in the old house",
            "chunk": "hyb-sync-1",
            "state": CURATED,
        }
    ]


def test_hybrid_deferred_relation_reaches_graph(neo4j_clean_bundle, tmp_path):
    chunk, repo = _setup(neo4j_clean_bundle, "hyb-def-1")
    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(SCHEMA)
    svc = HybridInferenceService(
        _extractors(), DeferredRelationExtractor(queue), SCHEMA
    )

    # ingesta: sin respuesta todavía, solo se guarda la entidad con nombre
    ents = svc.extract_entities(chunk)
    assert svc.extract_relations(chunk, ents) == []
    repo.save_facts(svc.infer_facts(chunk, entities=ents))
    assert _graph(neo4j_clean_bundle) == (["Ada", "London"], [])

    # el agente responde después; la aplicación diferida guarda el extremo que faltaba
    [task] = queue.list_pending()
    queue.submit(RelationSubmission(task.task_id, parse_submitted_relations(ANSWER)))
    use_case = ApplyDeferredRelationsUseCase(svc, queue, repo)
    assert use_case.execute().relations_saved == 1

    entities, saved = _graph(neo4j_clean_bundle)
    assert entities == ["Ada", "London", "old house"]
    assert [(r["head"], r["tail"], r["chunk"]) for r in saved] == [
        ("Ada", "old house", "hyb-def-1")
    ]

    # una respuesta nueva se vuelve a aplicar sin duplicar entidades
    queue.submit(RelationSubmission(task.task_id, parse_submitted_relations(ANSWER)))
    use_case.execute()
    entities, saved = _graph(neo4j_clean_bundle)
    assert entities == ["Ada", "London", "old house"] and len(saved) == 1


def test_corrected_answer_retires_stale_relation(neo4j_clean_bundle, tmp_path):
    chunk, repo = _setup(neo4j_clean_bundle, "hyb-ret-1")
    schema = RelationSchema("r", ("located in", "near"))
    queue = JsonlRelationTaskQueue(tmp_path)
    queue.register_schema(schema)
    svc = HybridInferenceService(
        _extractors(), DeferredRelationExtractor(queue), schema
    )
    ents = svc.extract_entities(chunk)
    svc.extract_relations(chunk, ents)
    repo.save_facts(svc.infer_facts(chunk, entities=ents))
    [task] = queue.list_pending()
    near = {
        "head": "old house",
        "type": "near",
        "tail": "garden",
        "evidence": "the old house in London near a garden",
    }
    use_case = ApplyDeferredRelationsUseCase(svc, queue, repo)

    queue.submit(
        RelationSubmission(task.task_id, parse_submitted_relations(ANSWER + [near]))
    )
    assert use_case.execute().relations_saved == 2
    assert len(_graph(neo4j_clean_bundle)[1]) == 2

    queue.submit(RelationSubmission(task.task_id, parse_submitted_relations(ANSWER)))
    assert use_case.execute().relations_retired == 1
    _, saved = _graph(neo4j_clean_bundle)
    assert [(r["head"], r["type"], r["tail"]) for r in saved] == [
        ("Ada", "located in", "old house")
    ]
