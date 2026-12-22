"""Unit: métricas de extracción (entidades, relaciones tipadas, evidencia) y cargador DocRED.

Sin Neo4j ni LLM. El documento de prueba es sintético (no son datos de DocRED).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.relation import Relation
from ungraph.evaluation.docred import (
    detokenize,
    docred_entity_type,
    document_to_chunk,
    load_docred,
    relation_type_from_rel_info,
)
from ungraph.evaluation.extraction_metrics import (
    GoldDocument,
    GoldEntity,
    GoldRelation,
    aggregate_scores,
    entity_prf,
    normalize_mention,
    normalize_relation_type,
    relation_prf,
    score_document,
)
from ungraph.infrastructure.services import gliner_inference_service as gsvc

S0 = "Ada Lovelace was born in London."
S1 = "Lovelace worked with Charles Babbage on the Analytical Engine."


def _doc() -> GoldDocument:
    return GoldDocument(
        doc_id="d0",
        text=f"{S0} {S1}",
        sentences=[S0, S1],
        entities=[
            GoldEntity("ada", ("Ada Lovelace", "Lovelace"), "PER"),
            GoldEntity("london", ("London",), "LOC"),
            GoldEntity("babbage", ("Charles Babbage",), "PER"),
        ],
        relations=[
            GoldRelation("ada", "london", "place of birth", evidence=(S0,)),
            GoldRelation("ada", "babbage", "collaborator", evidence=()),
        ],
    )


def _ent(name: str, etype: str = "PERSON") -> Entity:
    return Entity(id=f"id-{name}", name=name, type=etype, mentions=["d0"])


@dataclass
class _Rel(Relation):
    evidence: Optional[str] = None


def _rel(h: str, t: str, rtype: str, evidence: Optional[str] = None) -> _Rel:
    return _Rel(
        id=f"r-{h}-{t}-{rtype}",
        source_entity_id=f"id-{h}",
        target_entity_id=f"id-{t}",
        relation_type=rtype,
        confidence=0.9,
        provenance_ref="d0",
        source_entity_name=h,
        target_entity_name=t,
        evidence=evidence,
    )


def test_normalization():
    assert normalize_mention('  The  "London" , ') == "london"
    assert normalize_mention("Charles  Babbage") == "charles babbage"
    assert normalize_mention("los autocodificadores") == normalize_mention(
        "autocodificadores"
    )
    assert normalize_mention("La AAAI") == "aaai"
    assert normalize_mention("Lo") == "lo"  # una palabra corta no pierde nada
    assert (
        normalize_relation_type("PLACE_OF_BIRTH")
        == normalize_relation_type("place-of-birth")
        == "place of birth"
    )


def test_entity_alias_counts_once_and_typed_needs_type_map():
    doc = _doc()
    pred = [
        _ent("Lovelace"),
        _ent("Ada Lovelace"),
        _ent("London", "GPE"),
        _ent("Paris", "GPE"),
    ]
    untyped = entity_prf(doc.entities, pred)
    # 4 nombres predichos, 3 aciertan (Paris no); 2 de 3 entidades gold encontradas
    assert (untyped.tp_pred, untyped.n_pred, untyped.tp_gold, untyped.n_gold) == (
        3,
        4,
        2,
        3,
    )
    assert untyped.precision == 0.75 and untyped.recall == pytest.approx(0.6667)
    typed_raw = entity_prf(doc.entities, pred, typed=True)
    assert typed_raw.tp_gold == 0  # PERSON/GPE no son PER/LOC sin traducción
    typed = entity_prf(doc.entities, pred, typed=True, type_map=docred_entity_type)
    assert typed.tp_gold == 2


def test_relations_typed_precision_recall_and_direction():
    doc = _doc()
    rels = [
        _rel("Ada Lovelace", "London", "PLACE_OF_BIRTH"),
        _rel(
            "Lovelace", "London", "place of birth"
        ),  # duplicado por alias: cuenta 2 predicciones
        _rel(
            "London", "Ada Lovelace", "place of birth"
        ),  # dirección invertida: incorrecta
        _rel("Ada Lovelace", "Charles Babbage", "employer"),  # tipo incorrecto
    ]
    prf, _ = relation_prf(doc, rels)
    assert prf.n_gold == 2 and prf.tp_gold == 1
    assert prf.n_pred == 4 and prf.tp_pred == 2
    pairs, _ = relation_prf(doc, rels, typed=False)
    assert pairs.tp_gold == 2  # sin tipo, el par Ada→Babbage sí cuenta
    # dirigido, London→Ada no es correcto; sin dirección sí (co-ocurrencia simétrica)
    assert pairs.tp_pred == 3
    undirected, _ = relation_prf(doc, rels, typed=False, directed=False)
    # London→Ada se funde con Ada→London; "Lovelace" es otro nombre: 3 pares, todos correctos
    assert (undirected.tp_pred, undirected.n_pred, undirected.tp_gold) == (3, 3, 2)
    reversed_only, _ = relation_prf(
        doc,
        [_rel("Charles Babbage", "Ada Lovelace", "co")],
        typed=False,
        directed=False,
    )
    assert reversed_only.tp_gold == 1


def test_evidence_grounded_and_matching_gold():
    doc = _doc()
    rels = [
        _rel(
            "Ada Lovelace",
            "London",
            "place of birth",
            evidence="Ada Lovelace was born in London",
        ),
        _rel(
            "Ada Lovelace",
            "Charles Babbage",
            "collaborator",
            evidence="they were close friends",
        ),
        _rel("Charles Babbage", "London", "residence"),
    ]
    _, ev = relation_prf(doc, rels)
    d = ev.as_dict()
    assert d["n_pred"] == 3 and d["with_evidence"] == 2
    assert d["grounded"] == 1  # la segunda evidencia no está en el texto
    # solo la primera relación correcta tiene evidencia gold anotada, y coincide
    assert (d["tp_scored"], d["tp_supported"], d["evidence_match_rate"]) == (1, 1, 1.0)


def test_without_evidence_field_nothing_is_grounded():
    doc = _doc()
    rel = Relation(
        id="r",
        source_entity_id="a",
        target_entity_id="b",
        relation_type="place of birth",
        confidence=1.0,
        provenance_ref="d0",
        source_entity_name="Ada Lovelace",
        target_entity_name="London",
    )
    prf, ev = relation_prf(doc, [rel])
    assert prf.tp_gold == 1
    assert (
        ev.as_dict()["grounded_rate"] == 0.0
        and ev.as_dict()["evidence_match_rate"] == 0.0
    )


def test_score_and_aggregate_micro():
    doc = _doc()
    perfect = score_document(
        doc,
        [_ent("Ada Lovelace"), _ent("London", "GPE"), _ent("Charles Babbage")],
        [
            _rel("Ada Lovelace", "London", "place of birth", evidence=S0),
            _rel("Ada Lovelace", "Charles Babbage", "collaborator", evidence=S1),
        ],
        entity_type_map=docred_entity_type,
    )
    empty = score_document(doc, [], [])
    total = aggregate_scores([perfect, empty]).as_dict()
    assert total["n_docs"] == 2
    assert total["relations_typed"]["precision"] == 1.0
    assert total["relations_typed"]["recall"] == 0.5
    assert total["entities_typed"]["recall"] == 0.5
    assert total["evidence"]["grounded_rate"] == 1.0


def test_docred_loader_rebuilds_mentions_and_evidence(tmp_path):
    raw = [
        {
            "title": "Ada",
            "sents": [
                ["Ada", "Lovelace", "was", "born", "in", "London", "."],
                ["Lovelace", "met", "Charles", "Babbage", "(", "1833", ")", "."],
            ],
            "vertexSet": [
                [
                    {
                        "name": "Ada Lovelace",
                        "sent_id": 0,
                        "pos": [0, 2],
                        "type": "PER",
                    },
                    {"name": "Lovelace", "sent_id": 1, "pos": [0, 1], "type": "PER"},
                ],
                [{"name": "London", "sent_id": 0, "pos": [5, 6], "type": "LOC"}],
                [
                    {
                        "name": "Charles Babbage",
                        "sent_id": 1,
                        "pos": [2, 4],
                        "type": "PER",
                    }
                ],
            ],
            "labels": [
                {"h": 0, "t": 1, "r": "P19", "evidence": [0]},
                {"h": 0, "t": 2, "r": "P1327"},
            ],
        }
    ]
    path = tmp_path / "dev.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    [doc] = load_docred(path, rel_info={"P19": "place of birth"})
    assert doc.sentences[1] == "Lovelace met Charles Babbage (1833)."
    assert doc.entities[0].mentions == ("Ada Lovelace", "Lovelace")
    assert doc.relations[0].type == "place of birth" and doc.relations[0].evidence == (
        doc.sentences[0],
    )
    assert doc.relations[1].type == "P1327" and doc.relations[1].evidence == ()
    chunk = document_to_chunk(doc)
    assert chunk.page_content == doc.text and chunk.id == doc.doc_id
    to_name = relation_type_from_rel_info({"P19": "place of birth"})
    assert to_name("p19") == "place of birth" and to_name("employer") == "employer"


def test_detokenize_and_type_aliases():
    assert (
        detokenize(["He", "said", '"', "hi", '"', ",", "then", "left", "."])
        == 'He said "hi", then left.'
    )
    assert docred_entity_type("GPE") == "LOC" and docred_entity_type("person") == "PER"
    assert (
        docred_entity_type("work_of_art") == "MISC"
        and docred_entity_type("???") is None
    )


# ---- GLiNER: ventanas por oración y confianza (sin cargar el modelo) ----


def test_split_into_windows_packs_sentences_and_cuts_long_ones():
    text = "One two three. Four five six. Seven eight nine ten eleven twelve thirteen."
    assert gsvc.split_into_windows(text, 6) == [
        "One two three. Four five six.",
        "Seven eight nine ten eleven twelve",
        "thirteen.",
    ]
    assert gsvc.split_into_windows(text, 0) == [text]
    assert gsvc.split_into_windows("   ", 10) == []


def test_gliner_service_windows_and_keeps_max_score():
    class FakeModel:
        def __init__(self):
            self.calls = []

        def predict_entities(self, text, labels, threshold):
            self.calls.append(text)
            return [
                {
                    "text": "Ada Lovelace",
                    "label": "person",
                    "score": 0.6 + 0.1 * len(self.calls),
                }
            ]

    svc = gsvc.GlinerInferenceService.__new__(gsvc.GlinerInferenceService)
    svc.labels, svc.threshold, svc.window_words = ["person"], 0.5, 4
    svc.model = FakeModel()
    chunk = Chunk(
        id="c1",
        page_content="Ada Lovelace wrote notes. Ada Lovelace met Babbage.",
        metadata={},
    )
    [ent] = svc.extract_entities(chunk)
    assert len(svc.model.calls) == 2  # dos ventanas
    assert ent.quality_score == 0.8 and ent.type == "PERSON"


def test_restrict_gold_and_views():
    from ungraph.evaluation.extraction_metrics import restrict_gold, run_extraction_eval

    doc = _doc()
    no_london = restrict_gold(doc, lambda e: e.id != "london")
    assert [e.id for e in no_london.entities] == ["ada", "babbage"]
    assert [(r.head, r.tail) for r in no_london.relations] == [("ada", "babbage")]

    class Svc:
        def extract_entities(self, chunk):
            return [_ent("Ada Lovelace"), _ent("Charles Babbage")]

        def extract_relations(self, chunk, entities):
            return [_rel("Ada Lovelace", "Charles Babbage", "collaborator")]

    run = run_extraction_eval(
        Svc(),
        [doc],
        lambda d: d,
        method="fake",
        progress=False,
        views={"sin_london": lambda d: restrict_gold(d, lambda e: e.id != "london")},
    )
    out = run.as_dict()
    assert out["entities"]["recall"] == pytest.approx(0.6667)
    assert out["views"]["sin_london"]["entities"]["recall"] == 1.0
    assert out["views"]["sin_london"]["relations_typed"]["recall"] == 1.0
    with pytest.raises(ValueError):
        run_extraction_eval(None, [doc], lambda d: d, method="none", progress=False)


def test_redfm_loader_groups_by_uri_and_filters_votes(tmp_path):
    from ungraph.evaluation.redfm import load_redfm, redfm_relation_types

    ada = {"uri": "Q7259", "surfaceform": "Ada Lovelace", "type": "PER"}
    lon = {"uri": "Q84", "surfaceform": "Londres", "type": "LOC"}
    row = {
        "docid": "1",
        "title": "Ada",
        "text": "Ada Lovelace nació en Londres. Lovelace escribió notas.",
        "entities": [
            ada,
            lon,
            {"uri": "Q7259", "surfaceform": "Lovelace", "type": "PER"},
            {"uri": "None", "surfaceform": "notas", "type": "Concept"},
        ],
        "relations": [
            {
                "subject": ada,
                "object": lon,
                "predicate": {"surfaceform": "place of birth"},
                "answer_true": 3,
            },
            {
                "subject": lon,
                "object": ada,
                "predicate": {"surfaceform": "residence"},
                "answer_true": 1,
            },
        ],
    }
    path = tmp_path / "es.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    [doc] = load_redfm(path)
    assert {e.mentions for e in doc.entities} == {
        ("Ada Lovelace", "Lovelace"),
        ("Londres",),
        ("notas",),
    }
    assert len(doc.relations) == 2
    [strict] = load_redfm(path, min_true_votes=2)
    assert [r.type for r in strict.relations] == ["place of birth"]
    assert redfm_relation_types([doc]) == ["place of birth", "residence"]


def test_crossre_loader_uses_char_spans(tmp_path):
    from ungraph.evaluation.crossre import load_crossre

    row = {
        "doc_key": "ai-1",
        "sentence": ["Ada", "Lovelace", "escribió", "notas", "."],
        "sentence-detokenized": "Ada Lovelace escribió notas.",
        "token2charspan": [[0, 3], [4, 12], [13, 21], [22, 27], [27, 28]],
        "ner": [[0, 1, "researcher"], [3, 3, "misc"]],
        "relations": [[0, 1, 3, 3, "origin", "", False, False]],
    }
    path = tmp_path / "es.json"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    [doc] = load_crossre(path)
    assert {e.mentions[0] for e in doc.entities} == {"Ada Lovelace", "notas"}
    [rel] = doc.relations
    assert rel.type == "origin" and rel.head == "ai-1:0-1"


def test_brat_loader_splits_lines_and_merges_same_as(tmp_path):
    from ungraph.evaluation.brat import load_brat

    (tmp_path / "s.txt").write_text(
        "El virus causa fiebre.\nSin anotar.\nLa gripe o influenza.", encoding="utf-8"
    )
    (tmp_path / "s.ann").write_text(
        "T1\tConcept 3 8\tvirus\nT2\tConcept 15 21\tfiebre\nR1\tcauses Arg1:T1 Arg2:T2\n"
        "T3\tConcept 39 44\tgripe\nT4\tConcept 47 56\tinfluenza\n*\tsame-as T3 T4\n",
        encoding="utf-8",
    )
    docs = load_brat(tmp_path / "s.txt")
    assert [d.doc_id for d in docs] == ["0", "2"]
    assert (
        docs[0].text == "El virus causa fiebre."
        and docs[0].relations[0].type == "causes"
    )
    assert [e.mentions for e in docs[1].entities] == [("gripe", "influenza")]
