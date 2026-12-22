"""Unit: fachadas de auto-evaluación ``ungraph.reasoning.curation_drift`` /
``evaluate_chunk_extraction`` (sin Neo4j/DeepEval reales -- todo mockeado)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import ungraph
from ungraph import reasoning
from ungraph.domain.entities.chunk import Chunk

pytestmark = pytest.mark.unit


def test_curation_drift_is_exported():
    assert callable(reasoning.curation_drift)
    assert "curation_drift" in reasoning.__all__
    assert callable(ungraph.curation_drift)
    assert "curation_drift" in ungraph.__all__


def test_evaluate_chunk_extraction_is_exported():
    assert callable(reasoning.evaluate_chunk_extraction)
    assert "evaluate_chunk_extraction" in reasoning.__all__
    assert callable(ungraph.evaluate_chunk_extraction)
    assert "evaluate_chunk_extraction" in ungraph.__all__


def test_curation_drift_delegates_to_collect_and_closes_driver():
    fake_driver = MagicMock()
    fake_stats = MagicMock()
    fake_stats.to_json_obj.return_value = {
        "relation_counts": {"Curated": 1, "Invalid": 1},
        "fact_counts": {},
        "relation_invalid_ratio": 0.5,
    }
    with (
        patch("ungraph.utils.graph_operations.graph_session", return_value=fake_driver),
        patch(
            "ungraph.evaluation.curation_stats.collect_curation_state_stats",
            return_value=fake_stats,
        ),
    ):
        result = reasoning.curation_drift(database="neo4j")

    assert result["relation_invalid_ratio"] == 0.5
    fake_driver.close.assert_called_once()


def test_evaluate_chunk_extraction_raises_when_chunk_missing():
    fake_repo = MagicMock()
    fake_repo.find_by_id.return_value = None
    with patch(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository.Neo4jChunkRepository",
        return_value=fake_repo,
    ):
        with pytest.raises(ValueError, match="Chunk no encontrado"):
            reasoning.evaluate_chunk_extraction("missing_chunk")


def test_evaluate_chunk_extraction_scores_entities_and_closes_repo():
    chunk = Chunk(id="c1", page_content="Alice works at Acme.", metadata={})
    fake_repo = MagicMock()
    fake_repo.find_by_id.return_value = chunk

    fake_entity = MagicMock()
    fake_inference = MagicMock()
    fake_inference.extract_entities.return_value = [fake_entity]

    fake_score_result = {
        "available": True,
        "metric": "contextual_relevancy",
        "mean_score": 0.9,
    }

    with (
        patch(
            "ungraph.infrastructure.repositories.neo4j_chunk_repository.Neo4jChunkRepository",
            return_value=fake_repo,
        ),
        patch(
            "ungraph.application.dependencies.create_inference_service",
            return_value=fake_inference,
        ),
        patch(
            "ungraph.evaluation.extraction_deepeval.try_score_extractions_contextual_relevancy",
            return_value=fake_score_result,
        ),
    ):
        result = reasoning.evaluate_chunk_extraction("c1")

    assert result["mean_score"] == 0.9
    assert result["chunk_id"] == "c1"
    assert result["entities_extracted"] == 1
    fake_repo.close.assert_called_once()
