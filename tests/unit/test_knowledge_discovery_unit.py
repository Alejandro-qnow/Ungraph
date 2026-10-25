"""Unit: generación determinista de candidatos de descubrimiento (sin Neo4j real)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.evaluation.knowledge_discovery import (
    find_common_neighbor_candidates,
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


def test_mentions_text_for_entity_joins_chunk_texts():
    rows = [{"text": "chunk uno"}, {"text": "chunk dos"}, {"text": None}]
    driver = _fake_driver(rows)

    text = mentions_text_for_entity(driver, database="neo4j", entity_name="Alpha")

    assert text == "chunk uno\nchunk dos"
