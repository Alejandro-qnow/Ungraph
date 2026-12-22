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
                # Kernel: ubicuo (3 docs) pero mencionado solo 1x por doc -> genérico.
                {"name": "Kernel", "span": 3, "mentions": 3},
                # Feature Map: concentrado en 2 docs pero repetido 3x por doc -> específico.
                {"name": "Feature Map", "span": 2, "mentions": 6},
                {"name": "AgentBench", "span": 1, "mentions": 2},
            ]
        ),  # span + mentions
        _result(
            single_val={
                "text": "Feature Map projects data into kernel space.",
                "filename": "doc_a.md",
            }
        ),
        _result(
            single_val={
                "text": "AgentBench evaluates LLM agents.",
                "filename": "doc_b.md",
            }
        ),
    ]

    communities = build_corpus_orientation(driver, database="neo4j")

    assert len(communities) == 2
    biggest = communities[0]
    assert biggest["size"] == 2
    # Feature Map gana a Kernel: especificidad (mentions/span^2) > ubicuidad cruda.
    # Ordenar por span descendente premiaba términos genéricos ubicuos sobre conceptos específicos repetidos.
    assert biggest["top_entities"] == ["Feature Map", "Kernel"]
    assert "Feature Map" in biggest["representative_excerpt"]
    assert biggest["representative_source"] == "doc_a.md"
