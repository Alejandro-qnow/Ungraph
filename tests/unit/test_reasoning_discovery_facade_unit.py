"""Unit: fachadas ``discover_knowledge`` / ``reason_over_graph`` (todo mockeado)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import ungraph
from ungraph import reasoning

pytestmark = pytest.mark.unit


def test_discover_and_reason_are_exported():
    assert callable(reasoning.discover_knowledge)
    assert "discover_knowledge" in reasoning.__all__
    assert callable(ungraph.discover_knowledge)
    assert "discover_knowledge" in ungraph.__all__
    assert callable(reasoning.reason_over_graph)
    assert "reason_over_graph" in reasoning.__all__
    assert callable(ungraph.reason_over_graph)
    assert "reason_over_graph" in ungraph.__all__


def test_discover_knowledge_unavailable_without_openai_key():
    fake_settings = MagicMock()
    fake_settings.openai_api_key = None
    with patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings):
        result = reasoning.discover_knowledge()
    assert result["available"] is False
    assert "openai_api_key" in result["reason"]


def test_discover_knowledge_critiques_and_persists_candidates():
    fake_settings = MagicMock()
    fake_settings.openai_api_key = "sk-test"
    fake_driver = MagicMock()
    fake_repo = MagicMock()

    from ungraph.reasoning.agentic import FactJudgment

    def fake_make_llm_fact_critic(llm):
        def _critic(candidate, passages):
            accepted = candidate.subject == "Alpha"
            return FactJudgment(supported=accepted, confidence=0.9, rationale="test")

        return _critic

    with (
        patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings),
        patch(
            "ungraph.application.dependencies._chat_openai_for_llm_inference",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.reasoning.agentic.make_llm_fact_critic",
            side_effect=fake_make_llm_fact_critic,
        ),
        patch("ungraph.utils.graph_operations.graph_session", return_value=fake_driver),
        patch(
            "ungraph.evaluation.knowledge_discovery.find_common_neighbor_candidates",
            return_value=[
                {"source_name": "Alpha", "target_name": "Beta", "common_neighbors": 3},
                {"source_name": "Gamma", "target_name": "Delta", "common_neighbors": 2},
            ],
        ),
        patch(
            "ungraph.evaluation.knowledge_discovery.mentions_text_for_entity",
            return_value="Alpha trabaja con Beta en el proyecto.",
        ),
        patch(
            "ungraph.infrastructure.repositories.neo4j_chunk_repository.Neo4jChunkRepository",
            return_value=fake_repo,
        ),
    ):
        result = reasoning.discover_knowledge(min_common_neighbors=2, limit=10)

    assert result["available"] is True
    assert result["candidates_generated"] == 2
    assert result["curated"] == 1
    assert result["invalid"] == 1
    fake_repo.save_relations.assert_called_once()
    saved = fake_repo.save_relations.call_args[0][0]
    assert {r.curation_state for r in saved} == {"Curated", "Invalid"}
    assert all(r.extraction_method == "discovery_structural" for r in saved)


def test_reason_over_graph_not_found():
    fake_driver = MagicMock()
    with (
        patch("ungraph.utils.graph_operations.graph_session", return_value=fake_driver),
        patch(
            "ungraph.evaluation.graph_reasoning.shortest_path_between_entities",
            return_value=None,
        ),
    ):
        result = reasoning.reason_over_graph("Alpha", "Zeta")
    assert result == {"found": False, "source_entity": "Alpha", "target_entity": "Zeta"}


def test_critique_candidate_links_is_exported():
    assert callable(reasoning.critique_candidate_links)
    assert "critique_candidate_links" in reasoning.__all__
    assert callable(ungraph.critique_candidate_links)
    assert "critique_candidate_links" in ungraph.__all__


def test_critique_candidate_links_unavailable_without_openai_key():
    fake_settings = MagicMock()
    fake_settings.openai_api_key = None
    with patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings):
        result = reasoning.critique_candidate_links(
            [{"source": "Alpha", "target": "Beta"}]
        )
    assert result["available"] is False


def test_critique_candidate_links_tags_as_agentic_distinct_from_structural():
    """Mismo harness que discover_knowledge, pero extraction_method distinto --
    la familia 'agentic' debe quedar trazablemente separada de 'structural'."""
    fake_settings = MagicMock()
    fake_settings.openai_api_key = "sk-test"
    fake_repo = MagicMock()

    from ungraph.reasoning.agentic import FactJudgment

    def fake_make_llm_fact_critic(llm):
        def _critic(candidate, passages):
            return FactJudgment(
                supported=True, confidence=0.9, rationale="agentic test"
            )

        return _critic

    with (
        patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings),
        patch(
            "ungraph.application.dependencies._chat_openai_for_llm_inference",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.reasoning.agentic.make_llm_fact_critic",
            side_effect=fake_make_llm_fact_critic,
        ),
        patch("ungraph.utils.graph_operations.graph_session", return_value=MagicMock()),
        patch(
            "ungraph.evaluation.knowledge_discovery.mentions_text_for_entity",
            return_value="texto de contexto",
        ),
        patch(
            "ungraph.infrastructure.repositories.neo4j_chunk_repository.Neo4jChunkRepository",
            return_value=fake_repo,
        ),
    ):
        result = reasoning.critique_candidate_links(
            [
                {
                    "source": "Quantum Feature Space",
                    "target": "Kernel",
                    "rationale": "kernel/feature-space overlap",
                }
            ]
        )

    assert result["available"] is True
    assert result["curated"] == 1
    saved = fake_repo.save_relations.call_args[0][0]
    assert saved[0].extraction_method == "discovery_agentic"
    assert "agentic_mcp" in saved[0].decision_log_id


def test_critique_prioritized_relations_is_exported():
    assert callable(reasoning.critique_prioritized_relations)
    assert "critique_prioritized_relations" in reasoning.__all__
    assert callable(ungraph.critique_prioritized_relations)
    assert "critique_prioritized_relations" in ungraph.__all__


def test_critique_prioritized_relations_unavailable_without_openai_key():
    fake_settings = MagicMock()
    fake_settings.openai_api_key = None
    with patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings):
        result = reasoning.critique_prioritized_relations()
    assert result["available"] is False


def test_critique_prioritized_relations_updates_in_place_with_same_relation_id():
    """A diferencia de discover_knowledge (crea DISCOVERED_LINK nuevo), esta
    fachada debe reusar el relation_id existente -- save_relations hace MERGE
    por esa clave, así que el mismo id es lo que garantiza update in-place."""
    fake_settings = MagicMock()
    fake_settings.openai_api_key = "sk-test"
    fake_repo = MagicMock()
    fake_chunk = MagicMock()
    fake_chunk.page_content = "Kernel methods relate to quantum feature maps."
    fake_repo.find_by_id.return_value = fake_chunk

    from ungraph.reasoning.agentic import FactJudgment

    def fake_make_llm_fact_critic(llm):
        def _critic(candidate, passages):
            accepted = candidate.subject == "Kernel Method"
            return FactJudgment(supported=accepted, confidence=0.9, rationale="test")

        return _critic

    with (
        patch("ungraph.reasoning.facade.get_settings", return_value=fake_settings),
        patch(
            "ungraph.application.dependencies._chat_openai_for_llm_inference",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.reasoning.agentic.make_llm_fact_critic",
            side_effect=fake_make_llm_fact_critic,
        ),
        patch("ungraph.utils.graph_operations.graph_session", return_value=MagicMock()),
        patch(
            "ungraph.evaluation.knowledge_discovery.find_priority_relations_to_critique",
            return_value=[
                {
                    "relation_id": "rel_existing_1",
                    "source_name": "Kernel Method",
                    "target_name": "Quantum Feature Map",
                    "relation_type": "RELATED_TO",
                    "provenance_ref": "chunk_1",
                    "extraction_method": "llm",
                    "confidence": 0.6,
                    "priority_score": 4.0,
                },
                {
                    "relation_id": "rel_existing_2",
                    "source_name": "Minor Author",
                    "target_name": "Other Entity",
                    "relation_type": "RELATED_TO",
                    "provenance_ref": "chunk_2",
                    "extraction_method": "spacy",
                    "confidence": 0.4,
                    "priority_score": 1.0,
                },
            ],
        ),
        patch(
            "ungraph.infrastructure.repositories.neo4j_chunk_repository.Neo4jChunkRepository",
            return_value=fake_repo,
        ),
    ):
        result = reasoning.critique_prioritized_relations(limit=10)

    assert result["available"] is True
    assert result["candidates_considered"] == 2
    assert result["curated"] == 1
    assert result["invalid"] == 1
    fake_repo.save_relations.assert_called_once()
    saved = fake_repo.save_relations.call_args[0][0]
    assert {r.id for r in saved} == {"rel_existing_1", "rel_existing_2"}
    # extraction_method del hecho ORIGINAL se preserva (no se re-etiqueta como descubrimiento)
    assert {r.extraction_method for r in saved} == {"llm", "spacy"}


def test_corpus_orientation_is_exported():
    assert callable(reasoning.corpus_orientation)
    assert "corpus_orientation" in reasoning.__all__
    assert callable(ungraph.corpus_orientation)
    assert "corpus_orientation" in ungraph.__all__


def test_corpus_orientation_unavailable_without_gds():
    with (
        patch("ungraph.utils.graph_operations.graph_session", return_value=MagicMock()),
        patch(
            "ungraph.evaluation.corpus_orientation.build_corpus_orientation",
            return_value=[],
        ),
    ):
        result = reasoning.corpus_orientation()
    assert result["available"] is False


def test_corpus_orientation_returns_communities():
    fake_communities = [
        {
            "community_id": 0,
            "size": 3,
            "top_entities": ["Kernel"],
            "representative_excerpt": "texto",
        }
    ]
    with (
        patch("ungraph.utils.graph_operations.graph_session", return_value=MagicMock()),
        patch(
            "ungraph.evaluation.corpus_orientation.build_corpus_orientation",
            return_value=fake_communities,
        ),
    ):
        result = reasoning.corpus_orientation()
    assert result["available"] is True
    assert result["communities"] == fake_communities


def test_reason_over_graph_found():
    fake_driver = MagicMock()
    with (
        patch("ungraph.utils.graph_operations.graph_session", return_value=fake_driver),
        patch(
            "ungraph.evaluation.graph_reasoning.shortest_path_between_entities",
            return_value={
                "path_length": 1,
                "nodes": ["Alpha", "Beta"],
                "relationships": [],
            },
        ),
    ):
        result = reasoning.reason_over_graph("Alpha", "Beta")
    assert result["found"] is True
    assert result["path_length"] == 1
