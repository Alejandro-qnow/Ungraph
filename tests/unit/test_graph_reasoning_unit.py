"""Unit: razonamiento multi-hop de lectura (sin Neo4j real)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.evaluation.graph_reasoning import shortest_path_between_entities

pytestmark = pytest.mark.unit


def test_shortest_path_found_returns_nodes_and_relationships():
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.return_value.single.return_value = {
        "path_length": 2,
        "node_names": ["Alpha", "Mid", "Beta"],
        "rels": [
            {
                "type": "RELATED_TO",
                "relation_type": "RELATED_TO",
                "curation_state": "Curated",
            },
            {
                "type": "RELATED_TO",
                "relation_type": "RELATED_TO",
                "curation_state": "Extracted",
            },
        ],
    }

    result = shortest_path_between_entities(
        driver, database="neo4j", source_name="Alpha", target_name="Beta", max_hops=3
    )

    assert result["path_length"] == 2
    assert result["nodes"] == ["Alpha", "Mid", "Beta"]
    assert len(result["relationships"]) == 2


def test_shortest_path_not_found_returns_none():
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.return_value.single.return_value = None

    result = shortest_path_between_entities(
        driver, database="neo4j", source_name="Alpha", target_name="Zeta", max_hops=2
    )

    assert result is None
