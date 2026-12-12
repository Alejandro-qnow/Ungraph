"""Guards on domain entities.

The old ``test_domain_entities.py`` never ran (it imported ``domain.*``).
These assertions follow the messages in the current dataclasses, including
the confidence bounds and the embedding-length check.
"""

from __future__ import annotations

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.document import Document
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.file import File
from ungraph.domain.entities.page import Page
from ungraph.domain.entities.relation import Relation

pytestmark = pytest.mark.unit


def _fact(**overrides: object) -> Fact:
    data = {
        "id": "f1",
        "subject": "s",
        "predicate": "MENTIONS",
        "object": "o",
        "confidence": 1.0,
        "provenance_ref": "c1",
    }
    data.update(overrides)
    return Fact(**data)


def _relation(**overrides: object) -> Relation:
    data = {
        "id": "r1",
        "source_entity_id": "a",
        "target_entity_id": "b",
        "relation_type": "USES",
        "confidence": 0.0,
        "provenance_ref": "c1",
    }
    data.update(overrides)
    return Relation(**data)


class TestChunkAndDocument:
    def test_chunk_rejects_empty_id_and_content(self) -> None:
        with pytest.raises(ValueError, match="Chunk id cannot be empty"):
            Chunk(id="", page_content="text", metadata={})
        with pytest.raises(ValueError, match="Chunk content cannot be empty"):
            Chunk(id="c1", page_content="", metadata={})

    def test_chunk_rejects_embedding_length_mismatch(self) -> None:
        with pytest.raises(ValueError, match="expected 1, got 2"):
            Chunk(
                id="c1",
                page_content="text",
                metadata={},
                embeddings=[0.1, 0.2],
                embeddings_dimensions=1,
            )

    def test_chunk_allows_missing_embeddings(self) -> None:
        chunk = Chunk(
            id="c1",
            page_content="text",
            metadata={},
            embeddings=None,
            embeddings_dimensions=3,
        )
        assert chunk.embeddings_dimensions == 3

    def test_document_names_each_empty_field(self) -> None:
        base = {
            "id": "d1",
            "content": "body",
            "filename": "a.md",
            "file_type": "markdown",
            "metadata": {},
        }
        for field, message in (
            ("id", "Document id cannot be empty"),
            ("content", "Document content cannot be empty"),
            ("filename", "Document filename cannot be empty"),
            ("file_type", "Document file_type cannot be empty"),
        ):
            with pytest.raises(ValueError, match=message):
                Document(**{**base, field: ""})


class TestFactRelationEntity:
    @pytest.mark.parametrize("confidence", [0.0, 1.0])
    def test_fact_accepts_confidence_bounds(self, confidence: float) -> None:
        assert _fact(confidence=confidence).confidence == confidence

    @pytest.mark.parametrize("confidence", [-0.01, 1.01])
    def test_fact_rejects_confidence_outside_unit_interval(
        self, confidence: float
    ) -> None:
        with pytest.raises(ValueError, match=f"got {confidence}"):
            _fact(confidence=confidence)

    def test_relation_rejects_a_self_loop_and_a_confidence_of_two(self) -> None:
        with pytest.raises(
            ValueError, match="Source and target entity cannot be the same"
        ):
            _relation(source_entity_id="a", target_entity_id="a")
        with pytest.raises(ValueError, match="got 2.0"):
            _relation(confidence=2.0)

    def test_entity_rejects_a_quality_score_above_one(self) -> None:
        with pytest.raises(
            ValueError, match="quality_score must be between 0.0 and 1.0, got 1.5"
        ):
            Entity(
                id="e1", name="Neo4j", type="TOOL", mentions=["c1"], quality_score=1.5
            )

    def test_entity_accepts_an_empty_mention_list(self) -> None:
        entity = Entity(id="e1", name="Neo4j", type="TOOL", mentions=[])
        assert entity.mentions == []


class TestFileAndPage:
    def test_file_rejects_empty_filename(self) -> None:
        with pytest.raises(ValueError, match="Filename cannot be empty"):
            File(filename="", metadata={})

    def test_page_number_must_be_at_least_one(self) -> None:
        with pytest.raises(ValueError, match="Page number must be positive"):
            Page(filename="a.md", page_number=0)
        page = Page(filename="a.md", page_number=1)
        assert page.page_number == 1
