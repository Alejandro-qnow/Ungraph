"""Unit: orientación barata de un corpus (comunidades + extracto real, sin LLM)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.evaluation.corpus_orientation import build_corpus_orientation

pytestmark = pytest.mark.unit


def _result(single_val=None, rows=None):
    m = MagicMock()
    m.single.return_value = single_val
    m.__iter__.return_value = iter(rows or [])
    return m


def test_build_corpus_orientation_degrades_without_gds():
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.side_effect = Exception("GDS no disponible")

    result = build_corpus_orientation(driver, database="neo4j")

    assert result == []


def test_build_corpus_orientation_summarizes_communities_with_real_excerpt():
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session

    session.run.side_effect = [
        _result(single_val={"v": "2.24.0"}),  # version check
        _result(single_val={"exists": False}),  # graph.exists
        _result(),  # graph.project
        _result(
            rows=[
                {"name": "Kernel", "communityId": 0},
                {"name": "Feature Map", "communityId": 0},
                {"name": "AgentBench", "communityId": 1},
            ]
        ),  # louvain stream
        _result(),  # graph.drop
        _result(
            rows=[
                {"name": "Kernel", "span": 3},
                {"name": "Feature Map", "span": 2},
                {"name": "AgentBench", "span": 1},
            ]
        ),  # span
        _result(single_val={"text": "Kernel methods map data into feature space.", "filename": "doc_a.md"}),
        _result(single_val={"text": "AgentBench evaluates LLM agents.", "filename": "doc_b.md"}),
    ]

    communities = build_corpus_orientation(driver, database="neo4j")

    assert len(communities) == 2
    biggest = communities[0]
    assert biggest["size"] == 2
    assert biggest["top_entities"] == ["Kernel", "Feature Map"]
    assert "Kernel methods" in biggest["representative_excerpt"]
    assert biggest["representative_source"] == "doc_a.md"
