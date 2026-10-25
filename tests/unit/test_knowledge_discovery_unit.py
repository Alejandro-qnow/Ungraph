"""Unit: generación determinista de candidatos de descubrimiento (sin Neo4j real)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.evaluation.knowledge_discovery import (
    find_common_neighbor_candidates,
    find_priority_relations_to_critique,
    find_topological_candidates,
    mentions_text_for_entity,
)

pytestmark = pytest.mark.unit


def _fake_driver(rows):
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.return_value = rows
    return driver


def test_find_common_neighbor_candidates_maps_rows():
    rows = [
        {"source_name": "Alpha", "target_name": "Beta", "common_neighbors": 3},
        {"source_name": "Gamma", "target_name": "Delta", "common_neighbors": 2},
    ]
    driver = _fake_driver(rows)

    candidates = find_common_neighbor_candidates(
        driver, database="neo4j", min_common_neighbors=2, limit=10
    )

    assert len(candidates) == 2
    assert candidates[0] == {
        "source_name": "Alpha",
        "target_name": "Beta",
        "common_neighbors": 3,
    }


def test_find_topological_candidates_returns_empty_when_gds_unavailable():
    """Agnosticismo: si el plugin GDS no está en el servidor, degrada con gracia (no rompe)."""
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.side_effect = Exception("GDS plugin not installed")

    result = find_topological_candidates(driver, database="neo4j")

    assert result == []


def test_find_topological_candidates_maps_similarity_rows():
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session

    version_ok = MagicMock()
    version_ok.single.return_value = {"v": "2.24.0"}
    exists_false = MagicMock()
    exists_false.single.return_value = {"exists": False}
    stream_rows = [{"source_name": "Alpha", "target_name": "Beta", "similarity": 0.8}]

    session.run.side_effect = [version_ok, exists_false, MagicMock(), stream_rows, MagicMock()]

    candidates = find_topological_candidates(driver, database="neo4j", similarity_cutoff=0.1)

    assert candidates == [{"source_name": "Alpha", "target_name": "Beta", "similarity": 0.8}]


def test_find_priority_relations_ranks_by_span_and_excludes_unscored_entities():
    """Sin GDS disponible, degrada a solo span multi-documento (sin romper)."""
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session

    span_rows = [
        {"name": "Kernel Method", "span": 2},
        {"name": "Quantum Feature Map", "span": 2},
        {"name": "A Minor Author", "span": 1},
    ]
    relation_rows = [
        {
            "relation_id": "rel_1",
            "source_name": "Kernel Method",
            "target_name": "Quantum Feature Map",
            "relation_type": "RELATED_TO",
            "provenance_ref": "chunk_1",
            "extraction_method": "llm",
            "confidence": 0.7,
        },
        {
            "relation_id": "rel_2",
            "source_name": "A Minor Author",
            "target_name": "Unknown Entity",
            "relation_type": "RELATED_TO",
            "provenance_ref": "chunk_2",
            "extraction_method": "llm",
            "confidence": 0.5,
        },
    ]
    # orden de llamadas: 1) span query, 2) chequeo gds.version() (falla -> degrada), 3) relaciones Extracted
    session.run.side_effect = [span_rows, Exception("GDS no disponible"), relation_rows]

    candidates = find_priority_relations_to_critique(driver, database="neo4j", limit=10)

    assert len(candidates) == 1
    assert candidates[0]["relation_id"] == "rel_1"
    assert candidates[0]["priority_score"] == 4  # span(2) + span(2), sin betweenness


def test_mentions_text_for_entity_joins_chunk_texts():
    rows = [{"text": "chunk uno"}, {"text": "chunk dos"}, {"text": None}]
    driver = _fake_driver(rows)

    text = mentions_text_for_entity(driver, database="neo4j", entity_name="Alpha")

    assert text == "chunk uno\nchunk dos"
