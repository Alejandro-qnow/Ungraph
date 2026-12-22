"""Unit: persistencia del patrón HYPOTHETICAL_QUESTIONS
(``Neo4jChunkRepository.save_hypothetical_questions``)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.domain.repositories.chunk_repository import ChunkRepository
from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
    Neo4jChunkRepository,
)

pytestmark = pytest.mark.unit


def _repo_with_fake_driver():
    repo = Neo4jChunkRepository(database="testdb")
    fake_driver = MagicMock()
    fake_session = MagicMock()
    fake_driver.session.return_value.__enter__.return_value = fake_session
    repo._driver = fake_driver
    return repo, fake_session


def test_default_interface_raises_not_implemented():
    class Dummy(ChunkRepository):
        def save(self, chunk): ...
        def save_batch(self, chunks): ...
        def find_by_id(self, chunk_id): ...
        def find_by_filename(self, filename): ...
        def list_chunk_ids_without_derived_facts(self, *, min_content_chars=1): ...
        def list_all_chunk_ids(self, *, min_content_chars=1): ...
        def delete_derived_facts_for_chunk(self, chunk_id): ...
        def save_facts(self, facts): ...
        def save_relations(self, relations): ...
        def create_chunk_relationships(self, *args, **kwargs): ...

    with pytest.raises(NotImplementedError):
        Dummy().save_hypothetical_questions("c1", ["q?"])


def test_save_hypothetical_questions_merges_question_and_relationship():
    repo, fake_session = _repo_with_fake_driver()
    repo.save_hypothetical_questions("chunk-1", ["What is X?", "Why Y?"])

    fake_session.run.assert_called_once()
    args, kwargs = fake_session.run.call_args
    query = args[0]
    assert "MERGE (question:Question {text: q})" in query
    assert "MERGE (question)-[:HAS_QUESTION]->(c)" in query
    assert kwargs["chunk_id"] == "chunk-1"
    assert kwargs["questions"] == ["What is X?", "Why Y?"]


def test_save_hypothetical_questions_empty_list_is_noop():
    repo, fake_session = _repo_with_fake_driver()
    repo.save_hypothetical_questions("chunk-1", [])
    fake_session.run.assert_not_called()
